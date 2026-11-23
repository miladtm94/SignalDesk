"""What an exchange-traded fund holds, costs and has returned, from Yahoo Finance (fork-owned).

A fund has no income statement, earnings or insiders, so the fundamentals
analyst's company tools all came back empty for SPY, VAS.AX or NDQ.AX and the
report was written from a price and a P/E. A fund is judged on other things:
what it holds and how concentrated that is, its sector mix, what it costs, how
large it is, what it yields and what it has returned.

Yahoo's fund data is today's, with no history, so a run dated in the past is
told it is withheld.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pandas as pd
import yfinance as yf

from tradingagents.dataflows.date_window import get_current_date, is_historical
from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors.yahoo.common import raise_for_empty, yf_retry

logger = logging.getLogger(__name__)

FUND_TYPES = frozenset({"ETF", "MUTUALFUND"})
_SECTORS = {
    "realestate": "Real estate", "consumer_cyclical": "Consumer cyclical", "basic_materials": "Basic materials",
    "consumer_defensive": "Consumer defensive", "technology": "Technology",
    "communication_services": "Communication services", "financial_services": "Financial services",
    "utilities": "Utilities", "industrials": "Industrials", "energy": "Energy", "healthcare": "Healthcare",
}
_ASSETS = (("stockPosition", "Stocks"), ("bondPosition", "Bonds"), ("cashPosition", "Cash"),
           ("preferredPosition", "Preferred"), ("convertiblePosition", "Convertibles"), ("otherPosition", "Other"))


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(number) else number


def _pct(fraction: float | None, digits: int = 1) -> str | None:
    return None if fraction is None else f"{fraction * 100:.{digits}f}%"


def _big(value: float | None, currency: str = "") -> str | None:
    if value is None:
        return None
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(value) >= size:
            return f"{value / size:,.2f}{unit} {currency}".strip()
    return f"{value:,.0f} {currency}".strip()


def quote_type(ticker: str) -> str | None:
    """Yahoo's instrument type for ``ticker`` (EQUITY, ETF, CRYPTOCURRENCY…), or None."""
    info = yf_retry(lambda: yf.Ticker(normalize_symbol(ticker)).info) or {}
    kind = info.get("quoteType")
    return str(kind).upper() if kind else None


def _expense_ratio(info: dict, operations) -> str | None:
    net = _num(info.get("netExpenseRatio"))           # in percent
    if net is not None:
        return f"{net:.2f}% a year"
    try:
        value = _num(operations.loc["Annual Report Expense Ratio"].iloc[0])   # a fraction
    except (AttributeError, KeyError, IndexError):
        value = None
    return None if value is None else f"{value * 100:.2f}% a year"


