"""How a book is built and how it has done, from prices and profiles alone (fork-owned).

The first half of a portfolio review calls no model, so it is free and
repeatable. It prices every holding, converts it into the caller's currency at
today's rate, and answers what a portfolio manager asks before looking at any
single position:

- What is the book? Its value, cash, weights, and where the money sits by asset
  class, market, currency and sector.
- How concentrated is it really? Single-name weights, and the groups of
  holdings that move together: six tech names and a Nasdaq fund are one bet.
- How risky is it? Volatility, drawdown, beta, and the share of the risk each
  holding brings, against the benchmarks the caller could own instead.
- How has it done? Today's holdings carried back over 1, 3, 6 and 12 months and
  the year to date, against the S&P 500, the ASX 200, the world and a blend of
  the book's own markets, every series in the caller's currency.
- Is each holding still in shape? Trend, weekly setup, the level that ends it,
  fundamentals, consensus and the next report.

Performance is that of the book as it stands today, held over each window. The
console knows positions, not trades, so buys and sells inside a window are not
seen; the cost-basis P/L is the record of what was actually paid.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from tradingagents.dataflows.errors import VendorError
from tradingagents.dataflows.symbols import crypto_base, normalize_symbol
from tradingagents.dataflows.vendors.yahoo import screen as yahoo_screen
from tradingagents.screener import engine

logger = logging.getLogger(__name__)

Progress = Callable[[str, int, int], None]

BENCHMARKS: dict[str, dict[str, str]] = {
    "SPY": {"label": "S&P 500", "currency": "USD", "note": "SPDR S&P 500 ETF, distributions reinvested"},
    "QQQ": {"label": "Nasdaq 100", "currency": "USD", "note": "Invesco QQQ, distributions reinvested"},
    "STW.AX": {"label": "ASX 200", "currency": "AUD", "note": "SPDR S&P/ASX 200 Fund, distributions reinvested"},
    "ACWI": {"label": "World", "currency": "USD", "note": "iShares MSCI ACWI, developed and emerging markets"},
    "BTC-USD": {"label": "Bitcoin", "currency": "USD", "note": "Bitcoin in US dollars"},
}
# The market each holding is measured against, and what the blended benchmark holds for it.
MARKET_BENCHMARK = {"us": "SPY", "au": "STW.AX", "crypto": "BTC-USD", "other": "ACWI"}
MARKET_LABELS = {"us": "United States", "au": "Australia", "crypto": "Crypto", "other": "International",
                 "cash": "Cash"}
KIND_LABELS = {"stock": "Shares", "etf": "Share funds (ETFs)", "fund": "Managed funds", "crypto": "Crypto",
               "bonds": "Bond and cash funds", "commodities": "Gold and commodities", "other": "Other", "cash": "Cash"}
# Trailing periods by the calendar, each ending today: counting sessions breaks on a book that
# trades on two exchanges (a US + ASX calendar has about 260 days a year, so 252 sessions fell
# two weeks short of a year) or holds a coin that trades every day.
WINDOWS: dict[str, pd.DateOffset | None] = {
    "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3), "6M": pd.DateOffset(months=6), "YTD": None,
    "1Y": pd.DateOffset(years=1)}
VIX = "^VIX"

# What a review checks the book against. The limits are conventions an adviser
# would start from, not fitted numbers; the caller picks the profile.
RISK_PROFILES: dict[str, dict[str, Any]] = {
    "conservative": {"label": "Conservative", "max_position": 8.0, "max_cluster": 35.0, "max_vol_ratio": 0.9,
                     "description": "Capital first: small single positions, a cash buffer, risk below the market."},
    "balanced": {"label": "Balanced", "max_position": 12.0, "max_cluster": 50.0, "max_vol_ratio": 1.15,
                 "description": "Growth with control: no name above about an eighth of the book, risk near the market."},
    "growth": {"label": "Growth", "max_position": 18.0, "max_cluster": 60.0, "max_vol_ratio": 1.4,
               "description": "Concentrated in conviction names, accepting more volatility than the market."},
    "aggressive": {"label": "Aggressive", "max_position": 25.0, "max_cluster": 75.0, "max_vol_ratio": 1.8,
                   "description": "A few big bets and deep drawdowns accepted for the upside."},
}
# A fund holds many companies, so it may be a larger share of the book than one company.
FUND_LIMIT_MULTIPLE = 3.0
# Cash, in percent of the book, that suits each horizon: a swing trader keeps powder dry.
CASH_BANDS = {"swing": (10.0, 40.0), "position": (5.0, 25.0), "long_term": (2.0, 15.0)}
CLUSTER_CORRELATION = 0.7
MIN_OVERLAP = 60
MIN_OVERLAP_WEEKS = 30
HEALTH_WEIGHTS = {"concentration": 0.20, "diversification": 0.20, "risk": 0.20, "trend": 0.20, "stops": 0.10,
                  "cash": 0.10}
HEALTH_LABELS = {"concentration": "Concentration", "diversification": "Diversification", "risk": "Risk vs market",
                 "trend": "Trend health", "stops": "Broken setups", "cash": "Cash buffer"}

# Prices quoted in a currency's minor unit (London in pence).
_MINOR_UNITS = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01), "ILA": ("ILS", 0.01)}
_SUFFIX_CURRENCY = {
    "AX": "AUD", "NZ": "NZD", "TO": "CAD", "V": "CAD", "NE": "CAD", "L": "GBP", "IL": "USD", "HK": "HKD",
    "T": "JPY", "SS": "CNY", "SZ": "CNY", "KS": "KRW", "KQ": "KRW", "TW": "TWD", "TWO": "TWD", "SI": "SGD",
    "NS": "INR", "BO": "INR", "JK": "IDR", "BK": "THB", "KL": "MYR", "DE": "EUR", "F": "EUR", "PA": "EUR",
    "AS": "EUR", "BR": "EUR", "MI": "EUR", "MC": "EUR", "LS": "EUR", "VI": "EUR", "HE": "EUR", "IR": "EUR",
    "SW": "CHF", "ST": "SEK", "OL": "NOK", "CO": "DKK", "WA": "PLN", "SA": "BRL", "MX": "MXN", "JO": "ZAR",
    "TA": "ILS", "SR": "SAR",
}
_PAIR = re.compile(r"^[A-Z0-9]+-([A-Z]{3,4})$")
_KINDS = {"EQUITY": "stock", "ETF": "etf", "MUTUALFUND": "fund", "CRYPTOCURRENCY": "crypto"}


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None or not math.isfinite(value) else round(float(value), digits)


def suffix_currency(symbol: str) -> str | None:
    """The currency a symbol is quoted in, from its spelling alone (NXT.AX in AUD, BTC-USD in USD)."""
    pair = _PAIR.match(symbol)
    if pair:
        return "USD" if pair.group(1) in ("USDT", "USDC") else pair.group(1)
    if "." in symbol:
        return _SUFFIX_CURRENCY.get(symbol.rsplit(".", 1)[1])
    return None if symbol.startswith("^") or "=" in symbol else "USD"


def market_of(symbol: str, kind: str) -> str:
    if kind == "crypto":
        return "crypto"
    if symbol.endswith(".AX"):
        return "au"
    if "." not in symbol and not symbol.startswith("^") and "=" not in symbol:
        return "us"
    return "other"


# What a fund holds, read from its name: NDQ.AX lists in Sydney and holds the Nasdaq 100.
# Whole words (a trailing * takes any ending); the first match wins, so "ex-Australia"
# is read before "Australia".
_FUND_EXPOSURE = (
    (("BITCOIN", "ETHEREUM", "CRYPTO*"), "crypto", "BTC-USD"),
    (("EX AUSTRALIA", "EX-AUSTRALIA", "EX-AUS", "GLOBAL", "WORLD", "INTERNATIONAL", "ACWI", "ALL COUNTRY",
      "ALL-WORLD", "DEVELOPED", "EMERGING", "ASIA", "EUROPE*", "JAPAN*", "CHINA", "INDIA", "EAFE"), "other", "ACWI"),
    (("NASDAQ*",), "us", "QQQ"),
    (("S&P 500", "S&P500", "U.S.", "US", "USA", "AMERICA*", "TOTAL STOCK MARKET", "RUSSELL", "DOW JONES"), "us", "SPY"),
    (("ASX", "AUSTRALIA*"), "au", "STW.AX"),
)
_DEFENSIVE = (("BOND*", "TREASUR*", "FIXED INCOME", "CREDIT", "AGGREGATE", "GOVERNMENT", "CASH", "MONEY MARKET"), "bonds")
_REAL = (("GOLD", "SILVER", "COMMODIT*", "PRECIOUS"), "commodities")


def _has(text: str, word: str) -> bool:
    tail = "" if word.endswith("*") else r"(?![A-Z0-9])"
    return re.search(r"(?<![A-Z0-9])" + re.escape(word.rstrip("*")) + tail, text) is not None


def exposure(symbol: str, kind: str, profile: dict[str, Any]) -> tuple[str, str, str]:
    """(market, benchmark, asset class) for a holding: where its money is, not where it lists."""
    market = market_of(symbol, kind)
    if kind not in ("etf", "fund"):
        return market, MARKET_BENCHMARK[market], "crypto" if kind == "crypto" else "stock"
    text = f" {profile.get('longName') or ''} {profile.get('shortName') or ''} {profile.get('category') or ''} ".upper()
    asset = next((label for words, label in (_DEFENSIVE, _REAL) if any(_has(text, w) for w in words)), kind)
    for words, where, benchmark in _FUND_EXPOSURE:
        if any(_has(text, word) for word in words):
            return where, benchmark, asset
    return market, MARKET_BENCHMARK[market], asset


# Markets that close before New York opens: their close on a date mostly prices the US session before it.
_EARLY_CLOSE = (".AX", ".NZ", ".T", ".HK", ".KS", ".KQ", ".SS", ".SZ", ".TW", ".TWO", ".SI", ".JK", ".BK", ".KL",
                ".NS", ".BO")


def _aligned(series: pd.Series, symbol: str | None) -> pd.Series:
    """The series dated by the New York session it reflects: a Sydney close moves back one trading day."""
    if not symbol or not symbol.endswith(_EARLY_CLOSE):
        return series
    index = series.index
    back = np.where(index.dayofweek == 0, 3, 1)       # Monday's close prices Friday's session
    return pd.Series(series.to_numpy(), index=index - pd.to_timedelta(back, unit="D"))


def _aligned_frame(series: dict[str, pd.Series]) -> pd.DataFrame:
    frame = pd.DataFrame({symbol: _aligned(s, symbol) for symbol, s in series.items()})
    return frame.sort_index().ffill()


def _weekly(series: pd.Series | pd.DataFrame) -> pd.Series | pd.DataFrame:
    """Friday closes. Even aligned, daily moves of markets in different time zones do not line up."""
    return series.resample("W-FRI").last().dropna(how="all")


def _closes(frame: pd.DataFrame | None) -> pd.Series | None:
    """Positive closes by calendar day, one per day."""
    if frame is None or frame.empty:
        return None
    series = pd.Series(frame["Close"].astype(float).to_numpy(),
                       index=pd.to_datetime(frame["Date"]).dt.normalize())
    series = series[series > 0]
    series = series[~series.index.duplicated(keep="last")].sort_index()
    return series if not series.empty else None


def _cut(offset: pd.DateOffset | None, today: date) -> pd.Timestamp:
    """The day a period starts: today less ``offset``, or the year's eve for the year to date."""
    return pd.Timestamp(today.year, 1, 1) - pd.Timedelta(days=1) if offset is None else pd.Timestamp(today) - offset


