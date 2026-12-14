"""What the screener reads from Yahoo Finance in bulk (fork-owned).

Three reads, each built for many symbols at once:

- ``equity_universe``: Yahoo's own screener, asked for a market's listings
  above a market cap, largest first. It names the universe as it stands today
  (no constituent list to maintain) and carries each stock's price, valuation
  and average volume in the same answer.
- ``daily_bars``: adjusted daily bars for a list of symbols in a few batched
  requests (two years of 200 symbols takes under ten seconds).
- ``profiles``: the per-company quality, growth and consensus fields the bulk
  answer lacks, fetched in parallel and kept on disk for a day.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pandas as pd
import yfinance as yf
from yfinance import EquityQuery

from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.fetch import cached
from tradingagents.dataflows.vendors.yahoo.common import yf_retry

logger = logging.getLogger(__name__)

PAGE = 250                       # Yahoo's largest screener page
BAR_BATCH = 100
PROFILE_SECONDS = 24 * 3600
UNIVERSE_SECONDS = 6 * 3600
_BARS_SECONDS = 20 * 60
_bars_cache: dict[tuple, tuple[float, dict[str, pd.DataFrame]]] = {}

REGIONS = {
    "us": {"exchanges": ("NMS", "NYQ", "NGM", "NCM", "ASE"), "currency": "USD"},
    "au": {"exchanges": ("ASX",), "currency": "AUD"},
}
_QUOTE_FIELDS = {
    "symbol": "symbol", "name": "longName", "short_name": "shortName", "market_cap": "marketCap",
    "currency": "currency", "price": "regularMarketPrice", "pe": "trailingPE", "forward_pe": "forwardPE",
    "pb": "priceToBook", "eps_ttm": "epsTrailingTwelveMonths", "eps_forward": "epsForward",
    "dividend_yield": "dividendYield", "avg_volume": "averageDailyVolume3Month",
    "analyst_rating": "averageAnalystRating", "earnings_timestamp": "earningsTimestamp",
    "exchange": "exchange",
}
_PROFILE_FIELDS = (
    "longName", "shortName", "quoteType", "sector", "industry", "currency", "financialCurrency", "marketCap",
    "trailingPE", "forwardPE", "priceToBook", "trailingPegRatio", "enterpriseValue", "enterpriseToEbitda",
    "returnOnEquity", "returnOnAssets", "grossMargins", "operatingMargins", "profitMargins", "revenueGrowth",
    "earningsGrowth", "debtToEquity", "currentRatio", "freeCashflow", "operatingCashflow", "totalRevenue",
    "trailingEps", "forwardEps", "dividendYield", "beta", "targetMeanPrice", "recommendationMean",
    "recommendationKey", "numberOfAnalystOpinions", "shortPercentOfFloat", "heldPercentInstitutions",
    "earningsTimestamp", "earningsTimestampStart", "totalAssets", "netExpenseRatio", "yield", "category",
    "regularMarketPrice", "averageDailyVolume3Month",
)


def equity_universe(region: str, min_cap: float, max_cap: float | None = None, limit: int = 250) -> list[dict]:
    """A market's listed companies above ``min_cap`` (in its own currency), largest first."""
    spec = REGIONS[region]

    def load() -> list[dict]:
        clauses = [EquityQuery("eq", ["region", region]), EquityQuery("gt", ["intradaymarketcap", min_cap]),
                   EquityQuery("is-in", ["exchange", *spec["exchanges"]])]
        if max_cap:
            clauses.append(EquityQuery("lt", ["intradaymarketcap", max_cap]))
        query = EquityQuery("and", clauses)
        rows: list[dict] = []
        while len(rows) < limit:
            offset, size = len(rows), min(PAGE, limit - len(rows))
            page = yf_retry(lambda offset=offset, size=size: yf.screen(
                query, size=size, offset=offset, sortField="intradaymarketcap", sortAsc=False))
            quotes = (page or {}).get("quotes") or []
            rows += quotes
            if len(quotes) < PAGE:
                break
        if not rows:
            raise VendorUnavailableError("Yahoo Finance's screener returned no listings")
        return [{ours: quote.get(theirs) for ours, theirs in _QUOTE_FIELDS.items()} for quote in rows
                if quote.get("symbol") and quote.get("quoteType", "EQUITY") == "EQUITY"]

    rows = cached("yahoo_screen", f"{region}:{min_cap}:{max_cap}:{limit}", UNIVERSE_SECONDS, load)
    return _one_class_each(rows)


