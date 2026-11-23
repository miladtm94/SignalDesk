"""Company news with summaries, and insider trades with filing dates, from Finnhub (fork-owned).

Optional: used only when ``FINNHUB_API_KEY`` is set (a free key allows 60
requests a minute). It fills two gaps the keyless sources leave:

- News: Google News gives a headline and a source, not what the article says.
  Finnhub's company news carries a summary for each article and takes a date
  range, so a past run reads the summaries published in its own window.
- Insider trades: Yahoo dates a trade by when it happened, so a past run cannot
  be shown which trades were public. Finnhub gives each trade's filing date,
  so trades are served as of the date they were disclosed.

Finnhub's free plan covers US listings; a symbol it does not know answers with
nothing, and the caller's next source serves.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, date, datetime, timedelta

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.date_window import get_current_date
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.fetch import cached, get_json
from tradingagents.dataflows.symbols import normalize_symbol

logger = logging.getLogger(__name__)

SOURCE = "Finnhub"
API = "https://finnhub.io/api/v1"
INSIDER_LOOKBACK_DAYS = 180
_CODES = {"P": "Buy", "S": "Sell", "A": "Award", "M": "Option exercise", "F": "Tax withholding",
          "G": "Gift", "D": "Disposed to issuer", "X": "Option exercise", "C": "Conversion"}


def configured() -> bool:
    return bool(os.getenv("FINNHUB_API_KEY", "").strip())


def _key() -> str:
    key = os.getenv("FINNHUB_API_KEY", "").strip()
    if not key:
        raise VendorNotConfiguredError("FINNHUB_API_KEY is not set")
    return key


def _get(path: str, params: dict):
    # The key travels in a header, so it never appears in a URL or an error.
    return get_json(f"{API}/{path}", source=SOURCE, params=params, headers={"X-Finnhub-Token": _key()})


def _us_symbol(ticker: str) -> str:
    canonical = normalize_symbol(ticker)
    if "." in canonical and len(canonical.rsplit(".", 1)[1]) > 1 or canonical.endswith(("-USD", "=X", "=F")):
        raise NoMarketDataError(ticker, canonical, "Finnhub's free plan covers US listings only")
    return canonical.replace("-", ".")     # BRK-B is BRK.B there


def company_news(ticker: str, start_date: str, end_date: str) -> list[dict]:
    """Articles about ``ticker`` published in the window: title, summary, source, published."""
    symbol = _us_symbol(ticker)
    settled = date.fromisoformat(end_date) < date.today() - timedelta(days=3)
    rows = cached("finnhub", f"news:{symbol}:{start_date}:{end_date}",
                  365 * 24 * 3600 if settled else 30 * 60,
                  lambda: _get("company-news", {"symbol": symbol, "from": start_date, "to": end_date}))
    articles = []
    for row in rows if isinstance(rows, list) else []:
        try:
            published = datetime.fromtimestamp(int(row["datetime"]), tz=UTC)
        except (KeyError, TypeError, ValueError, OSError):
            continue
        title = " ".join(str(row.get("headline") or "").split())
        if title:
            articles.append({"title": title, "summary": " ".join(str(row.get("summary") or "").split()),
                             "source": str(row.get("source") or "unknown"), "published": published})
    return articles


def get_news(ticker: str, start_date: str, end_date: str) -> str:
    """News about ``ticker`` in the window, each article with its summary."""
    articles = sorted(company_news(ticker, start_date, end_date), key=lambda a: a["published"], reverse=True)
    if not articles:
        raise NoMarketDataError(ticker, normalize_symbol(ticker), f"no {SOURCE} news in {start_date}..{end_date}")
    limit = get_config()["news_article_limit"]
    lines = [f"## {ticker} News, from {start_date} to {end_date} ({SOURCE}: date · source · headline, "
             f"with each article's summary)", ""]
    for article in articles[:limit]:
        lines.append(f"- {article['published']:%Y-%m-%d} · {article['source']} · {article['title']}")
        if article["summary"] and article["summary"].lower() != article["title"].lower():
            lines.append(f"  {article['summary'][:400]}")
    return "\n".join(lines) + "\n"


def get_insider_transactions(ticker: str, as_of_date: str | None = None) -> str:
    """Insider trades disclosed by ``as_of_date`` (by filing date), newest first."""
    symbol = _us_symbol(ticker)
    day = as_of_date or get_current_date()
    start = (date.fromisoformat(day) - timedelta(days=INSIDER_LOOKBACK_DAYS)).isoformat()
    data = cached("finnhub", f"insider:{symbol}:{start}:{day}", 6 * 3600,
                  lambda: _get("stock/insider-transactions", {"symbol": symbol, "from": start, "to": day}))
    rows = [row for row in (data or {}).get("data") or []
            if str(row.get("filingDate") or "9999") <= day and str(row.get("transactionCode") or "") in _CODES]
    if not rows:
        if not isinstance(data, dict):
            raise VendorUnavailableError(f"{SOURCE} returned an unexpected insider answer")
        return (f"No insider transactions for {symbol} were filed in the {INSIDER_LOOKBACK_DAYS} days to {day} "
                f"({SOURCE}, by filing date).")
    rows.sort(key=lambda row: str(row.get("filingDate")), reverse=True)
    bought = sum(float(r.get("change") or 0) * float(r.get("transactionPrice") or 0)
                 for r in rows if r.get("transactionCode") == "P")
    sold = sum(abs(float(r.get("change") or 0)) * float(r.get("transactionPrice") or 0)
               for r in rows if r.get("transactionCode") == "S")
    lines = [f"# Insider transactions for {symbol}",
             f"# Filed in the {INSIDER_LOOKBACK_DAYS} days to {day} ({SOURCE}; served by filing date)", "",
             f"- Open-market buys ${bought:,.0f}; open-market sells ${sold:,.0f}. Awards, option exercises and "
             f"tax withholding are routine pay, not a view on the shares.", "",
             "| Filed | Traded | Insider | Type | Shares | Price | Held after |", "|---|---|---|---|---:|---:|---:|"]
    for row in rows[:40]:
        lines.append(f"| {row.get('filingDate')} | {row.get('transactionDate')} | {row.get('name')} | "
                     f"{_CODES[row['transactionCode']]} | {float(row.get('change') or 0):+,.0f} | "
                     f"{float(row.get('transactionPrice') or 0):,.2f} | {float(row.get('share') or 0):,.0f} |")
    return "\n".join(lines) + "\n"