def _safe(read):
    """One section of Yahoo's fund data, or None when Yahoo has no such section."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - yfinance raises assorted errors per missing section
        logger.debug("Fund data section unavailable: %s", exc)
        return None


def get_fund_profile(ticker: str, as_of_date: str | None = None) -> str:
    """A fund's holdings, costs, size, yield and returns, as markdown."""
    canonical = normalize_symbol(ticker)
    day = as_of_date or get_current_date()
    if is_historical(day):
        return (f"# Fund profile for {canonical}\n# Point-in-time as of: {day}\n\n"
                f"Fund holdings, costs and returns are withheld for this date: Yahoo serves only "
                f"today's, and serving them would put post-decision information into a {day} analysis.")
    info = yf_retry(lambda: yf.Ticker(canonical).info) or {}
    if not info:
        raise_for_empty(ticker, canonical, "fund profile")
    kind = str(info.get("quoteType") or "").upper()
    if kind not in FUND_TYPES:
        return (f"NOT_A_FUND: {canonical} is listed as {kind or 'an unknown type'}, not a fund. "
                f"Use get_fundamentals and the statement tools for a company"
                + (", or get_crypto_profile for a crypto asset." if kind == "CRYPTOCURRENCY" else "."))
    fund = yf_retry(lambda: yf.Ticker(canonical).funds_data)
    currency = info.get("currency") or ""
    overview = _safe(lambda: fund.fund_overview) or {}
    operations = _safe(lambda: fund.fund_operations)
    lines = [f"# Fund profile for {canonical}", f"# As of: {get_current_date()} (Yahoo Finance; today's figures)", ""]
    description = _safe(lambda: fund.description)
    facts = [
        ("Name", info.get("longName") or info.get("shortName")),
        ("Issuer", overview.get("family") or info.get("fundFamily")),
        ("Category", overview.get("categoryName") or info.get("category")),
        ("Structure", overview.get("legalType") or info.get("legalType")),
        ("Listed since", _listed(info.get("fundInceptionDate"))),
        ("Assets under management", _big(_num(info.get("totalAssets")), currency)),
        ("Expense ratio", _expense_ratio(info, operations)),
        ("Distribution yield", _pct(_num(info.get("yield")), 2)),
        ("Beta (3 years)", info.get("beta3Year")),
    ]
    price, nav = _num(info.get("regularMarketPrice") or info.get("previousClose")), _num(info.get("navPrice"))
    if price and nav:
        facts.append(("Price against net asset value",
                      f"{price:,.2f} vs NAV {nav:,.2f} ({(price / nav - 1) * 100:+.2f}%)"))
    try:
        turnover = _num(operations.loc["Annual Holdings Turnover"].iloc[0])
    except (AttributeError, KeyError, IndexError):
        turnover = None
    facts.append(("Holdings turnover", _pct(turnover)))
    lines += [f"- {label}: {value}" for label, value in facts if value not in (None, "")]
    if description:
        lines += ["", str(description).strip()]

    returns = [("Year to date", _num(info.get("ytdReturn")), 1.0),            # already in percent
               ("3 months", _num(info.get("trailingThreeMonthReturns")), 1.0),
               ("3 years, a year", _num(info.get("threeYearAverageReturn")), 100.0),
               ("5 years, a year", _num(info.get("fiveYearAverageReturn")), 100.0)]
    shown = [f"{label} {value * scale:+.1f}%" for label, value, scale in returns if value is not None]
    if shown:
        lines += ["", "### Returns", "", "- " + "; ".join(shown)]

    assets = _safe(lambda: fund.asset_classes) or {}
    mix = [(label, _num(assets.get(key))) for key, label in _ASSETS]
    mix = [f"{label} {value * 100:.1f}%" for label, value in mix if value and value >= 0.001]
    if mix:
        lines += ["", "### Asset mix", "", "- " + ", ".join(mix)]

    holdings = _safe(lambda: fund.top_holdings)
    if isinstance(holdings, pd.DataFrame) and not holdings.empty:
        weights = [w for w in (_num(v) for v in holdings["Holding Percent"]) if w is not None]
        lines += ["", f"### Top holdings ({len(holdings)} largest: {sum(weights) * 100:.1f}% of the fund)", "",
                  "| Holding | Symbol | Weight |", "|---|---|---:|"]
        for symbol, row in holdings.iterrows():
            lines.append(f"| {row.get('Name', '')} | {symbol} | {(_num(row.get('Holding Percent')) or 0) * 100:.2f}% |")

    sectors = _safe(lambda: fund.sector_weightings) or {}
    ranked = sorted(((_SECTORS.get(k, k), _num(v)) for k, v in sectors.items()), key=lambda r: r[1] or 0, reverse=True)
    ranked = [f"{label} {value * 100:.1f}%" for label, value in ranked if value and value >= 0.001]
    if ranked:
        lines += ["", "### Sector weights", "", "- " + ", ".join(ranked)]

    equity = _safe(lambda: fund.equity_holdings)
    if isinstance(equity, pd.DataFrame) and not equity.empty:
        # Yahoo gives these as yields (earnings/price); the multiple is the inverse.
        multiples = []
        for label, row in (("P/E", "Price/Earnings"), ("P/B", "Price/Book"), ("P/S", "Price/Sales"),
                           ("P/CF", "Price/Cashflow")):
            try:
                value = _num(equity.loc[row].iloc[0])
            except (KeyError, IndexError):
                value = None
            if value and value > 0:
                multiples.append(f"{label} {1 / value:.1f}")
        if multiples:
            lines += ["", "### Valuation of the portfolio", "", "- " + ", ".join(multiples)]
    if len(lines) <= 4:
        raise NoMarketDataError(ticker, canonical, "Yahoo lists no fund data")
    return "\n".join(lines) + "\n"


def _listed(stamp) -> str | None:
    value = _num(stamp)
    return None if value is None else datetime.fromtimestamp(value, tz=UTC).strftime("%Y-%m-%d")
