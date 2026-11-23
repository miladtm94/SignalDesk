"""What a US company has filed with the SEC, as of a date (fork-owned).

Headlines say what the press chose to cover. The filing index is the record
itself: an 8-K names the event by item number (results, an officer leaving, a
material agreement, an impairment, a restatement), a registration statement
announces an offering before it prices, and the count of Form 4s says how
active insiders have been. Every filing carries the date it was filed, so a run
dated in the past sees exactly what was public then.

The latest earnings release (8-K item 2.02, exhibit 99.1) is quoted where one
was filed in the last weeks: the quarter is public from that day, while the
statements tools only see it once the 10-Q follows, two weeks or more later.

US filers only; needs no key. SEC asks callers to identify themselves
(``SEC_EDGAR_USER_AGENT``), as the statements vendor already does.
"""

from __future__ import annotations

import html
import logging
import re
import time
from datetime import date, timedelta
from pathlib import Path

import requests

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import get_current_date
from tradingagents.dataflows.errors import NoMarketDataError, VendorUnavailableError
from tradingagents.dataflows.files import replace_file
from tradingagents.dataflows.vendors import sec_edgar

logger = logging.getLogger(__name__)

_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}"
LOOKBACK_DAYS = 120
MAX_ROWS = 30
RELEASE_MAX_AGE_DAYS = 45
RELEASE_CHARS = 3500
_SUBMISSIONS_TTL_SECONDS = 3 * 3600

ITEMS = {
    "1.01": "material agreement signed", "1.02": "material agreement ended", "1.03": "bankruptcy or receivership",
    "1.05": "material cybersecurity incident", "2.01": "acquisition or disposal completed",
    "2.02": "results of operations (earnings release)", "2.03": "new debt or obligation",
    "2.04": "an obligation accelerated", "2.05": "restructuring or exit costs", "2.06": "material impairment",
    "3.01": "delisting or listing-rule notice", "3.02": "unregistered sale of shares",
    "3.03": "shareholder rights changed", "4.01": "auditor changed",
    "4.02": "earlier financial statements can no longer be relied on", "5.01": "change of control",
    "5.02": "director or officer departed or appointed", "5.03": "bylaws or fiscal year amended",
    "5.07": "shareholder vote results", "7.01": "Regulation FD disclosure", "8.01": "other event",
}
# Items a reader should not miss in a long table.
_RED_FLAGS = {"1.03", "1.05", "2.04", "2.06", "3.01", "4.01", "4.02"}
_FORMS = {
    "10-K": "annual report", "10-Q": "quarterly report", "20-F": "annual report (foreign issuer)",
    "6-K": "report of a foreign issuer", "40-F": "annual report (Canadian issuer)",
    "S-1": "registration of new shares", "S-3": "shelf registration (shares may be sold)",
    "S-3ASR": "automatic shelf registration (shares may be sold)", "424B5": "prospectus for an offering",
    "424B2": "prospectus for an offering", "424B3": "prospectus supplement", "DEF 14A": "proxy statement",
    "SC 13D": "an investor disclosed a stake above 5% with intent to influence",
    "SC 13D/A": "an activist stake was amended", "SCHEDULE 13D": "an investor disclosed a stake above 5% with intent to influence",
    "SCHEDULE 13D/A": "an activist stake was amended", "SC 13G": "a passive stake above 5% was disclosed",
    "SCHEDULE 13G": "a passive stake above 5% was disclosed", "NT 10-Q": "the quarterly report will be late",
    "NT 10-K": "the annual report will be late", "8-K/A": "an amended current report", "10-Q/A": "an amended quarterly report",
    "10-K/A": "an amended annual report",
}
_COUNTED = {"4": "Form 4 (an insider's trade)", "144": "Form 144 (an insider's notice of a planned sale)"}
_TAGS = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def _get(url: str) -> requests.Response:
    try:
        response = requests.get(url, headers={"User-Agent": sec_edgar._user_agent()}, timeout=30)
        response.raise_for_status()
        return response
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise VendorUnavailableError(f"SEC EDGAR request failed ({status or type(exc).__name__})") from None


def _submissions(cik: str) -> dict:
    path = Path(get_config()["data_cache_dir"]) / "sec_edgar" / f"submissions-{cik}.json"
    if path.exists() and time.time() - path.stat().st_mtime < _SUBMISSIONS_TTL_SECONDS:
        try:
            import json
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    response = _get(_SUBMISSIONS_URL.format(cik=cik))
    try:
        data = response.json()
    except ValueError:
        raise VendorUnavailableError("SEC EDGAR returned an unreadable response") from None
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, lambda temp: Path(temp).write_text(response.text, encoding="utf-8"))
    return data


