"""The sentiment analyst's social sources, chosen by what can serve the instrument (fork-owned).

Upstream's analyst fetches StockTwits and Reddit search. From here both fail
for most of what gets analysed: Reddit refuses anonymous search outright, and
StockTwits lists no ASX security, so an Australian stock went to the model with
two "unavailable" blocks and nothing else. The functions below keep upstream's
names and signatures, so the analyst only changes its import, and each returns
a block that names every source inside it:

- ``fetch_stocktwits_messages``: StockTwits where it lists the symbol (US and
  crypto), then Bluesky posts for the same window (any market, any date).
- ``fetch_reddit_posts``: Reddit posts when its public feed answers (asked
  once; Reddit no longer grants API keys to outside apps), then ApeWisdom's
  Reddit mention counts, which carry the Reddit read when the feed refuses.
- ``subreddits_for``: adds the Australian communities for an ``.AX`` listing.

Every source reports its outcome to ``coverage`` so the console can show which
ones a run actually had.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from tradingagents.dataflows import coverage
from tradingagents.dataflows.symbols import crypto_base, normalize_symbol
from tradingagents.dataflows.vendors import (
    apewisdom,
    bluesky,
    reddit_api,
    stocktwits as upstream_stocktwits,
)
from tradingagents.dataflows.vendors.reddit import subreddits_for as upstream_subreddits_for

logger = logging.getLogger(__name__)

AU_SUBREDDITS = reddit_api.AU_SUBREDDITS
# An exchange suffix (".AX", ".L", ".TO"), as against a share class ("BRK.B").
_EXCHANGE_SUFFIX = re.compile(r"\.([A-Z]{2,3})$")


def exchange_suffix(ticker: str) -> str | None:
    """``.AX`` for ``BHP.AX``; None for a US symbol, a share class or a crypto pair."""
    if crypto_base(ticker):
        return None
    match = _EXCHANGE_SUFFIX.search(normalize_symbol(ticker))
    return f".{match.group(1)}" if match else None


def subreddits_for(ticker: str) -> tuple[str, ...]:
    """The subreddits searched for ``ticker``."""
    if exchange_suffix(ticker) == ".AX":
        return AU_SUBREDDITS
    return upstream_subreddits_for(ticker)


def _company_name(ticker: str) -> str | None:
    """The name the news uses for the company, or None when it cannot be looked up."""
    try:
        from tradingagents.dataflows.vendors.google_news import _profile_name, search_name
        return search_name(_profile_name(normalize_symbol(ticker)))
    except Exception as exc:  # noqa: BLE001 - a name only sharpens a search
        logger.debug("No company name for %s: %s", ticker, exc)
        return None


def _stocktwits_outcome(block: str) -> str:
    head = block.lstrip()[:80]
    if head.startswith("<stocktwits unavailable") or " unavailable " in head:
        return "unavailable"
    return "empty" if head.startswith(("<no StockTwits", "<none of")) or "\n\n<none of" in block[:400] else "ok"


def fetch_stocktwits_messages(
    ticker: str,
    limit: int = 30,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
    screen=None,
) -> str:
    """StockTwits messages where the symbol is listed, then Bluesky posts for the window."""
    suffix = exchange_suffix(ticker)
    if suffix:
        # StockTwits answers 404 for these; saying why beats "unavailable: HTTPError".
        # Not tallied: a source that does not cover the market is not one the
        # run went without, and listing it as failed on every ASX run is noise.
        stocktwits_block = (f"<StockTwits unavailable for {ticker.upper()}: it lists US-listed "
                            f"securities and crypto, not {suffix} listings; this is not an absence of discussion>")
    else:
        stocktwits_block = upstream_stocktwits.fetch_stocktwits_messages(
            ticker, limit=limit, timeout=timeout, start_date=start_date, end_date=end_date, screen=screen)
        coverage.record("stocktwits", _stocktwits_outcome(stocktwits_block))
    parts = [stocktwits_block]
    if start_date and end_date:
        bluesky_block, outcome = bluesky.fetch_bluesky_posts(
            ticker, start_date, end_date, name=_company_name(ticker), screen=screen)
        coverage.record("bluesky", outcome)
        parts.append("--- Bluesky (a second open social network; engagement counts shown) ---\n" + bluesky_block)
    return "\n\n".join(parts)


def fetch_reddit_posts(
    ticker: str,
    subreddits: Iterable[str] | None = None,
    *,
    limit_per_sub: int = 5,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
    screen=None,
) -> str:
    """Reddit posts about ``ticker``, then how often Reddit mentions it."""
    subs = list(subreddits or subreddits_for(ticker))
    posts_block, outcome = reddit_api.fetch_reddit_posts(
        ticker, subs, limit_per_sub=limit_per_sub, timeout=timeout, start_date=start_date, end_date=end_date, screen=screen)
    coverage.record("reddit", outcome)
    buzz_block, buzz_outcome = apewisdom.reddit_buzz(ticker, end_date)
    if not exchange_suffix(ticker):     # the mention table covers US tickers and crypto only
        coverage.record("reddit_mentions", buzz_outcome)
    return f"{posts_block}\n\n{buzz_block}"