def _start(series: pd.Series | None, offset: pd.DateOffset | None, today: date) -> tuple[pd.Timestamp, float] | None:
    """The close a period starts from: the last on or before its start day, with its date. None when
    the series does not reach back that far."""
    if series is None or series.empty:
        return None
    cut = _cut(offset, today)
    before = series[series.index <= cut]
    if before.empty or not float(before.iloc[-1]):
        return None
    return before.index[-1], float(before.iloc[-1])


def _dated_return(series: pd.Series | None, offset: pd.DateOffset | None, today: date) -> float | None:
    """Percent change from a period's start to the latest close. Every period ends today, so a share
    whose last close was two days ago and an account that also holds a coin cover the same span."""
    start = _start(series, offset, today)
    return None if start is None else (float(series.iloc[-1]) / start[1] - 1) * 100


def _per_year(calendar: pd.DatetimeIndex) -> int:
    """Observations a year on this calendar, to annualise volatility: 252 on one exchange, ~260 on two, 365 for coins."""
    span = (calendar[-1] - calendar[0]).days / 365.25 if len(calendar) > 1 else 0
    return round(len(calendar) / span) if span >= 0.5 else 252


def _aggregate(book: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per instrument: units summed over accounts, cost kept in the average price's currency."""
    rows: dict[str, dict[str, Any]] = {}
    for position in book.get("positions") or []:
        ticker = str(position.get("ticker") or "").strip().upper()
        quantity = _num(position.get("quantity")) or 0.0
        if not ticker or not quantity:
            continue
        row = rows.setdefault(ticker, {"ticker": ticker, "symbol": normalize_symbol(ticker), "quantity": 0.0,
                                       "cost": 0.0, "costed": 0.0, "cost_currency": None, "accounts": []})
        row["quantity"] += quantity
        average = _num(position.get("average_price"))
        if average and average > 0:
            row["cost"] += quantity * average
            row["costed"] += quantity
            row["cost_currency"] = row["cost_currency"] or position.get("currency")
        account = position.get("account")
        if account and account not in row["accounts"]:
            row["accounts"].append(account)
    return list(rows.values())


def _cash_rows(book: dict[str, Any]) -> list[tuple[float, str | None, str | None]]:
    """(amount, currency, account) for each cash balance, or the one cash figure in the book's currency."""
    balances = book.get("cash_balances") or []
    if balances:
        return [(float(b.get("amount") or 0), b.get("currency") or book.get("currency"), b.get("account"))
                for b in balances]
    cash = _num(book.get("cash"))
    return [(cash, book.get("currency"), None)] if cash else []


# A daily FX close this far from its neighbours' median is a bad tick, not a move.
FX_SPIKE = 0.08
# Sources for one rate that disagree by more than this on the latest day are reported.
FX_DISAGREEMENT = 0.01


class _Fx:
    """Daily exchange rates into the review's currency, from Yahoo's ``XXXYYY=X`` pairs.

    One pair can carry a bad tick (GBPAUD=X and 1/AUDGBP=X differed by 2.8% on one day in
    2026), so each rate is the daily median of up to three readings: the direct pair, the
    inverse pair, and the cross through the US dollar. Isolated spikes are dropped first.
    """

    def __init__(self, frames: dict[str, pd.DataFrame], base: str) -> None:
        self.base, self._frames, self._series = base, frames, {}
        self.notes: list[str] = []

    @staticmethod
    def symbols(currencies: set[str], base: str) -> list[str]:
        majors = {_MINOR_UNITS.get(c, (c, 1.0))[0] for c in currencies if c} - {base}
        out: list[str] = []
        for c in sorted(majors):
            out += [f"{c}{base}=X", f"{base}{c}=X"]
            if "USD" not in (c, base):
                out += [f"{c}USD=X", f"USD{c}=X", f"USD{base}=X", f"{base}USD=X"]
        return list(dict.fromkeys(out))

    @staticmethod
    def _clean(series: pd.Series | None) -> pd.Series | None:
        if series is None or len(series) < 5:
            return series
        reference = series.rolling(7, center=True, min_periods=3).median()
        return series[np.log(series / reference).abs().fillna(0) <= FX_SPIKE]

    def _pair(self, source: str, target: str) -> list[pd.Series]:
        """Readings of units of ``target`` per ``source``: the direct pair and the inverted reverse one."""
        direct = self._clean(_closes(self._frames.get(f"{source}{target}=X")))
        inverse = self._clean(_closes(self._frames.get(f"{target}{source}=X")))
        return [s for s in (direct, None if inverse is None else 1 / inverse) if s is not None and not s.empty]

    @staticmethod
    def _combine(readings: list[pd.Series]) -> pd.Series | None:
        if not readings:
            return None
        frame = pd.concat(readings, axis=1).sort_index().ffill(limit=3)
        return frame.median(axis=1, skipna=True).dropna()

    def series(self, currency: str) -> pd.Series | None:
        """Units of the base currency per unit of ``currency``, daily; None when Yahoo has no rate."""
        major, scale = _MINOR_UNITS.get(currency, (currency, 1.0))
        if major == self.base:
            return None
        if major not in self._series:
            readings = self._pair(major, self.base)
            if "USD" not in (major, self.base):
                to_usd, usd_to_base = self._combine(self._pair(major, "USD")), self._combine(self._pair("USD", self.base))
                if to_usd is not None and usd_to_base is not None:
                    index = to_usd.index.union(usd_to_base.index)
                    cross = (to_usd.reindex(index).ffill() * usd_to_base.reindex(index).ffill()).dropna()
                    if not cross.empty:
                        readings.append(cross)
            combined = self._combine(readings)
            if combined is not None and len(readings) > 1:
                latest = [float(r.iloc[-1]) for r in readings]
                spread = max(latest) / min(latest) - 1 if min(latest) > 0 else 0.0
                if spread > FX_DISAGREEMENT:
                    self.notes.append(f"{major}→{self.base} sources differ by {spread * 100:.1f}% on the latest day; "
                                      f"their median, {float(combined.iloc[-1]):.4f}, is used.")
            self._series[major] = combined
        found = self._series[major]
        return None if found is None else found * scale

    def known(self, currency: str | None) -> bool:
        if not currency:
            return False
        major = _MINOR_UNITS.get(currency, (currency, 1.0))[0]
        return major == self.base or self.series(currency) is not None

    def now(self, currency: str | None) -> float | None:
        """Today's rate; 1 for the base currency, None when unknown."""
        if not currency:
            return None
        major, scale = _MINOR_UNITS.get(currency, (currency, 1.0))
        if major == self.base:
            return scale
        found = self.series(currency)
        return None if found is None or found.empty else float(found.iloc[-1])

    def on(self, currency: str | None, when: pd.Timestamp) -> float | None:
        """The rate in force at the close on ``when``: the last daily rate on or before it."""
        if not currency:
            return None
        major, scale = _MINOR_UNITS.get(currency, (currency, 1.0))
        if major == self.base:
            return scale
        found = self.series(currency)
        if found is None:
            return None
        before = found[found.index <= when]
        return float(before.iloc[-1]) if len(before) else float(found.iloc[0])

    def latest_dates(self, currencies: set[str], after: pd.Timestamp) -> pd.DatetimeIndex:
        """Days with a rate after ``after``: an FX move since the last share close still moves the book."""
        dates = pd.DatetimeIndex([])
        for currency in currencies:
            found = self.series(currency) if currency else None
            if found is not None:
                dates = dates.union(found.index[found.index > after])
        return dates

    def convert(self, prices: pd.Series, currency: str, calendar: pd.DatetimeIndex) -> pd.Series | None:
        """A price series in the base currency on ``calendar``; None when the rate is unknown."""
        major, scale = _MINOR_UNITS.get(currency, (currency, 1.0))
        local = prices.reindex(calendar.union(prices.index)).ffill().reindex(calendar)
        if major == self.base:
            return local * scale
        rate = self.series(currency)
        if rate is None:
            return None
        return local * rate.reindex(calendar.union(rate.index)).ffill().reindex(calendar).bfill()


def _calendar(closes: dict[str, pd.Series], kinds: dict[str, str]) -> pd.DatetimeIndex:
    """Trading days of the listed holdings (or of the coins, when the book is only crypto), last two years."""
    listed = [s for sym, s in closes.items() if kinds.get(sym) != "crypto"]
    pool = listed or list(closes.values())
    index = pool[0].index
    for series in pool[1:]:
        index = index.union(series.index)
    return index[index >= index[-1] - pd.Timedelta(days=730)]


def _drawdown(series: pd.Series) -> float | None:
    if series is None or len(series) < 2:
        return None
    return float((series / series.cummax() - 1).min() * 100)


def _beta(returns: pd.Series, bench: pd.Series, minimum: int = MIN_OVERLAP) -> tuple[float | None, float | None]:
    joined = pd.concat([returns, bench], axis=1, join="inner").dropna()
    if len(joined) < minimum or joined.iloc[:, 1].var() == 0:
        return None, None
    cov = joined.cov().iloc[0, 1]
    return float(cov / joined.iloc[:, 1].var()), float(joined.corr().iloc[0, 1])


def _clusters(corr: pd.DataFrame, weights: dict[str, float]) -> list[dict[str, Any]]:
    """Holdings that move together (correlation of daily returns over a year at or above the threshold)."""
    parent = {s: s for s in corr.columns}

    def find(s: str) -> str:
        while parent[s] != s:
            parent[s] = parent[parent[s]]
            s = parent[s]
        return s

    columns = list(corr.columns)
    for i, a in enumerate(columns):
        for b in columns[i + 1:]:
            value = corr.loc[a, b]
            if pd.notna(value) and value >= CLUSTER_CORRELATION:
                parent[find(a)] = find(b)
    groups: dict[str, list[str]] = {}
    for symbol in columns:
        groups.setdefault(find(symbol), []).append(symbol)
    out = []
    for members in groups.values():
        if len(members) < 2:
            continue
        pairs = [corr.loc[a, b] for i, a in enumerate(members) for b in members[i + 1:] if pd.notna(corr.loc[a, b])]
        members = sorted(members, key=lambda s: -abs(weights.get(s, 0)))
        out.append({"members": members, "weight": round(sum(weights.get(s, 0) for s in members), 2),
                    "correlation": _round(float(np.mean(pairs)) if pairs else None)})
    return sorted(out, key=lambda c: -c["weight"])


def _breakdown(values: dict[str, float], labels: dict[str, str], total: float) -> list[dict[str, Any]]:
    rows = [{"key": key, "label": labels.get(key, key), "value": round(value, 2),
             "pct": round(value / total * 100, 2) if total else None}
            for key, value in values.items() if abs(value) > 0.005]
    return sorted(rows, key=lambda r: -r["value"])


def _linear(value: float, good: float, bad: float) -> float:
    """100 at ``good`` or better, 0 at ``bad`` or worse, straight between."""
    if good == bad:
        return 100.0
    return max(0.0, min(100.0, (value - bad) / (good - bad) * 100))


def _grade(score: float) -> str:
    return "A" if score >= 80 else "B" if score >= 65 else "C" if score >= 50 else "D" if score >= 35 else "E"


def _regime(symbol: str, frame: pd.DataFrame | None) -> dict[str, Any] | None:
    if frame is None:
        return None
    factor = engine.price_factors(frame)
    if factor is None:
        return None
    rising = dict(factor["checks"]).get("200-day average rising") if factor["checks"] else None
    above = factor["above_200"]
    state = "uptrend" if above and rising else "downtrend" if above is False and not rising else "mixed"
    text = {"uptrend": "above a rising 200-day average: the tide is helping",
            "downtrend": "below a falling 200-day average: longs fight the tide",
            "mixed": "the price and its 200-day average disagree: a market in transition"}[state]
    return {"benchmark": symbol, "label": BENCHMARKS.get(symbol, {}).get("label", symbol), "state": state,
            "text": text, "above_200": above, "rising_200": rising, "ret_3m": _round((factor["ret_3m"] or 0) * 100, 1),
            "from_high": _round(factor["pct_from_high"], 1)}


def review_book(
    book: dict[str, Any],
    *,
    currency: str | None = None,
    strategy: str | None = None,
    risk_profile: str = "balanced",
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Price, weigh and measure the book; raises ValueError when there is nothing to review.

    ``currency`` is the one every amount is reported in (the book's currency by
    default); ``strategy`` and ``risk_profile`` set the limits it is checked against.
    """
    def step(stage: str, done: int = 0, total: int = 0) -> None:
        if progress:
            progress(stage, done, total)

    rows = _aggregate(book)
    if not rows:
        raise ValueError("The book has no positions to review: save your holdings first.")
    base = (currency or book.get("currency") or "USD").strip().upper()
    limits = RISK_PROFILES.get(risk_profile) or RISK_PROFILES["balanced"]
    today = date.today()
    notes: list[str] = []

    step("Reading what each holding is", 0, len(rows))
    profiles = yahoo_screen.profiles([r["symbol"] for r in rows])
    for row in rows:
        profile = profiles.get(row["symbol"], {})
        kind = _KINDS.get(str(profile.get("quoteType") or "").upper())
        if kind is None:
            kind = "crypto" if crypto_base(row["symbol"]) or _PAIR.match(row["symbol"]) else "stock"
        row["kind"], row["profile"] = kind, profile
        row["currency"] = profile.get("currency") or suffix_currency(row["symbol"]) or row["cost_currency"]
        row["market"] = market_of(row["symbol"], kind)
        row["exposure"], row["benchmark"], row["asset_class"] = exposure(row["symbol"], kind, profile)
        if row["benchmark"] == row["symbol"]:
            # SPY measured against itself says nothing; a coin's own index is Bitcoin, Bitcoin's none.
            row["benchmark"] = None if kind == "crypto" else "ACWI"

    cash_rows = _cash_rows(book)
    currencies = {r["currency"] for r in rows if r["currency"]} | {c for _, c, _ in cash_rows if c} | {
        spec["currency"] for spec in BENCHMARKS.values()} | {r["cost_currency"] for r in rows if r["cost_currency"]}
    benchmarks = list(BENCHMARKS)
    symbols = [r["symbol"] for r in rows] + benchmarks + _Fx.symbols(currencies, base)
    if any(r["market"] == "us" for r in rows):
        symbols.append(VIX)
    step("Downloading two years of prices", 0, len(symbols))
    try:
        frames = yahoo_screen.daily_bars(symbols, years=2)
    except VendorError as exc:
        raise ValueError(f"Prices could not be read: {exc}") from exc
    fx = _Fx(frames, base)

    step("Pricing the book", 0, len(rows))
    closes: dict[str, pd.Series] = {}
    priced, unpriced = [], []
    for row in rows:
        series = _closes(frames.get(row["symbol"]))
        if series is None:
            unpriced.append(row["ticker"])
            row["error"] = f"Yahoo Finance has no prices for {row['symbol']}: check the symbol on the Holdings page."
            continue
        if not fx.known(row["currency"]):
            unpriced.append(row["ticker"])
            row["error"] = f"No {row['currency']}→{base} exchange rate, so {row['ticker']} could not be valued in {base}."
            continue
        closes[row["symbol"]] = series
        priced.append(row)
    if not priced:
        raise ValueError("None of the holdings could be priced: " + " ".join(r["error"] for r in rows if r.get("error")))
    kinds = {r["symbol"]: r["kind"] for r in priced}
    calendar = _calendar(closes, kinds)
    # The book is worth its last prices at today's exchange rate: when the rate has moved since the
    # last share close (a US holiday, a weekend), those days join the calendar.
    calendar = calendar.union(fx.latest_dates({r["currency"] for r in priced} | {
        spec["currency"] for spec in BENCHMARKS.values()}, calendar[-1]))
    annual = _per_year(calendar)

    # Each holding's value in the review currency on every day of the calendar.
    base_prices: dict[str, pd.Series] = {}
    values: dict[str, pd.Series] = {}
    for row in priced:
        series = fx.convert(closes[row["symbol"]], row["currency"], calendar)
        first = closes[row["symbol"]].index[0]
        if first > calendar[0] + pd.Timedelta(days=10):
            notes.append(f"{row['ticker']} has prices only from {first.date().isoformat()}; before that the "
                         "trailing figures hold it at its first price.")
        series = series.bfill()
        base_prices[row["symbol"]] = series
        values[row["symbol"]] = series * row["quantity"]
    value_frame = pd.DataFrame(values)
    invested_series = value_frame.sum(axis=1)

    cash_base = 0.0
    cash_by_currency: dict[str, float] = {}
    for amount, ccy, _account in cash_rows:
        rate = fx.now(ccy or base) if (ccy or base) != base else 1.0
        if rate is None:
            notes.append(f"Cash of {amount:,.0f} {ccy} is left out: no {ccy}→{base} rate.")
            continue
        cash_base += amount * rate
        cash_by_currency[ccy or base] = cash_by_currency.get(ccy or base, 0.0) + amount * rate

    invested = float(invested_series.iloc[-1])
    total = invested + cash_base
    if total <= 0:
        raise ValueError("The book's value is zero or negative: check quantities and cash.")
    gross = float(value_frame.iloc[-1].abs().sum())

    # --- per holding ---------------------------------------------------------------------
    step("Measuring each holding", 0, len(priced))
    bench_local = {sym: _closes(frames.get(sym)) for sym in benchmarks}
    bench_base: dict[str, pd.Series] = {}
    for sym, spec in BENCHMARKS.items():
        local = bench_local.get(sym)
        if local is None:
            notes.append(f"No prices for the {spec['label']} benchmark ({sym}).")
            continue
        converted = fx.convert(local, spec["currency"], calendar)
        if converted is not None:
            bench_base[sym] = converted.bfill()

    # Co-movement is measured on two years of weekly returns in the review currency:
    # the ASX closes before New York opens, so a Sydney-listed Nasdaq fund and QQQ
    # move on different days and their daily returns look unrelated.
    weekly = _weekly(_aligned_frame(base_prices)).pct_change().iloc[-104:]
    weights_inv = {sym: float(value_frame[sym].iloc[-1]) / invested if invested else 0.0 for sym in value_frame}
    cov = weekly.cov() * 52
    w = np.array([weights_inv[s] for s in weekly.columns])
    port_var = float(w @ cov.to_numpy() @ w) if len(w) else 0.0
    risk_share = {}
    if port_var > 0:
        contribution = w * (cov.to_numpy() @ w) / port_var * 100
        risk_share = dict(zip(weekly.columns, contribution, strict=True))
    corr = weekly.corr(min_periods=MIN_OVERLAP_WEEKS) if len(weekly.columns) > 1 else pd.DataFrame()
    book_weights = {sym: float(value_frame[sym].iloc[-1]) / total * 100 for sym in value_frame}
    clusters = _clusters(corr, book_weights) if not corr.empty else []
    cluster_of = {member: index for index, cluster in enumerate(clusters) for member in cluster["members"]}

    holdings_out = []
    for done, row in enumerate(priced, start=1):
        symbol, profile = row["symbol"], row["profile"]
        series = closes[symbol]
        frame = frames[symbol]
        price = float(series.iloc[-1])
        rate = fx.now(row["currency"]) or 1.0
        value_base = float(value_frame[symbol].iloc[-1])
        factor = engine.price_factors(frame)
        try:
            structure = engine._structure(frame)
        except Exception as exc:  # noqa: BLE001 - one odd series must not end the review
            logger.debug("No structure for %s: %s", symbol, exc)
            structure = None
        figures = engine.fundamentals({}, profile, price) if row["kind"] == "stock" and profile else {}
        earnings = engine._earnings_date(profile, {}, today.isoformat()) if profile else None
        flags = engine._flags(row["kind"], factor, structure, figures, earnings, today.isoformat(), True) if factor else []
        benchmark = row["benchmark"]
        bench = bench_base.get(benchmark) if benchmark else None
        own_year = 365 if row["kind"] == "crypto" else 252   # the holding's own trading days a year
        returns = {key: _round(_dated_return(series, offset, today), 2) for key, offset in WINDOWS.items()}
        # Against its benchmark in the review currency, on the same days: a Sydney-listed
        # Nasdaq fund is compared with QQQ in AUD, not with the ASX 200 or with QQQ in USD.
        relative = {}
        for key in ("3M", "1Y"):
            own = _dated_return(base_prices[symbol], WINDOWS[key], today)
            other = _dated_return(bench, WINDOWS[key], today)
            relative[key] = _round(own - other, 2) if own is not None and other is not None else None
        beta, correlation = (None, None)
        if bench is not None:
            pair = _weekly(_aligned_frame({symbol: base_prices[symbol], benchmark: bench})).pct_change().iloc[-104:]
            beta, correlation = _beta(pair[symbol], pair[benchmark], MIN_OVERLAP_WEEKS)

        cost_base = pnl_base = pnl_pct = average = None
        if row["costed"]:
            average = row["cost"] / row["costed"]
            cost_currency = row["cost_currency"] or row["currency"]
            cost_rate = fx.now(cost_currency) if cost_currency != base else 1.0
            if cost_rate is not None:
                # Units without a cost are valued at today's price so they add no gain or loss.
                uncosted = (row["quantity"] - row["costed"]) * price * rate
                cost_base = row["cost"] * cost_rate + uncosted
                pnl_base = value_base - cost_base
            if cost_currency == row["currency"] and average > 0:
                pnl_pct = (price / average - 1) * 100 * (1 if row["quantity"] > 0 else -1)
            elif cost_base:
                pnl_pct = pnl_base / abs(cost_base) * 100
        limit = limits["max_position"] * (FUND_LIMIT_MULTIPLE if row["kind"] in ("etf", "fund") else 1.0)
        weight = book_weights[symbol]
        invalidation = (structure or {}).get("invalidation")
        holdings_out.append({
            "ticker": row["ticker"], "symbol": symbol, "kind": row["kind"], "market": row["market"],
            "exposure": row["exposure"], "asset_class": row["asset_class"],
            "name": profile.get("longName") or profile.get("shortName") or row["ticker"],
            "sector": profile.get("sector") or (profile.get("category") if row["kind"] in ("etf", "fund") else None),
            "industry": profile.get("industry"), "currency": row["currency"], "accounts": row["accounts"],
            "quantity": row["quantity"], "price": price, "price_date": series.index[-1].date().isoformat(),
            "rate": _round(rate, 6), "average_price": _round(average, 6), "cost_currency": row["cost_currency"],
            "value": _round(row["quantity"] * price, 2), "value_base": round(value_base, 2),
            "weight": round(weight, 2), "weight_invested": round(weights_inv[symbol] * 100, 2),
            "cost_base": _round(cost_base), "pnl_base": _round(pnl_base), "pnl_pct": _round(pnl_pct),
            "returns": returns, "relative": relative, "benchmark": benchmark,
            "beta": _round(beta), "correlation": _round(correlation),
            "risk_share": _round(risk_share.get(symbol), 1),
            "volatility": _round(factor["volatility"], 1) if factor else _round(
                float(series.pct_change().iloc[-own_year:].std() * math.sqrt(own_year) * 100), 1),
            "drawdown": _round(factor["drawdown"], 1) if factor else _round(_drawdown(series.iloc[-own_year:]), 1),
            "atr_pct": _round(factor["atr_pct"], 2) if factor else None,
            "pct_from_high": _round(factor["pct_from_high"], 1) if factor else None,
            "pct_vs_50": _round(factor["pct_vs_50"], 1) if factor else None,
            "above_200": factor["above_200"] if factor else None,
            "checks_passed": factor["checks_passed"] if factor else None,
            "checks_total": factor["checks_total"] if factor else None,
            "structure": structure, "fundamentals": {k: _round(v, 4) for k, v in figures.items()},
            "next_earnings": earnings, "flags": flags,
            "cluster": cluster_of.get(symbol), "limit": limit, "over_limit": weight > limit,
            "below_invalidation": bool(invalidation and row["quantity"] > 0 and price < invalidation),
            "dividend_yield": _round(_num(profile.get("dividendYield")) or _num(profile.get("yield")), 4),
            "expense_ratio": _round(_num(profile.get("netExpenseRatio")), 3),
        })
        if done % 5 == 0:
            step("Measuring each holding", done, len(priced))
    holdings_out.sort(key=lambda h: -abs(h["value_base"]))

    # --- the whole book -----------------------------------------------------------------
    step("Comparing with the benchmarks")
    by_market: dict[str, float] = {}
    for h in holdings_out:
        by_market[h["exposure"]] = by_market.get(h["exposure"], 0.0) + h["value_base"]
    long_value = sum(v for v in by_market.values() if v > 0)
    blend = [{"market": m, "label": MARKET_LABELS[m], "benchmark": MARKET_BENCHMARK[m],
              "weight": round(v / long_value * 100, 1)}
             for m, v in sorted(by_market.items(), key=lambda kv: -kv[1]) if v > 0 and long_value
             and MARKET_BENCHMARK[m] in bench_base]
    blended = None
    if blend:
        total_weight = sum(b["weight"] for b in blend)
        mixed = sum(bench_base[b["benchmark"]].pct_change().fillna(0) * (b["weight"] / total_weight) for b in blend)
        blended = (1 + mixed).cumprod() * 100

    portfolio_returns = invested_series.pct_change().dropna()
    windows = []
    for key, offset in WINDOWS.items():
        windows.append({
            "key": key, "portfolio": _round(_dated_return(invested_series, offset, today)),
            "blended": _round(_dated_return(blended, offset, today)) if blended is not None else None,
            "benchmarks": {sym: _round(_dated_return(series, offset, today))
                           for sym, series in bench_base.items()},
        })

    year = portfolio_returns.iloc[-annual:]
    # Beta, correlation, tracking error and capture against a blend of markets in
    # several time zones are weekly figures, for the same reason as the correlations.
    week = _weekly(_aligned_frame(values).sum(axis=1)).pct_change().dropna().iloc[-52:]
    reference = None
    if blend:
        aligned = _aligned_frame({b["benchmark"]: bench_base[b["benchmark"]] for b in blend}).pct_change().fillna(0)
        mix = sum(aligned[b["benchmark"]] * (b["weight"] / sum(x["weight"] for x in blend)) for b in blend)
        reference = _weekly((1 + mix).cumprod()).pct_change().dropna().iloc[-52:]
    spy = _weekly(bench_base["SPY"]).pct_change().dropna().iloc[-52:] if "SPY" in bench_base else None
    vol = float(year.std() * math.sqrt(annual) * 100) if len(year) > 20 else None
    ret_1y = _dated_return(invested_series, WINDOWS["1Y"], today)
    risk: dict[str, Any] = {"volatility": _round(vol, 1), "drawdown": _round(_drawdown(invested_series.iloc[-annual:]), 1),
                            "return_1y": _round(ret_1y), "annualisation": annual}
    if reference is not None:
        beta, correlation = _beta(week, reference, MIN_OVERLAP_WEEKS)
        joined = pd.concat([week, reference], axis=1, join="inner").dropna()
        daily_bench = blended.pct_change().dropna().iloc[-annual:]
        bench_vol = float(daily_bench.std() * math.sqrt(annual) * 100) if len(daily_bench) > 20 else None
        tracking = float((joined.iloc[:, 0] - joined.iloc[:, 1]).std() * math.sqrt(52) * 100) if len(joined) > 20 else None
        bench_1y = _dated_return(blended, WINDOWS["1Y"], today)
        excess = (ret_1y - bench_1y) if ret_1y is not None and bench_1y is not None else None
        down = joined[joined.iloc[:, 1] < 0]
        up = joined[joined.iloc[:, 1] > 0]
        risk |= {
            "beta": _round(beta), "correlation": _round(correlation), "benchmark_volatility": _round(bench_vol, 1),
            "benchmark_drawdown": _round(_drawdown(blended.iloc[-annual:]), 1), "benchmark_return_1y": _round(bench_1y),
            "tracking_error": _round(tracking, 1), "excess_1y": _round(excess),
            "information_ratio": _round(excess / tracking) if excess is not None and tracking else None,
            "down_capture": _round(down.iloc[:, 0].mean() / down.iloc[:, 1].mean() * 100, 0) if len(down) > 6 else None,
            "up_capture": _round(up.iloc[:, 0].mean() / up.iloc[:, 1].mean() * 100, 0) if len(up) > 6 else None,
        }
    if spy is not None:
        risk["beta_spy"] = _round(_beta(week, spy, MIN_OVERLAP_WEEKS)[0])
    if vol:
        risk["return_per_risk"] = _round(ret_1y / vol, 2) if ret_1y is not None else None
        var = -float(np.percentile(year, 5)) if len(year) > 50 else None
        risk["var_95_day"] = _round(var * invested, 0) if var is not None else None
        risk["var_95_day_pct"] = _round(var * 100, 2) if var is not None else None
    if port_var > 0:
        # Each holding's own volatility, weighted, against the book's: 1.0 means no diversification.
        weighted_vol = sum(abs(weights_inv[s]) * math.sqrt(cov.loc[s, s]) for s in weekly.columns if cov.loc[s, s] == cov.loc[s, s])
        risk["diversification_ratio"] = _round(weighted_vol / math.sqrt(port_var), 2)
    day_change = float(invested_series.iloc[-1] - invested_series.iloc[-2]) if len(invested_series) > 1 else None

    chart_from = max(0, len(invested_series) - annual - 1)
    chart_index = invested_series.index[chart_from:]

    def rebased(series: pd.Series | None) -> list[float | None] | None:
        if series is None:
            return None
        part = series.reindex(chart_index).ffill()
        start = part.iloc[0]
        return [None if pd.isna(v) or not start else round(float(v / start * 100), 2) for v in part]

    chart = {"dates": [d.date().isoformat() for d in chart_index], "series": {"portfolio": rebased(invested_series)}}
    if blended is not None:
        chart["series"]["blended"] = rebased(blended)
    for sym, series in bench_base.items():
        if sym != "BTC-USD" or "crypto" in by_market:
            chart["series"][sym] = rebased(series)

    # --- allocation and concentration -----------------------------------------------------
    kind_values: dict[str, float] = {}
    sector_values: dict[str, float] = {}
    currency_values: dict[str, float] = dict(cash_by_currency)
    for h in holdings_out:
        kind_values[h["asset_class"]] = kind_values.get(h["asset_class"], 0.0) + h["value_base"]
        sector = ("Crypto" if h["kind"] == "crypto" else f"Fund: {h['sector'] or 'diversified'}"
                  if h["kind"] in ("etf", "fund") else h["sector"] or "Unclassified")
        sector_values[sector] = sector_values.get(sector, 0.0) + h["value_base"]
        major = _MINOR_UNITS.get(h["currency"], (h["currency"], 1.0))[0]
        currency_values[major] = currency_values.get(major, 0.0) + h["value_base"]
    if cash_base:
        kind_values["cash"] = cash_base
    market_values = dict(by_market) | ({"cash": cash_base} if cash_base else {})
    allocation = {
        "kind": _breakdown(kind_values, KIND_LABELS, total),
        "market": _breakdown(market_values, MARKET_LABELS, total),
        "currency": _breakdown(currency_values, {}, total),
        "sector": _breakdown(sector_values, {}, total),
    }
    inv_weights = sorted((abs(weights_inv[s]) for s in weights_inv), reverse=True)
    hhi = sum(x * x for x in inv_weights)
    single = [h for h in holdings_out if h["kind"] in ("stock", "crypto")]
    concentration = {
        "top_holding": holdings_out[0]["ticker"], "top_weight": holdings_out[0]["weight"],
        "top5_weight": round(sum(h["weight"] for h in holdings_out[:5]), 2),
        "largest_single_name": single[0]["ticker"] if single else None,
        "largest_single_weight": single[0]["weight"] if single else None,
        "hhi": _round(hhi, 4), "effective_positions": _round(1 / hhi, 1) if hhi else None,
        "largest_cluster_weight": clusters[0]["weight"] if clusters else 0.0,
    }
    pairs = []
    if not corr.empty:
        columns = list(corr.columns)
        for i, a in enumerate(columns):
            for b in columns[i + 1:]:
                if pd.notna(corr.loc[a, b]):
                    pairs.append((a, b, float(corr.loc[a, b])))
    weighted_pairs = [(book_weights[a] * book_weights[b], c) for a, b, c in pairs]
    average_corr = (sum(wt * c for wt, c in weighted_pairs) / sum(wt for wt, _ in weighted_pairs)
                    if weighted_pairs and sum(wt for wt, _ in weighted_pairs) else None)
    correlation = {"average": _round(average_corr), "pairs": [
        {"a": a, "b": b, "correlation": round(c, 2)} for a, b, c in sorted(pairs, key=lambda p: -p[2])[:8]]}

    # --- regime -------------------------------------------------------------------------
    regime = []
    for market in ("us", "au", "crypto"):
        if market in by_market:
            read = _regime(MARKET_BENCHMARK[market], frames.get(MARKET_BENCHMARK[market]))
            if read:
                regime.append(read | {"market": market})
    vix = _closes(frames.get(VIX))
    volatility_index = None
    if vix is not None and len(vix) > 200:
        last_year = vix.iloc[-252:]
        volatility_index = {"level": _round(float(vix.iloc[-1]), 1),
                            "percentile": _round(float((last_year < vix.iloc[-1]).mean() * 100), 0)}

    totals = {
        "value": round(total, 2), "invested": round(invested, 2), "gross": round(gross, 2), "cash": round(cash_base, 2),
        "cash_pct": round(cash_base / total * 100, 2), "day_change": _round(day_change),
        "day_change_pct": _round(day_change / (invested - day_change) * 100) if day_change and invested - day_change else None,
        "positions": len(rows), "priced": len(priced),
        "cost": _round(sum(h["cost_base"] for h in holdings_out if h["cost_base"] is not None)),
        "pnl": _round(sum(h["pnl_base"] for h in holdings_out if h["pnl_base"] is not None)),
    }
    if totals["cost"]:
        totals["pnl_pct"] = _round(totals["pnl"] / abs(totals["cost"]) * 100)
    if unpriced:
        notes.insert(0, f"Left out, without prices or a rate: {', '.join(unpriced)}.")
    if any(h["quantity"] < 0 for h in holdings_out):
        notes.append("Short positions count with a negative weight; gross exposure is shown beside the net.")
    notes.extend(fx.notes)
    notes.append(f"Every amount and return is in {base}: each price at the exchange rate of its own day (the "
                 "median of the direct, inverse and US-dollar cross rates), so currency moves are included. "
                 "Cost-basis P/L converts the price paid at today's rate: it is the price's gain, not the "
                 "currency's move since you bought.")
    notes.append("Trailing returns are today's holdings carried back over each window, not your own record: "
                 "trades inside a window are not seen.")

    result = {
        "as_of": max(h["price_date"] for h in holdings_out), "generated": today.isoformat(), "currency": base,
        "strategy": strategy, "risk_profile": risk_profile if risk_profile in RISK_PROFILES else "balanced",
        "limits": {k: v for k, v in limits.items() if k != "description"} | {
            "fund_multiple": FUND_LIMIT_MULTIPLE, "cash_band": CASH_BANDS.get(strategy or "", (3.0, 25.0))},
        "totals": totals, "holdings": holdings_out,
        "unpriced": [{"ticker": r["ticker"], "error": r["error"]} for r in rows if r.get("error")],
        "allocation": allocation, "concentration": concentration, "clusters": clusters, "correlation": correlation,
        "risk": risk, "regime": regime, "volatility_index": volatility_index,
        "performance": {"windows": windows, "blend": blend, "chart": chart,
                        "benchmarks": [{"symbol": s, **BENCHMARKS[s]} for s in bench_base]},
        "notes": notes,
    }
    result["health"] = health(result)
    return result


def health(result: dict[str, Any]) -> dict[str, Any]:
    """A 0-100 score from six checks a portfolio manager makes, and the flags that cost it points."""
    holdings, totals, risk, limits = result["holdings"], result["totals"], result["risk"], result["limits"]
    concentration, clusters = result["concentration"], result["clusters"]
    flags: list[dict[str, Any]] = []
    scores: dict[str, tuple[float, str]] = {}

    over = [h for h in holdings if h["over_limit"]]
    worst = max((h["weight"] / h["limit"] for h in holdings if h["limit"]), default=0.0)
    scores["concentration"] = (_linear(worst, 1.0, 2.5),
                               f"Largest position against its limit: {worst:.1f}× ({limits['max_position']:.0f}% a name, "
                               f"{limits['max_position'] * limits['fund_multiple']:.0f}% a fund)")
    for h in over:
        flags.append({"severity": "high" if h["weight"] > h["limit"] * 1.5 else "medium", "tickers": [h["ticker"]],
                      "text": f"{h['ticker']} is {h['weight']:.1f}% of the book, above the {h['limit']:.0f}% limit "
                              f"for a {'fund' if h['kind'] in ('etf', 'fund') else 'single position'}."})

    ratio = risk.get("diversification_ratio")
    cluster_weight = clusters[0]["weight"] if clusters else 0.0
    div = _linear(ratio, 1.5, 1.0) if ratio else 50.0
    cluster_score = _linear(cluster_weight, limits["max_cluster"], limits["max_cluster"] * 1.6)
    scores["diversification"] = ((div + cluster_score) / 2,
                                 f"Diversification ratio {ratio if ratio else 'n/a'}; most correlated group "
                                 f"{cluster_weight:.0f}% of the book")
    if clusters and cluster_weight > limits["max_cluster"]:
        group = clusters[0]
        flags.append({"severity": "high", "tickers": group["members"],
                      "text": f"{', '.join(group['members'])} move together (average correlation "
                              f"{group['correlation']}) and are {group['weight']:.1f}% of the book: one bet, "
                              f"above the {limits['max_cluster']:.0f}% you allow for one."})

    vol, bench_vol = risk.get("volatility"), risk.get("benchmark_volatility")
    if vol and bench_vol:
        vol_ratio = vol / bench_vol
        scores["risk"] = ((_linear(vol_ratio, limits["max_vol_ratio"], limits["max_vol_ratio"] * 1.8)
                           + _linear(-(risk.get("drawdown") or 0), -(risk.get("benchmark_drawdown") or -15) * 1.0,
                                     -(risk.get("benchmark_drawdown") or -15) * 2.2)) / 2,
                          f"Volatility {vol:.0f}% against {bench_vol:.0f}% for the blended benchmark; worst fall in a "
                          f"year {risk.get('drawdown')}%")
        if vol_ratio > limits["max_vol_ratio"]:
            flags.append({"severity": "medium", "tickers": [],
                          "text": f"The book swings {vol_ratio:.1f}× as much as its benchmark ({vol:.0f}% a year against "
                                  f"{bench_vol:.0f}%), more than a {limits['label'].lower()} profile allows."})
    else:
        scores["risk"] = (50.0, "Not enough shared history to compare with the benchmark")

    long_value = sum(h["value_base"] for h in holdings if h["value_base"] > 0) or 1.0
    up = sum(h["value_base"] for h in holdings if h["value_base"] > 0 and h["above_200"])
    measured = sum(h["value_base"] for h in holdings if h["value_base"] > 0 and h["above_200"] is not None) or long_value
    trend_share = up / measured * 100
    scores["trend"] = (_linear(trend_share, 80, 30), f"{trend_share:.0f}% of the invested money is above its 200-day average")
    below = [h for h in holdings if h["above_200"] is False and h["value_base"] > 0]
    if below:
        weight = sum(h["weight"] for h in below)
        flags.append({"severity": "medium" if weight > 20 else "info", "tickers": [h["ticker"] for h in below],
                      "text": f"{len(below)} holding{'s' if len(below) != 1 else ''} below the 200-day average "
                              f"({', '.join(h['ticker'] for h in below)}; {weight:.0f}% of the book)."})

    broken = [h for h in holdings if h["below_invalidation"] or (h["structure"] or {}).get("stance") == "avoid"]
    broken_weight = sum(h["weight"] for h in broken)
    scores["stops"] = (_linear(broken_weight, 0, 25),
                       f"{broken_weight:.0f}% of the book sits below its weekly invalidation or in an avoid setup")
    for h in broken:
        level = (h["structure"] or {}).get("invalidation")
        if h["below_invalidation"]:
            text = (f"{h['ticker']} closed below its weekly invalidation of {level:,.2f} {h['currency']}: "
                    "the weekly setup has failed.")
        else:
            text = (f"{h['ticker']}'s weekly setup says {str((h['structure'] or {}).get('label')).lower()}: "
                    "no reason on the chart to hold or add.")
        flags.append({"severity": "high" if h["weight"] > 5 else "medium", "tickers": [h["ticker"]], "text": text})

    low, high = limits["cash_band"]
    cash = totals["cash_pct"]
    scores["cash"] = (100.0 if low <= cash <= high else _linear(cash, low, 0) if cash < low else _linear(cash, high, high * 2.2),
                      f"Cash {cash:.1f}% of the book; {low:.0f}–{high:.0f}% suits the horizon")
    if cash < low:
        flags.append({"severity": "medium" if cash < low / 2 else "info", "tickers": [],
                      "text": f"Cash is {cash:.1f}% of the book: little room to buy a dip or meet a call on money "
                              f"({low:.0f}–{high:.0f}% suits the horizon)."})
    elif cash > high:
        flags.append({"severity": "info", "tickers": [],
                      "text": f"Cash is {cash:.1f}% of the book, above the {high:.0f}% that suits the horizon: "
                              "it is not working."})

    soon = [h for h in holdings if h["next_earnings"] and 0 <= (date.fromisoformat(h["next_earnings"]) - date.today()).days <= 14]
    for h in soon:
        flags.append({"severity": "medium" if h["weight"] > 8 else "info", "tickers": [h["ticker"]],
                      "text": f"{h['ticker']} reports on {h['next_earnings']} ({h['weight']:.1f}% of the book): decide "
                              "before the report whether to hold through it."})
    base_share = next((row["pct"] for row in result["allocation"]["currency"] if row["key"] == result["currency"]), 0.0)
    if base_share is not None and base_share < 35:
        flags.append({"severity": "info", "tickers": [],
                      "text": f"Only {base_share:.0f}% of the book is in {result['currency']}: currency moves are a "
                              "large part of its return, both ways."})
    if concentration.get("effective_positions") and concentration["effective_positions"] < 5 and len(holdings) >= 5:
        flags.append({"severity": "info", "tickers": [],
                      "text": f"{len(holdings)} holdings behave like {concentration['effective_positions']:.0f} equal "
                              "ones: a few positions carry the book."})

    total = sum(HEALTH_WEIGHTS[key] * scores[key][0] for key in HEALTH_WEIGHTS)
    order = {"high": 0, "medium": 1, "info": 2}
    return {
        "score": round(total), "grade": _grade(total),
        "components": [{"key": key, "label": HEALTH_LABELS[key], "weight": HEALTH_WEIGHTS[key],
                        "score": round(scores[key][0]), "detail": scores[key][1]} for key in HEALTH_WEIGHTS],
        "flags": sorted(flags, key=lambda f: order[f["severity"]]),
    }


# --- the Holdings page's overview ------------------------------------------------------------

OVERVIEW_WINDOWS: dict[str, pd.DateOffset | None] = {
    "1W": pd.DateOffset(weeks=1), "1M": pd.DateOffset(months=1), "3M": pd.DateOffset(months=3), "YTD": None,
    "1Y": pd.DateOffset(years=1)}
UNASSIGNED = "Unassigned"
_FUND_GROUP = {"us": "US shares", "au": "Australian shares", "other": "International shares", "crypto": "Crypto"}


def sector_of(kind: str, profile: dict[str, Any], where: str, asset: str) -> str:
    """A label to group holdings by: a company's sector, what a fund holds, or crypto."""
    if kind == "crypto":
        return "Crypto"
    if kind in ("etf", "fund"):
        if asset == "bonds":
            return "Funds · Bonds and cash"
        if asset == "commodities":
            return "Funds · Gold and commodities"
        return f"Funds · {_FUND_GROUP.get(where, 'Shares')}"
    return profile.get("sector") or "Unclassified"


def _summary(rows: list[dict[str, Any]], cash: float, total: float) -> dict[str, Any]:
    """Value, P/L, today's move and trailing returns, in the overview's currency, for some rows plus cash.

    Each period compares like with like: the holdings that had a price at the period's start, worth
    then (that day's price at that day's rate) against worth now (today's price at today's rate). A
    holding listed since is left out of that period rather than held at its first price.
    """
    priced = [r for r in rows if r.get("value_base") is not None]
    invested = sum(r["value_base"] for r in priced)
    costed = [r for r in priced if r.get("cost_base") is not None]
    cost = sum(r["cost_base"] for r in costed)
    pnl = sum(r["pnl_base"] for r in costed)
    day = sum(r["day_change_base"] or 0.0 for r in priced)
    before = sum(r["_previous_base"] for r in priced if r.get("_previous_base") is not None)
    returns: dict[str, float | None] = {}
    for key in OVERVIEW_WINDOWS:
        held = [r for r in priced if r["_start_base"].get(key)]
        start_value = sum(r["_start_base"][key] for r in held)
        returns[key] = _round((sum(r["value_base"] for r in held) / start_value - 1) * 100) if start_value else None
    return {
        "value": round(invested + cash, 2), "invested": round(invested, 2), "cash": round(cash, 2),
        "weight": round((invested + cash) / total * 100, 2) if total else None,
        "positions": len(rows), "priced": len(priced),
        "cost": round(cost, 2) if costed else None, "pnl": round(pnl, 2) if costed else None,
        "pnl_pct": _round(pnl / abs(cost) * 100) if costed and cost else None,
        "day_change": round(day, 2), "day_change_pct": _round(day / before * 100) if before else None,
        "returns": returns if priced else {},
    }


def book_overview(book: dict[str, Any], *, currency: str | None = None, fresh: bool = False) -> dict[str, Any]:
    """Every position (one row per account) priced in one currency, with its sector, today's move and
    trailing returns, and the same figures summed per account and for the whole book.

    Lighter than ``review_book``: no correlations, health or advice, for the Holdings page's tiles
    and sorting. ``fresh`` asks Yahoo again instead of reusing prices read in the last minutes.

    Every amount in the overview's currency is a price times the exchange rate of the same day:
    worth now is the latest price at the latest rate, worth at a period's start is that day's close
    at that day's rate, so a currency move counts in "today" and in every return. The price paid
    has no date, so the cost converts at today's rate: unrealised P/L is the price's gain, and the
    currency's move since the purchase is not in it.
    """
    base = (currency or book.get("currency") or "USD").strip().upper()
    today = date.today()
    positions = [p for p in book.get("positions") or [] if _num(p.get("quantity"))]
    cash_rows = _cash_rows(book)
    symbols = sorted({normalize_symbol(str(p["ticker"])) for p in positions})
    profiles = yahoo_screen.profiles(symbols) if symbols else {}
    kinds: dict[str, str] = {}
    currencies: dict[str, str | None] = {}
    for symbol in symbols:
        profile = profiles.get(symbol, {})
        kind = _KINDS.get(str(profile.get("quoteType") or "").upper())
        kinds[symbol] = kind or ("crypto" if crypto_base(symbol) or _PAIR.match(symbol) else "stock")
        currencies[symbol] = profile.get("currency") or suffix_currency(symbol)
    wanted = {c for c in currencies.values() if c} | {c for _, c, _ in cash_rows if c} | {
        p.get("currency") for p in positions if p.get("currency")}
    frames: dict[str, pd.DataFrame] = {}
    fx_symbols = _Fx.symbols(wanted, base)
    if symbols or fx_symbols:
        try:
            frames = yahoo_screen.daily_bars(symbols + fx_symbols, years=2, fresh=fresh)
        except VendorError as exc:
            raise ValueError(f"Prices could not be read: {exc}") from exc
    fx = _Fx(frames, base)
    closes = {s: c for s in symbols if (c := _closes(frames.get(s))) is not None}

    rows: list[dict[str, Any]] = []
    for position in positions:
        ticker = str(position["ticker"]).strip().upper()
        symbol = normalize_symbol(ticker)
        quantity = float(position["quantity"])
        profile = profiles.get(symbol, {})
        kind = kinds[symbol]
        where, _benchmark, asset = exposure(symbol, kind, profile)
        ccy = currencies[symbol] or position.get("currency")
        row: dict[str, Any] = {
            "ticker": ticker, "symbol": symbol, "account": position.get("account") or UNASSIGNED,
            "quantity": quantity, "name": profile.get("longName") or profile.get("shortName") or ticker,
            "kind": kind, "sector": sector_of(kind, profile, where, asset), "industry": profile.get("industry"),
            "exposure": where, "currency": ccy, "average_price": _num(position.get("average_price")),
            "price": None, "value_base": None, "cost_base": None, "pnl_base": None, "pnl_pct": None,
            "day_change_pct": None, "day_change_pct_base": None, "day_change_base": None,
            "returns": {}, "returns_base": {}, "error": None, "_start_base": {}, "_previous_base": None,
        }
        series = closes.get(symbol)
        rate = fx.now(ccy) if ccy else None
        if series is None or rate is None:
            row["error"] = (f"No prices for {symbol} on Yahoo Finance." if series is None
                            else f"No {ccy}→{base} exchange rate.")
            rows.append(row)
            continue
        price = float(series.iloc[-1])
        value = quantity * price * rate
        row |= {"price": price, "price_date": series.index[-1].date().isoformat(), "rate": _round(rate, 6),
                "value_base": round(value, 2),
                "returns": {key: _round(_dated_return(series, offset, today)) for key, offset in OVERVIEW_WINDOWS.items()}}
        if len(series) > 1:
            previous, when = float(series.iloc[-2]), series.index[-2]
            worth_before = quantity * previous * fx.on(ccy, when)
            row |= {"day_change_pct": _round((price / previous - 1) * 100),
                    "day_change_base": round(value - worth_before, 2), "_previous_base": worth_before,
                    "day_change_pct_base": _round((value / worth_before - 1) * 100) if worth_before else None}
        for key, offset in OVERVIEW_WINDOWS.items():
            start = _start(series, offset, today)
            if start is not None:
                # The book as it stood that day: each holding's last close at that day's rate.
                worth_then = quantity * start[1] * fx.on(ccy, _cut(offset, today))
                row["_start_base"][key] = worth_then
                row["returns_base"][key] = _round((value / worth_then - 1) * 100) if worth_then else None
        average = row["average_price"]
        if average and average > 0:
            cost_ccy = position.get("currency") or ccy
            cost_rate = fx.now(cost_ccy)
            if cost_rate is not None:
                row["cost_base"] = round(quantity * average * cost_rate, 2)
                row["pnl_base"] = round(value - row["cost_base"], 2)
                same = _MINOR_UNITS.get(cost_ccy, (cost_ccy, 1.0)) == _MINOR_UNITS.get(ccy, (ccy, 1.0))
                row["pnl_pct"] = _round(((price / average - 1) * 100 * (1 if quantity > 0 else -1)) if same
                                        else row["pnl_base"] / abs(row["cost_base"]) * 100)
        rows.append(row)

    cash_by_account: dict[str, float] = {}
    for amount, ccy, account in cash_rows:
        rate = fx.now(ccy or base)
        if rate is not None:
            key = account or UNASSIGNED
            cash_by_account[key] = cash_by_account.get(key, 0.0) + amount * rate
    total_cash = sum(cash_by_account.values())
    invested = sum(r["value_base"] for r in rows if r["value_base"] is not None)
    total = invested + total_cash
    for row in rows:
        row["weight"] = _round(row["value_base"] / total * 100) if row["value_base"] is not None and total else None

    accounts = []
    for name in {r["account"] for r in rows} | set(cash_by_account):
        subset = [r for r in rows if r["account"] == name]
        accounts.append({"account": name, **_summary(subset, cash_by_account.get(name, 0.0), total)})
    accounts.sort(key=lambda a: -a["value"])
    consolidated = _summary(rows, total_cash, total)
    rates = {c: _round(fx.now(c), 6) for c in sorted(wanted) if c and _MINOR_UNITS.get(c, (c, 1))[0] != base}
    for row in rows:
        row.pop("_start_base"), row.pop("_previous_base")
    return _jsonable({
        "currency": base, "as_of": max((r["price_date"] for r in rows if r.get("price_date")), default=None),
        "priced_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"), "rates": rates, "notes": fx.notes,
        "consolidated": consolidated, "accounts": accounts, "positions": rows,
    })


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value
