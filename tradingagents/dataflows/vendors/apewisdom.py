"""Reddit mention counts from ApeWisdom's public API (fork-owned).

Reddit refuses anonymous search (HTTP 403 on the RSS and JSON endpoints alike),
so without a Reddit API key the sentiment analyst had no read of Reddit at all.
ApeWisdom counts ticker mentions across the investing subreddits
(r/wallstreetbets, r/stocks, r/investing and others) and publishes the table
with no key: rank, mentions and upvotes over the last 24 hours, and the same a
day earlier. It is a count, not the posts: it says how much a ticker is being
talked about and whether that is rising, not what is being said.

The table is the last 24 hours only, so a run dated in the past is told it is
unavailable rather than handed today's chatter.
"""

from __future__ import annotations

import html
import logging

from tradingagents.dataflows.date_window import is_historical
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.fetch import cached, get_json
from tradingagents.dataflows.symbols import crypto_base

logger = logging.getLogger(__name__)

SOURCE = "ApeWisdom"
API = "https://apewisdom.io/api/v1.0/filter/{name}/page/{page}"
CACHE_SECONDS = 30 * 60
MAX_PAGES = 10          # 100 tickers a page


def _table(name: str) -> dict[str, dict]:
    """Every ticker ApeWisdom tracks under ``name``, keyed by its symbol."""

    def load() -> dict[str, dict]:
        rows: dict[str, dict] = {}
        pages = 1
        page = 1
        while page <= min(pages, MAX_PAGES):
            data = get_json(API.format(name=name, page=page), source=SOURCE)
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise VendorUnavailableError(f"{SOURCE} returned an unexpected answer")
            pages = int(data.get("pages") or 1)
            for row in data["results"]:
                symbol = str(row.get("ticker") or "").upper()
                if symbol:
                    rows[symbol] = row
            page += 1
        return rows

    return cached("apewisdom", name, CACHE_SECONDS, load)


def _change(now: float | None, before: float | None) -> str:
    if not now or not before:
        return ""
    return f", {(now / before - 1) * 100:+.0f}%"


def _number(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def reddit_buzz(ticker: str, as_of_date: str | None = None) -> tuple[str, str]:
    """How much Reddit is talking about ``ticker``: a text block and its outcome.

    The outcome is ``ok`` (the ticker is in the table), ``empty`` (the table was
    read and the ticker is not among the most mentioned: a real observation),
    ``withheld`` (a past date) or ``unavailable``.
    """
    label = ticker.upper()
    if is_historical(as_of_date):
        return (f"<Reddit mention counts unavailable for {as_of_date}: {SOURCE} reports the "
                f"last 24 hours only, so this is not an absence of discussion of {label}>", "withheld")
    base = crypto_base(ticker)
    if not base and "." in label and len(label.rsplit(".", 1)[1]) > 1:
        return (f"<Reddit mention counts unavailable for {label}: {SOURCE} tracks US-listed "
                f"tickers and crypto only>", "unavailable")
    name, symbol = ("all-crypto", f"{base}.X") if base else ("all-stocks", label)
    try:
        table = _table(name)
    except VendorUnavailableError as exc:
        logger.warning("Reddit mention counts for %s unavailable: %s", label, exc)
        return f"<Reddit mention counts unavailable: {exc}; this is not an absence of discussion>", "unavailable"
    where = ("r/CryptoCurrency, r/Bitcoin and other crypto subreddits" if base
             else "r/wallstreetbets, r/stocks, r/investing and other investing subreddits")
    head = f"Reddit mention counts ({SOURCE}: the last 24 hours across {where}; a count of mentions, not the posts)"
    row = table.get(symbol)
    if row is None:
        return (f"{head}:\n- {label} is not among the {len(table)} most-mentioned tickers: "
                f"little or no Reddit discussion of it in the last 24 hours.", "empty")
    mentions, before = _number(row.get("mentions")), _number(row.get("mentions_24h_ago"))
    rank, rank_before = _number(row.get("rank")), _number(row.get("rank_24h_ago"))
    upvotes = _number(row.get("upvotes"))
    parts = [f"rank {rank} of {len(table)} tracked tickers"
             + (f" (rank {rank_before} a day earlier)" if rank_before else "")]
    if mentions is not None:
        parts.append(f"{mentions:,} mentions"
                     + (f" ({before:,} a day earlier{_change(mentions, before)})" if before is not None else ""))
    if upvotes is not None:
        parts.append(f"{upvotes:,} upvotes on those posts")
    leaders = sorted(table.values(), key=lambda r: _number(r.get("rank")) or 10**6)[:5]
    top = ", ".join(f"{html.unescape(str(r.get('ticker')))} ({_number(r.get('mentions')) or 0:,})" for r in leaders)
    return (f"{head}:\n- {label}: " + "; ".join(parts) + f".\n- Most mentioned now, for scale: {top}.", "ok")