def _one_class_each(rows: list[dict]) -> list[dict]:
    """One line per company: GOOG and GOOGL are one business, kept as its most-traded class."""
    best: dict[str, dict] = {}
    order: list[str] = []
    for row in rows:
        key = (row.get("name") or row["symbol"]).lower()
        key = key.replace(" class a", "").replace(" class c", "").replace(" class b", "")
        if key not in best:
            order.append(key)
            best[key] = row
        elif (row.get("avg_volume") or 0) > (best[key].get("avg_volume") or 0):
            best[key] = row
    return [best[key] for key in order]


def daily_bars(symbols: list[str], years: int = 2, fresh: bool = False) -> dict[str, pd.DataFrame]:
    """Adjusted daily OHLCV for each symbol that has any, keyed by symbol.

    Each frame has a ``Date`` column and ``Open, High, Low, Close, Volume``. A
    symbol Yahoo has no prices for is left out; a batch that fails outright is
    retried once and then raises, since a screen of half a universe would rank
    the half that answered as if it were the whole. ``fresh`` asks Yahoo again instead of
    reusing an answer from the last minutes (the latest bar is the live price while a market trades).
    """
    wanted = list(dict.fromkeys(symbols))
    key = (tuple(wanted), years)
    saved = _bars_cache.get(key)
    if saved and not fresh and time.time() - saved[0] < _BARS_SECONDS:
        return saved[1]
    frames: dict[str, pd.DataFrame] = {}
    for start in range(0, len(wanted), BAR_BATCH):
        batch = wanted[start:start + BAR_BATCH]
        data = None
        for attempt in range(2):
            try:
                with _quiet_yfinance():
                    data = yf.download(batch, period=f"{years}y", interval="1d", auto_adjust=True, progress=False,
                                       threads=True, group_by="ticker")
                break
            except Exception as exc:  # noqa: BLE001 - yfinance raises assorted transport errors
                logger.warning("Price download failed for %d symbols (%s)", len(batch), type(exc).__name__)
                if attempt:
                    raise VendorUnavailableError(
                        f"Yahoo Finance price download failed: {type(exc).__name__}") from exc
                time.sleep(2)
        if data is None or data.empty:
            continue
        for symbol in batch:
            try:
                frame = data[symbol] if isinstance(data.columns, pd.MultiIndex) else data
            except KeyError:
                continue
            frame = frame.dropna(subset=["Close"])
            if frame.empty:
                continue
            frame = frame[["Open", "High", "Low", "Close", "Volume"]].copy()
            frame.index = pd.to_datetime(frame.index).tz_localize(None)
            frames[symbol] = frame.reset_index(names="Date")
    if not frames:
        raise VendorUnavailableError("Yahoo Finance returned no prices for any symbol in the universe")
    _bars_cache[key] = (time.time(), frames)
    return frames


@contextmanager
def _quiet_yfinance():
    """A symbol Yahoo has no prices for is left out below; yfinance need not log each as an error."""
    log = logging.getLogger("yfinance")
    level = log.level
    log.setLevel(logging.CRITICAL)
    try:
        yield
    finally:
        log.setLevel(level)


def _profile(symbol: str) -> dict:
    def load() -> dict:
        info = yf_retry(lambda: yf.Ticker(symbol).info) or {}
        return {field: info.get(field) for field in _PROFILE_FIELDS if info.get(field) is not None}

    return cached("yahoo_profile", symbol, PROFILE_SECONDS, load)


def profiles(symbols: list[str], workers: int = 6, progress=None) -> dict[str, dict]:
    """Each symbol's profile fields; a symbol whose lookup fails is left out."""
    found: dict[str, dict] = {}

    def one(symbol: str) -> tuple[str, dict | None]:
        try:
            return symbol, _profile(symbol)
        except VendorUnavailableError as exc:
            logger.warning("No profile for %s: %s", symbol, exc)
            return symbol, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for done, (symbol, profile) in enumerate(pool.map(one, symbols), start=1):
            if profile:
                found[symbol] = profile
            if progress:
                progress(done, len(symbols))
    return found