def recent_filings(ticker: str, as_of_date: str, lookback_days: int = LOOKBACK_DAYS) -> tuple[str, list[dict]]:
    """(company name, filings filed in the window ending ``as_of_date``, newest first)."""
    cik = sec_edgar.cik_for(ticker)
    if cik is None:
        raise NoMarketDataError(ticker, ticker, "not a US SEC filer")
    data = _submissions(cik)
    recent = (data.get("filings") or {}).get("recent") or {}
    start = (date.fromisoformat(as_of_date) - timedelta(days=lookback_days)).isoformat()
    columns = [recent.get(key) or [] for key in
               ("filingDate", "form", "items", "accessionNumber", "primaryDocument", "primaryDocDescription")]
    rows = []
    for filed, form, items, accession, document, description in zip(*columns, strict=False):
        if start <= filed <= as_of_date:
            rows.append({"filed": filed, "form": form, "items": [i.strip() for i in (items or "").split(",") if i.strip()],
                         "accession": accession, "document": document, "description": description, "cik": cik})
    return str(data.get("name") or ticker.upper()), rows


def _describe(row: dict) -> str | None:
    form = row["form"]
    if form.startswith("8-K"):
        named = [ITEMS[item] for item in row["items"] if item in ITEMS and item != "9.01"]
        text = "; ".join(named) if named else "current report"
        flagged = any(item in _RED_FLAGS for item in row["items"])
        return ("**" + text + "**") if flagged else text
    return _FORMS.get(form)


def _release_text(row: dict) -> str | None:
    """The opening of the press release attached to an earnings 8-K, or None."""
    folder = _ARCHIVE.format(cik=int(row["cik"]), accession=row["accession"].replace("-", ""))
    try:
        index = _get(f"{folder}/index.json").json()
    except (VendorUnavailableError, ValueError) as exc:
        logger.debug("No filing index for %s: %s", row["accession"], exc)
        return None
    names = [str(item.get("name") or "") for item in ((index.get("directory") or {}).get("item") or [])]
    exhibits = [n for n in names if re.search(r"ex[-_]?99", n, re.I) and n.lower().endswith((".htm", ".html"))]
    if not exhibits:
        return None
    # Exhibit 99.1 is the release; a 99.2 is usually the CFO commentary or slides.
    exhibits.sort(key=lambda n: (0 if re.search(r"99[-_.]?1", n) else 1, n))
    try:
        page = _get(f"{folder}/{exhibits[0]}").text
    except VendorUnavailableError as exc:
        logger.debug("No release exhibit for %s: %s", row["accession"], exc)
        return None
    text = " ".join(html.unescape(_TAGS.sub(" ", page)).split())
    return text[:RELEASE_CHARS] + ("…" if len(text) > RELEASE_CHARS else "") if len(text) > 200 else None


def get_company_filings(ticker: str, as_of_date: str | None = None) -> str:
    """SEC filings of the last months as of ``as_of_date``, with the latest earnings release quoted."""
    day = as_of_date or get_current_date()
    name, rows = recent_filings(ticker, day)
    header = [f"# SEC filings for {ticker.upper()} ({name})",
              f"# Filed in the {LOOKBACK_DAYS} days to {day} (SEC EDGAR; each row is dated by its filing)", ""]
    if not rows:
        return "\n".join(header) + f"No filings were made in the {LOOKBACK_DAYS} days to {day}.\n"
    listed = [(row, _describe(row)) for row in rows]
    listed = [(row, what) for row, what in listed if what]
    lines = header + ["| Filed | Form | What it reports |", "|---|---|---|"]
    lines += [f"| {row['filed']} | {row['form']} | {what} |" for row, what in listed[:MAX_ROWS]]
    if len(listed) > MAX_ROWS:
        lines.append(f"| … | | {len(listed) - MAX_ROWS} older filings not shown |")
    month = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
    for form, label in _COUNTED.items():
        count = sum(1 for row in rows if row["form"] == form)
        if count:
            last = sum(1 for row in rows if row["form"] == form and row["filed"] >= month)
            lines += ["", f"- {label}: {count} filed in the window, {last} of them in the last 30 days."]
    release = next((row for row in rows if row["form"] == "8-K" and "2.02" in row["items"]), None)
    if release and (date.fromisoformat(day) - date.fromisoformat(release["filed"])).days <= RELEASE_MAX_AGE_DAYS:
        text = _release_text(release)
        if text:
            lines += ["", f"### Earnings release filed {release['filed']} (8-K item 2.02, exhibit 99.1; opening)", "",
                      text, "", "The statements tools show this quarter only once the 10-Q is filed; until then "
                      "this release is the source for it."]
    return "\n".join(lines) + "\n"
