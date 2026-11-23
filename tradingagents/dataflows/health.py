"""Ask every data source for one instrument and report what each answered (fork-owned).

A run that decides without its fundamentals or its news looks like any other
run unless someone reads the logs. This asks each source the analysts use for
the same ticker, once, and says for each whether it returned data, had none,
is unavailable from here, or does not apply to this kind of instrument, with
how long it took and how much came back. It is what the console's "Check data
sources" button and ``tradingagents sources`` run.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, timedelta
from typing import Any

from tradingagents.dataflows import social
from tradingagents.dataflows.config import run_config
from tradingagents.dataflows.date_window import get_current_date
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)
from tradingagents.dataflows.price_structure import build_price_structure
from tradingagents.dataflows.router import route_to_vendor
from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors import (
    apewisdom,
    bluesky,
    crypto_market,
    reddit_api,
    sec_filings,
)
from tradingagents.dataflows.vendors.stocktwits import fetch_stocktwits_messages
from tradingagents.dataflows.vendors.yahoo import funds
from tradingagents.dataflows.vendors.yahoo.snapshot import build_verified_market_snapshot
from tradingagents.dataflows.vendors.yahoo.street import get_analyst_coverage

# Optional keys, what each unlocks, and where to get one.
OPTIONAL_KEYS = [
    {"env": ["FINNHUB_API_KEY"], "name": "Finnhub",
     "unlocks": "A summary for each news article, and insider trades by filing date (so past-dated runs get them)",
     "how": "finnhub.io → free key, 60 requests a minute, US listings"},
    {"env": ["FRED_API_KEY"], "name": "FRED",
     "unlocks": "Macro series for the news analyst: rates, inflation, employment, growth",
     "how": "fred.stlouisfed.org → My Account → API Keys; free"},
    {"env": ["SEC_EDGAR_USER_AGENT"], "name": "SEC EDGAR contact",
     "unlocks": "Nothing new: it identifies your requests to the SEC by your own name and email, as it asks",
     "how": "any text of the form “Your Name you@example.com”"},
]


def _classify(text: str) -> str:
    head = text.lstrip()[:400]
    lowered = head.lower()
    if not head:
        return "empty"
    if head.startswith(("NOT_A_FUND", "NOT_CRYPTO", "No SEC filings")):
        return "not_applicable"
    if head.startswith(("DATA_UNAVAILABLE", "NO_DATA_AVAILABLE")) or (head.startswith("<") and " unavailable" in lowered):
        return "unavailable"
    if "withheld for" in lowered:
        return "withheld"
    if head.startswith(("No ", "<no ", "<none ")):
        return "empty"
    return "ok"


def _kind(ticker: str) -> str:
    if crypto_market.base_symbol(ticker):
        return "crypto"
    try:
        kind = funds.quote_type(ticker)
    except VendorUnavailableError:
        return "unknown"
    return {"ETF": "etf", "MUTUALFUND": "etf", "EQUITY": "stock", "CRYPTOCURRENCY": "crypto"}.get(kind or "", "unknown")


def checks(ticker: str, day: str) -> list[tuple[str, str, str, set[str], Callable[[], str]]]:
    """(id, group, label, the instrument kinds it applies to, the fetch) for every source."""
    week = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    month = (date.fromisoformat(day) - timedelta(days=45)).isoformat()
    everything = {"stock", "etf", "crypto", "unknown"}
    companies = {"stock", "unknown"}

    def routed(method: str, *args) -> Callable[[], str]:
        return lambda: route_to_vendor(method, *args)

    return [
        ("prices", "Market", "Daily prices (Yahoo Finance)", everything, routed("get_stock_data", ticker, month, day)),
        ("indicators", "Market", "Technical indicators", everything, routed("get_indicators", ticker, "rsi", day, 30)),
        ("snapshot", "Market", "Verified market snapshot", everything,
         lambda: build_verified_market_snapshot(ticker, day, 30)),
        ("structure", "Market", "Weekly and monthly price structure", everything,
         lambda: build_price_structure(ticker, day)),
        ("profile", "Fundamentals", "Company profile and ratios", companies, routed("get_fundamentals", ticker, day)),
        ("income", "Fundamentals", "Income statement", companies,
         routed("get_income_statement", ticker, "quarterly", day)),
        ("balance", "Fundamentals", "Balance sheet", companies, routed("get_balance_sheet", ticker, "quarterly", day)),
        ("cashflow", "Fundamentals", "Cash flow statement", companies, routed("get_cashflow", ticker, "quarterly", day)),
        ("coverage", "Fundamentals", "Analyst coverage and estimates", companies,
         lambda: get_analyst_coverage(ticker, day)),
        ("insiders", "Fundamentals", "Insider transactions", companies,
         routed("get_insider_transactions", ticker, day)),
        ("filings", "Fundamentals", "SEC filings and earnings release (US filers)", companies,
         lambda: _filings(ticker, day)),
        ("fund", "Fundamentals", "Fund holdings, cost and returns", {"etf"}, lambda: funds.get_fund_profile(ticker, day)),
        ("crypto", "Fundamentals", "Crypto supply, market and positioning", {"crypto"},
         lambda: crypto_market.get_crypto_profile(ticker, day)),
        ("news", "News", "Company news with summaries", everything, routed("get_news", ticker, week, day)),
        ("macro_news", "News", "Market and macro headlines", everything, routed("get_global_news", day, 7, 10)),
        ("macro", "News", "Macro series (FRED)", everything, routed("get_macro_indicators", "fed_funds_rate", day, 365)),
        ("predictions", "News", "Prediction markets (Polymarket)", everything,
         routed("get_prediction_markets", "Fed rate cut", 3, day)),
        ("stocktwits", "Social", "StockTwits messages", everything,
         lambda: _stocktwits(ticker, week, day)),
        ("bluesky", "Social", "Bluesky posts", everything,
         lambda: bluesky.fetch_bluesky_posts(ticker, week, day, name=social._company_name(ticker))[0]),
        ("reddit", "Social", "Reddit posts (public feed; Reddit issues no API keys)",
         everything, lambda: reddit_api.fetch_reddit_posts(
             ticker, list(social.subreddits_for(ticker)), start_date=week, end_date=day)[0]),
        ("reddit_mentions", "Social", "Reddit mention counts (ApeWisdom)", everything,
         lambda: _mentions(ticker, day)),
    ]


def _filings(ticker: str, day: str) -> str:
    try:
        return sec_filings.get_company_filings(ticker, day)
    except NoMarketDataError:
        return "NOT_APPLICABLE: not a US SEC filer; its exchange announcements are not available here"


def _mentions(ticker: str, day: str) -> str:
    suffix = social.exchange_suffix(ticker)
    if suffix:
        return f"NOT_APPLICABLE: ApeWisdom tracks US tickers and crypto, not {suffix} listings"
    return apewisdom.reddit_buzz(ticker, day)[0]


def _stocktwits(ticker: str, week: str, day: str) -> str:
    suffix = social.exchange_suffix(ticker)
    if suffix:
        return f"NOT_APPLICABLE: StockTwits lists US securities and crypto, not {suffix} listings"
    return fetch_stocktwits_messages(ticker, limit=30, start_date=week, end_date=day)


def _run(check, kind: str) -> dict[str, Any]:
    identifier, group, label, applies, fetch = check
    row: dict[str, Any] = {"id": identifier, "group": group, "label": label}
    if kind not in applies:
        return {**row, "status": "not_applicable", "seconds": 0.0, "chars": 0,
                "detail": f"Does not apply to a {'fund' if kind == 'etf' else kind} instrument"}
    started = time.monotonic()
    try:
        text = str(fetch())
        status = "not_applicable" if text.startswith("NOT_APPLICABLE") else _classify(text)
        detail = " ".join(text.split())[:240]
    except VendorNotConfiguredError as exc:
        text, status, detail = "", "not_configured", str(exc)
    except VendorUnavailableError as exc:
        text, status, detail = "", "unavailable", str(exc)
    except NoMarketDataError as exc:
        text, status, detail = "", "empty", str(exc)
    except Exception as exc:  # noqa: BLE001 - a check reports a failure, it never raises one
        text, status, detail = "", "error", f"{type(exc).__name__}: {exc}"[:240]
    return {**row, "status": status, "seconds": round(time.monotonic() - started, 1), "chars": len(text),
            "detail": detail}


def check_sources(ticker: str, as_of_date: str | None = None, config: dict | None = None) -> dict[str, Any]:
    """Every source's answer for ``ticker``: its status, time taken and the start of what it said."""
    day = as_of_date or get_current_date()
    symbol = normalize_symbol(ticker.strip().upper())
    with run_config(config or {}):
        kind = _kind(symbol)
        plan = checks(symbol, day)
        # Sources are independent sites; asked side by side the check takes as
        # long as the slowest. Each gets a copy of this context, taken here, so
        # it reads the run's config from its worker thread.
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = [future.result() for future in
                    [pool.submit(copy_context().run, _run, check, kind) for check in plan]]
    counted = [row for row in rows if row["status"] != "not_applicable"]
    working = sum(1 for row in counted if row["status"] == "ok")
    return {"ticker": symbol, "kind": kind, "as_of": day, "working": working, "applicable": len(counted),
            "sources": rows, "keys": key_status()}


def key_status() -> list[dict[str, Any]]:
    """Which optional keys are set, without their values."""
    return [{**key, "configured": all(os.getenv(name, "").strip() for name in key["env"])} for key in OPTIONAL_KEYS]

