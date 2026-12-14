"""Rank a universe for a time horizon, from prices and fundamentals alone (fork-owned).

The screen is the cheap first pass that decides where the expensive research
goes: a full multi-agent analysis costs minutes and a few hundred thousand
tokens per ticker, so it should be spent on the handful of names whose numbers
already line up. Nothing here calls a model, so a screen is repeatable.

Each horizon scores what has been shown to matter over that holding period:

- ``swing`` (weeks to months): relative strength (the 3/6/9/12-month returns,
  recent quarter double-weighted), trend quality (price above rising 50/150/200
  day averages, near the 52-week high: the trend template), the weekly setup
  (where the price sits against its swing zones, the reward against the risk,
  volatility contracting) and accumulation (volume on up days against down days).
- ``invest`` (a year or more): quality (returns on equity and assets, margins,
  low debt), growth (revenue, earnings, forward against trailing EPS), value
  (earnings, cash-flow and EBITDA yields), 12-1 month momentum with the
  200-day trend filter, and stability (volatility, drawdown).

Scores are percentile ranks inside the universe screened, so 80 means "better
than 80% of this universe on this factor", not an absolute grade. A factor a
company does not report is left out of its average rather than counted as zero.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import pandas as pd

from tradingagents.dataflows import price_structure
from tradingagents.dataflows.vendors.yahoo import screen as yahoo_screen
from tradingagents.screener import universe as universes

logger = logging.getLogger(__name__)

# The swing weights were checked walk-forward (35 half-monthly screens, Jun 2025 to Oct 2026,
# US large, US mid and ASX 200): the weekly setup ranked slightly against what followed
# (names extended above the buy zone kept going more often than names in it), so it is a
# tie-breaker on entry quality rather than a quarter of the score. Cutting it from 0.25 to 0.10
# lifted the top ten's excess return over 21 and 42 sessions in both halves of that sample.
HORIZONS = {
    "swing": {"label": "Swing trade", "holding": "weeks to a few months",
              "weights": {"strength": 0.45, "trend": 0.30, "setup": 0.10, "accumulation": 0.15}},
    "invest": {"label": "Long-term investment", "holding": "a year or more",
               "weights": {"quality": 0.30, "growth": 0.20, "value": 0.20, "momentum": 0.20, "stability": 0.10}},
}
# A fund or a coin reports no margins or earnings: its long-horizon score is what prices can say.
_PRICE_ONLY_INVEST = {"momentum": 0.45, "trend": 0.25, "stability": 0.30}
COMPONENT_LABELS = {
    "strength": "Relative strength", "trend": "Trend quality", "setup": "Weekly setup",
    "accumulation": "Accumulation", "quality": "Quality", "growth": "Growth", "value": "Value",
    "momentum": "Momentum", "stability": "Stability",
}
MIN_BARS = 130
FULL_BARS = 200
# Average daily value traded below which a position cannot be entered or left cleanly.
MIN_DOLLAR_VOLUME = {"us": 10e6, "au": 1e6, "crypto": 5e6}
MIN_PRICE = {"us": 1.0, "au": 0.20, "crypto": 0.0}
# A daily range under this share of the price is a price held in place: a stock
# under a cash takeover offer, or a cash-like fund. It has no swing to trade, and
# its flat line would otherwise score as the tightest setup in the universe.
PINNED_ATR_PCT = 0.6
STANCE_SCORE = {"buy_zone": 100, "wait_breakout": 75, "wait_pullback": 50, "hold": 40, "take_profit": 20, "avoid": 0}
FORWARD_SESSIONS = (21, 63)
Progress = Callable[[str, int, int], None]


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def price_factors(frame: pd.DataFrame) -> dict[str, Any] | None:
    """What the daily bars say about one instrument, or None with too few of them."""
    count = len(frame)
    if count < MIN_BARS:
        return None
    close, high, low, volume = (frame[c].astype(float) for c in ("Close", "High", "Low", "Volume"))
    last = float(close.iloc[-1])
    if not last > 0:
        return None

    def back(days: int) -> float | None:
        return last / float(close.iloc[-1 - days]) - 1 if count > days and close.iloc[-1 - days] > 0 else None

    def average(days: int, offset: int = 0) -> float | None:
        if count < days + offset:
            return None
        window = close.iloc[-days - offset: count - offset]
        return float(window.mean())

    year = frame.iloc[-252:]
    high_52w, low_52w = float(year["High"].max()), float(year["Low"].min())
    previous = close.shift(1)
    true_range = pd.concat([high - low, (high - previous).abs(), (low - previous).abs()], axis=1).max(axis=1)
    atr = true_range.rolling(14).mean()
    atr_pct = _num(atr.iloc[-1] / last * 100)
    atr_pct_before = _num(atr.iloc[-64] / close.iloc[-64] * 100) if count > 80 else None
    daily = close.pct_change()
    recent = frame.iloc[-50:]
    change = recent["Close"].astype(float).diff()
    up = float(recent["Volume"][change > 0].sum())
    down = float(recent["Volume"][change < 0].sum())
    returns = {"m1": back(21), "m3": back(63), "m6": back(126), "m9": back(189), "m12": back(252)}
    # The recent quarter counts double: a leader shows in the last three months first.
    weights = {"m3": 0.4, "m6": 0.2, "m9": 0.2, "m12": 0.2}
    have = {key: weight for key, weight in weights.items() if returns[key] is not None}
    strength = sum(returns[key] * weight for key, weight in have.items()) / sum(have.values()) if have else None
    sma50, sma150, sma200 = average(50), average(150), average(200)
    sma200_before = average(200, 21)
    checks: list[tuple[str, bool]] = []
    if sma50 and sma150 and sma200:
        checks = [
            ("above the 150- and 200-day averages", last > sma150 and last > sma200),
            ("150-day above the 200-day", sma150 > sma200),
            ("200-day average rising", bool(sma200_before and sma200 > sma200_before)),
            ("50-day above the 150- and 200-day", sma50 > sma150 and sma50 > sma200),
            ("above the 50-day average", last > sma50),
            ("25% or more above the 52-week low", last >= low_52w * 1.25),
            ("within 25% of the 52-week high", last >= high_52w * 0.75),
        ]
    return {
        "bars": count, "last": last, "last_date": pd.Timestamp(frame["Date"].iloc[-1]).strftime("%Y-%m-%d"),
        "ret_1m": returns["m1"], "ret_3m": returns["m3"], "ret_6m": returns["m6"], "ret_12m": returns["m12"],
        "momentum_12_1": (float(close.iloc[-22]) / float(close.iloc[-253]) - 1) if count > 253 else None,
        "strength": strength, "sma50": sma50, "sma150": sma150, "sma200": sma200,
        "above_200": None if sma200 is None else last > sma200,
        "pct_vs_50": None if sma50 is None else (last / sma50 - 1) * 100,
        "pct_from_high": (last / high_52w - 1) * 100, "pct_above_low": (last / low_52w - 1) * 100,
        "atr_pct": atr_pct,
        "contraction": None if not atr_pct or not atr_pct_before else atr_pct / atr_pct_before,
        "volatility": _num(daily.iloc[-252:].std() * math.sqrt(252) * 100),
        "drawdown": _num((year["Close"].astype(float) / year["Close"].astype(float).cummax() - 1).min() * 100),
        "up_down_volume": up / down if down > 0 else None,
        "dollar_volume": _num((recent["Close"].astype(float) * recent["Volume"].astype(float)).mean()),
        "checks": checks, "checks_passed": sum(1 for _, ok in checks if ok), "checks_total": len(checks),
    }


def percentile_ranks(values: dict[str, float | None], higher_is_better: bool = True) -> dict[str, float | None]:
    """Each symbol's rank among those with a value, 0 (worst) to 100 (best); None stays None."""
    present = sorted((value, symbol) for symbol, value in values.items() if value is not None)
    ranks: dict[str, float | None] = dict.fromkeys(values)
    if len(present) == 1:
        ranks[present[0][1]] = 50.0
        return ranks
    index = 0
    while index < len(present):
        tie = index
        while tie + 1 < len(present) and present[tie + 1][0] == present[index][0]:
            tie += 1
        rank = (index + tie) / 2 / (len(present) - 1) * 100
        for position in range(index, tie + 1):
            ranks[present[position][1]] = rank if higher_is_better else 100 - rank
        index = tie + 1
    return ranks


def _mean(parts: list[float | None]) -> float | None:
    have = [part for part in parts if part is not None]
    return sum(have) / len(have) if have else None


def _weighted(parts: dict[str, float | None], weights: dict[str, float]) -> float | None:
    """The weighted average of the parts present, the weights of the missing ones shared out."""
    have = {key: value for key, value in parts.items() if value is not None and key in weights}
    total = sum(weights[key] for key in have)
    return sum(have[key] * weights[key] for key in have) / total if total else None


def _structure(frame: pd.DataFrame) -> dict[str, Any] | None:
    """The weekly plan the console's chart draws: stance, buy zone, target, invalidation."""
    try:
        read = price_structure.read_structure(frame)
    except Exception as exc:  # noqa: BLE001 - one odd series must not end the screen
        logger.debug("No weekly structure: %s", exc)
        return None
    if not read:
        return None
    weekly = read["timeframes"]["weekly"]
    plan, close = weekly["plan"], read["close"]
    target = plan["targets"][0] if plan["targets"] else None
    stop = (plan.get("invalidation") or {}).get("price")
    # The trade is taken at the top of the buy zone when the price is above it.
    entry = min(close, plan["buy_zone"]["high"]) if plan.get("buy_zone") else close
    reward_risk = None
    if target and stop and entry > stop:
        reward = (target["low"] + target["high"]) / 2 - entry
        reward_risk = reward / (entry - stop) if reward > 0 else 0.0
    return {
        "stance": plan["stance"], "label": plan["label"], "new_money": plan["new_money"],
        "trend": weekly["trend"], "rsi": weekly.get("rsi14"),
        "monthly_trend": read["timeframes"]["monthly"]["trend"],
        "monthly_stance": read["timeframes"]["monthly"]["plan"]["stance"],
        "buy_zone": plan.get("buy_zone") and [plan["buy_zone"]["low"], plan["buy_zone"]["high"]],
        "target": target and [target["low"], target["high"]],
        "invalidation": stop, "trigger": (plan.get("trigger") or {}).get("price"), "reward_risk": reward_risk,
    }


def _setup_score(structure: dict[str, Any] | None, contraction: float | None) -> float | None:
    if structure is None:
        return None
    reward_risk = structure.get("reward_risk")
    tight = None if contraction is None else max(0.0, min(100.0, (1.3 - contraction) / 0.6 * 100))
    return _weighted(
        {"stance": float(STANCE_SCORE.get(structure["stance"], 40)),
         "reward": None if reward_risk is None else min(reward_risk / 3, 1.0) * 100, "tight": tight},
        {"stance": 0.6, "reward": 0.25, "tight": 0.15})


def _same_currency(profile: dict) -> bool:
    """Whether the company reports in the currency it is quoted in.

    BHP.AX is quoted in AUD and reports in USD: cash flow over market cap would
    mix the two, so such a yield is left out rather than computed wrong.
    """
    quoted, reported = profile.get("currency"), profile.get("financialCurrency")
    return not quoted or not reported or quoted == reported


def fundamentals(row: dict, profile: dict, price: float) -> dict[str, float | None]:
    """The per-company figures the long-horizon score ranks."""
    cap = _num(profile.get("marketCap") or row.get("market_cap"))
    cash_flow = _num(profile.get("freeCashflow"))
    forward_eps, trailing_eps = _num(profile.get("forwardEps") or row.get("eps_forward")), _num(
        profile.get("trailingEps") or row.get("eps_ttm"))
    forward_pe = _num(profile.get("forwardPE") or row.get("forward_pe"))
    multiple = _num(profile.get("enterpriseToEbitda"))
    target = _num(profile.get("targetMeanPrice"))
    return {
        "roe": _num(profile.get("returnOnEquity")), "roa": _num(profile.get("returnOnAssets")),
        "gross_margin": _num(profile.get("grossMargins")), "operating_margin": _num(profile.get("operatingMargins")),
        "debt_to_equity": _num(profile.get("debtToEquity")),
        "revenue_growth": _num(profile.get("revenueGrowth")), "earnings_growth": _num(profile.get("earningsGrowth")),
        "eps_growth_forward": (forward_eps / trailing_eps - 1) if forward_eps and trailing_eps and trailing_eps > 0 else None,
        "earnings_yield": (1 / forward_pe) if forward_pe and forward_pe > 0 else None,
        "fcf_yield": (cash_flow / cap) if cash_flow is not None and cap and _same_currency(profile) else None,
        "ebitda_yield": (1 / multiple) if multiple and multiple > 0 else None,
        "pe": _num(profile.get("trailingPE") or row.get("pe")), "forward_pe": forward_pe,
        "dividend_yield": _num(profile.get("dividendYield") or row.get("dividend_yield")),
        "analyst_upside": (target / price - 1) * 100 if target and price else None,
        "analyst_rating": _num(profile.get("recommendationMean")),
        "analysts": _num(profile.get("numberOfAnalystOpinions")),
        "short_float": _num(profile.get("shortPercentOfFloat")),
    }


def _earnings_date(profile: dict, row: dict, today: str) -> str | None:
    """The next earnings date, or None when Yahoo has none ahead.

    Yahoo keeps the last report's date in the same field until the next one is
    scheduled (most ASX companies between halves), so a date already past is
    the previous report, not the next.
    """
    for key in ("earningsTimestampStart", "earningsTimestamp"):
        stamp = _num(profile.get(key))
        if not stamp:
            continue
        try:
            day = datetime.fromtimestamp(stamp, tz=UTC).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            continue
        if day >= today:
            return day
    stamp = _num(row.get("earnings_timestamp"))
    if stamp:
        try:
            day = datetime.fromtimestamp(stamp, tz=UTC).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return None
        return day if day >= today else None
    return None


def market_regime(benchmark: str, bench_frame: pd.DataFrame | None, factors: dict[str, dict]) -> dict[str, Any]:
    """Whether the market is helping: the benchmark's trend and how much of the universe is in one."""
    above_200 = [f["above_200"] for f in factors.values() if f.get("above_200") is not None]
    above_50 = [f["pct_vs_50"] > 0 for f in factors.values() if f.get("pct_vs_50") is not None]
    near_high = sum(1 for f in factors.values() if f["pct_from_high"] >= -3)
    near_low = sum(1 for f in factors.values() if f["pct_above_low"] <= 3)
    breadth_200 = sum(above_200) / len(above_200) * 100 if above_200 else None
    breadth_50 = sum(above_50) / len(above_50) * 100 if above_50 else None
    bench = price_factors(bench_frame) if bench_frame is not None else None
    bench_up = bool(bench and bench["above_200"])
    bench_rising = bool(bench and bench["checks"] and dict(bench["checks"]).get("200-day average rising"))
    if bench is None or breadth_200 is None:
        state, text = "unknown", "Not enough data to read the market's trend."
    elif bench_up and breadth_200 >= 55:
        state = "risk_on"
        text = ("The benchmark is above its 200-day average and most of the universe is in an uptrend: "
                "breakouts and pullbacks to support tend to follow through.")
    elif not bench_up and breadth_200 < 45:
        state = "risk_off"
        text = ("The benchmark is below its 200-day average and most of the universe is in a downtrend: "
                "long setups fail more often, so size smaller, demand the best setups, or wait.")
    else:
        state = "mixed"
        text = ("The benchmark and the universe disagree: leadership is narrow. Favour the strongest names "
                "and be quicker to take profits.")
    return {
        "state": state, "text": text, "benchmark": benchmark,
        "benchmark_above_200": bench_up if bench else None, "benchmark_200_rising": bench_rising if bench else None,
        "benchmark_ret_3m": bench and bench["ret_3m"], "benchmark_from_high": bench and bench["pct_from_high"],
        "breadth_above_200": breadth_200, "breadth_above_50": breadth_50,
        "near_highs": near_high, "near_lows": near_low, "measured": len(factors),
    }


def _flags(kind: str, factor: dict, structure: dict | None, fundamental: dict, earnings: str | None,
           as_of: str, live: bool) -> list[str]:
    flags = []
    if earnings and live:
        days = (date.fromisoformat(earnings) - date.fromisoformat(as_of)).days
        if 0 <= days <= 14:
            flags.append(f"Earnings in {days} day{'s' if days != 1 else ''} ({earnings})")
    if factor.get("pct_vs_50") is not None and factor["pct_vs_50"] > 20:
        flags.append(f"Extended: {factor['pct_vs_50']:.0f}% above the 50-day average")
    if factor.get("above_200") is False:
        flags.append("Below the 200-day average")
    if factor["bars"] < FULL_BARS:
        flags.append("Short price history")
    if factor.get("atr_pct") and factor["atr_pct"] > 7:
        flags.append(f"Volatile: daily range {factor['atr_pct']:.1f}%")
    if factor.get("atr_pct") is not None and factor["atr_pct"] < PINNED_ATR_PCT:
        flags.append(f"Barely moves: daily range {factor['atr_pct']:.1f}% (a takeover offer or a cash-like fund?)")
    if kind == "stock":
        if fundamental.get("short_float") and fundamental["short_float"] > 0.15:
            flags.append(f"Heavily shorted: {fundamental['short_float'] * 100:.0f}% of float")
        if fundamental.get("pe") is None and fundamental.get("forward_pe") is None and fundamental:
            flags.append("No earnings: unprofitable or not reported")
    return flags


def _reasons(horizon: str, components: dict[str, float | None], factor: dict, structure: dict | None,
             fundamental: dict) -> list[str]:
    reasons = []
    if horizon == "swing":
        if components.get("strength") is not None:
            reasons.append(f"Relative strength {min(components['strength'], 99):.0f} of 99")
        if factor["checks_total"]:
            reasons.append(f"{factor['checks_passed']} of {factor['checks_total']} trend checks")
        if structure:
            text = structure["label"]
            if structure.get("reward_risk"):
                text += f", reward {structure['reward_risk']:.1f}x the risk"
            reasons.append(text)
        if factor.get("up_down_volume") and factor["up_down_volume"] >= 1.3:
            reasons.append(f"Up-day volume {factor['up_down_volume']:.1f}x down-day volume")
    else:
        if fundamental.get("roe") is not None:
            reasons.append(f"ROE {fundamental['roe'] * 100:.0f}%")
        if fundamental.get("revenue_growth") is not None:
            reasons.append(f"Revenue {fundamental['revenue_growth'] * 100:+.0f}% year on year")
        if fundamental.get("forward_pe"):
            reasons.append(f"Forward P/E {fundamental['forward_pe']:.0f}")
        if factor.get("momentum_12_1") is not None:
            reasons.append(f"12-1 month momentum {factor['momentum_12_1'] * 100:+.0f}%")
        if factor.get("above_200") is not None:
            reasons.append("Above the 200-day average" if factor["above_200"] else "Below the 200-day average")
    return reasons[:4]


def _forward_returns(frame: pd.DataFrame, as_of: str) -> dict[str, float | None]:
    """What the instrument did after ``as_of``, for checking a past screen against the outcome."""
    dates = pd.to_datetime(frame["Date"])
    past = frame[dates <= pd.Timestamp(as_of)]
    if past.empty:
        return {}
    start, base = len(past) - 1, float(past["Close"].iloc[-1])
    out = {}
    for sessions in FORWARD_SESSIONS:
        out[f"d{sessions}"] = (float(frame["Close"].iloc[start + sessions]) / base - 1) * 100 if (
            start + sessions < len(frame)) else None
    return out


def _validation(ranked: list[dict], top: int) -> dict[str, Any] | None:
    """How the screen's picks did afterwards against the universe they were picked from."""
    out: dict[str, Any] = {}
    for sessions in FORWARD_SESSIONS:
        key = f"d{sessions}"
        everyone = [c["forward"][key] for c in ranked if c.get("forward", {}).get(key) is not None]
        picks = [c["forward"][key] for c in ranked[:top] if c.get("forward", {}).get(key) is not None]
        if len(everyone) < 5 or not picks:
            continue
        median = float(pd.Series(everyone).median())
        out[key] = {
            "sessions": sessions, "picks": len(picks), "universe": len(everyone),
            "picks_mean": sum(picks) / len(picks), "picks_median": float(pd.Series(picks).median()),
            "universe_median": median, "universe_mean": sum(everyone) / len(everyone),
            "picks_positive": sum(1 for value in picks if value > 0) / len(picks) * 100,
            "picks_beating_median": sum(1 for value in picks if value > median) / len(picks) * 100,
        }
    return out or None


def run_screen(
    universe: str,
    horizon: str,
    *,
    tickers: list[str] | None = None,
    top: int = 25,
    as_of: str | None = None,
    min_dollar_volume: float | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    """Screen ``universe`` for ``horizon`` and return the ranked candidates with the market's regime.

    ``as_of`` re-runs the screen on a past date from prices alone (fundamentals
    have no history here, so the long-horizon score is then its price factors)
    and reports what the picks did afterwards.
    """
    if universe not in universes.UNIVERSES:
        raise ValueError(f"Unknown universe {universe!r}")
    if horizon not in HORIZONS:
        raise ValueError(f"Unknown horizon {horizon!r}")
    spec = universes.UNIVERSES[universe]
    notes: list[str] = []

    def step(stage: str, done: int = 0, total: int = 0) -> None:
        if progress:
            progress(stage, done, total)

    step("Building the universe")
    rows = universes.members(universe, tickers)
    if not rows:
        raise ValueError("The universe is empty: name at least one ticker")
    by_symbol = {row["symbol"]: row for row in rows}
    benchmark = spec.benchmark
    own = set(by_symbol)
    if universe == "custom":
        # A percentile inside five tickers says nothing, so a list is ranked
        # against its market: each name's strength is its place among the
        # market's large caps, and the regime is that market's.
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["market"]] = counts.get(row["market"], 0) + 1
        for market in counts:
            reference = universes.REFERENCE[market]
            for row in universes.members(reference):
                by_symbol.setdefault(row["symbol"], {**row, "reference": True})
        main = max(counts, key=counts.get)
        benchmark = universes.UNIVERSES[universes.REFERENCE[main]].benchmark
        notes.append("Percentile ranks and the market regime are measured against "
                     + " and ".join(universes.UNIVERSES[universes.REFERENCE[m]].label for m in counts) + ".")

    step("Downloading prices", 0, len(by_symbol))
    frames = yahoo_screen.daily_bars([*by_symbol, benchmark], years=3 if as_of else 2)
    today = date.today().isoformat()
    past = bool(as_of and as_of < today)
    cut = pd.Timestamp(as_of) if past else None

    def upto(frame: pd.DataFrame) -> pd.DataFrame:
        return frame if cut is None else frame[pd.to_datetime(frame["Date"]) <= cut]

    step("Measuring trend and momentum", 0, len(rows))
    factors: dict[str, dict] = {}
    skipped = {"no_prices": 0, "short_history": 0, "illiquid": 0, "low_price": 0, "mismatch": 0, "pinned": 0}

    def skip(symbol: str, why: str) -> None:
        if symbol in own:
            skipped[why] += 1

    for symbol, row in by_symbol.items():
        frame = frames.get(symbol)
        if frame is None:
            skip(symbol, "no_prices")
            continue
        factor = price_factors(upto(frame))
        if factor is None:
            skip(symbol, "short_history")
            continue
        # Yahoo spells a coin "<SYMBOL>-USD", and two coins can share a symbol:
        # a price far from the one the market-cap list gave is another coin's.
        listed = _num(row.get("ref_price"))
        if listed and not past and abs(float(frame["Close"].iloc[-1]) / listed - 1) > 0.2:
            skip(symbol, "mismatch")
            continue
        market = row["market"]
        floor = MIN_DOLLAR_VOLUME.get(market, 0) if min_dollar_volume is None else min_dollar_volume
        if universe != "custom" or row.get("reference"):
            if (factor["dollar_volume"] or 0) < floor:
                skip(symbol, "illiquid")
                continue
            if factor["last"] < MIN_PRICE.get(market, 0):
                skip(symbol, "low_price")
                continue
            if horizon == "swing" and (factor["atr_pct"] or 0) < PINNED_ATR_PCT:
                skip(symbol, "pinned")
                continue
        factors[symbol] = factor
    if not any(symbol in own for symbol in factors):
        raise ValueError("No instrument in the universe had enough price history to screen")
    as_of_date = max(f["last_date"] for f in factors.values())
    regime = market_regime(benchmark, upto(frames[benchmark]) if benchmark in frames else None, factors)

    strength = percentile_ranks({s: f["strength"] for s, f in factors.items()})
    structures: dict[str, dict | None] = {}
    profiles: dict[str, dict] = {}
    components: dict[str, dict[str, float | None]] = {}
    fundamental: dict[str, dict] = {}
    stocks = [s for s in factors if by_symbol[s]["kind"] == "stock"]

    if horizon == "swing":
        accumulation = percentile_ranks({s: f["up_down_volume"] for s, f in factors.items()})
        for done, (symbol, factor) in enumerate(factors.items(), start=1):
            # A reference name only gives the list its percentiles; it is not shown.
            structures[symbol] = _structure(upto(frames[symbol])) if symbol in own else None
            components[symbol] = {
                "strength": strength[symbol],
                "trend": factor["checks_passed"] / factor["checks_total"] * 100 if factor["checks_total"] else None,
                "setup": _setup_score(structures[symbol], factor["contraction"]),
                "accumulation": accumulation[symbol],
            }
            if done % 25 == 0:
                step("Reading weekly setups", done, len(factors))
    else:
        if stocks and not past:
            step("Reading company fundamentals", 0, len(stocks))
            profiles = yahoo_screen.profiles(
                stocks, progress=lambda done, total: step("Reading company fundamentals", done, total))
        elif stocks:
            notes.append("Fundamentals have no history here, so this past-dated screen ranks on price factors alone.")
        for symbol in stocks:
            fundamental[symbol] = fundamentals(by_symbol[symbol], profiles.get(symbol, {}), factors[symbol]["last"])

        def ranks(field: str, higher: bool = True) -> dict[str, float | None]:
            return percentile_ranks({s: fundamental[s].get(field) for s in stocks}, higher)

        quality = [ranks("roe"), ranks("roa"), ranks("gross_margin"), ranks("operating_margin"),
                   ranks("debt_to_equity", higher=False)]
        growth = [ranks("revenue_growth"), ranks("earnings_growth"), ranks("eps_growth_forward")]
        value = [ranks("earnings_yield"), ranks("fcf_yield"), ranks("ebitda_yield")]
        momentum = percentile_ranks({s: f["momentum_12_1"] if f["momentum_12_1"] is not None else f["ret_6m"]
                                     for s, f in factors.items()})
        calm = percentile_ranks({s: f["volatility"] for s, f in factors.items()}, higher_is_better=False)
        shallow = percentile_ranks({s: f["drawdown"] for s, f in factors.items()})
        for symbol, factor in factors.items():
            trend_filter = None if factor["above_200"] is None else (100.0 if factor["above_200"] else 0.0)
            parts: dict[str, float | None] = {
                "momentum": _weighted({"rank": momentum[symbol], "trend": trend_filter}, {"rank": 0.7, "trend": 0.3}),
                "stability": _mean([calm[symbol], shallow[symbol]]),
            }
            if symbol in fundamental and profiles.get(symbol):
                parts |= {"quality": _mean([r[symbol] for r in quality]), "growth": _mean([r[symbol] for r in growth]),
                          "value": _mean([r[symbol] for r in value])}
            else:
                parts["trend"] = (factor["checks_passed"] / factor["checks_total"] * 100
                                  if factor["checks_total"] else None)
            components[symbol] = parts

    def total(symbol: str) -> float | None:
        parts = components[symbol]
        if horizon == "invest" and "quality" not in parts:
            return _weighted(parts, _PRICE_ONLY_INVEST)
        return _weighted(parts, HORIZONS[horizon]["weights"])

    scored = sorted(((total(s), s) for s in factors if s in own),
                    key=lambda pair: (pair[0] is None, -(pair[0] or 0)))
    ranked_symbols = [symbol for score, symbol in scored if score is not None]
    shortlist = ranked_symbols[:max(top, 1)]

    # Names, sector, consensus and the next report for the names shown; the
    # long-horizon stock screen already has them.
    need = [s for s in shortlist if s not in profiles and by_symbol[s]["kind"] != "crypto"]
    if need and not past:
        step("Reading profiles of the top candidates", 0, len(need))
        profiles |= yahoo_screen.profiles(need)

    candidates = []
    for position, symbol in enumerate(ranked_symbols, start=1):
        row, factor = by_symbol[symbol], factors[symbol]
        shown = position <= top
        profile = profiles.get(symbol, {})
        if shown and symbol not in structures:
            structures[symbol] = _structure(upto(frames[symbol]))
        if symbol not in fundamental and row["kind"] == "stock" and profile:
            fundamental[symbol] = fundamentals(row, profile, factor["last"])
        figures = fundamental.get(symbol, {})
        earnings = None if past else _earnings_date(profile, row, today)
        candidate = {
            "rank": position, "symbol": symbol, "kind": row["kind"], "market": row["market"],
            "name": profile.get("longName") or row.get("name") or row.get("short_name") or symbol,
            "sector": profile.get("sector"), "industry": profile.get("industry") or profile.get("category"),
            "currency": profile.get("currency") or row.get("currency"),
            "market_cap": _num(profile.get("marketCap") or row.get("market_cap") or profile.get("totalAssets")),
            "price": factor["last"], "score": round(total(symbol) or 0, 1),
            "components": {key: (None if value is None else round(value, 1))
                           for key, value in components[symbol].items()},
            "metrics": {
                "ret_1m": factor["ret_1m"], "ret_3m": factor["ret_3m"], "ret_6m": factor["ret_6m"],
                "ret_12m": factor["ret_12m"], "strength_rank": strength[symbol],
                "pct_from_high": factor["pct_from_high"], "pct_vs_50": factor["pct_vs_50"],
                "above_200": factor["above_200"], "atr_pct": factor["atr_pct"], "volatility": factor["volatility"],
                "drawdown": factor["drawdown"], "dollar_volume": factor["dollar_volume"],
                "up_down_volume": factor["up_down_volume"], "checks_passed": factor["checks_passed"],
                "checks_total": factor["checks_total"], **figures,
            },
            "structure": structures.get(symbol),
            "next_earnings": earnings,
            # The countdown to earnings runs from today: a US name's last bar can be days old.
            "flags": _flags(row["kind"], factor, structures.get(symbol), figures, earnings, today, not past),
            "reasons": _reasons(horizon, components[symbol], factor, structures.get(symbol), figures),
        }
        if past:
            candidate["forward"] = _forward_returns(frames[symbol], as_of_date)
        candidates.append(candidate)

    if any(skipped.values()):
        labels = {"no_prices": "had no prices on Yahoo Finance",
                  "short_history": f"had under {MIN_BARS} sessions of history",
                  "illiquid": "trade too little", "low_price": "are priced too low",
                  "mismatch": "share a symbol with another coin on Yahoo Finance",
                  "pinned": "barely move (a takeover offer or a cash-like fund)"}
        notes.append("Left out: " + "; ".join(f"{count} {labels[key]}" for key, count in skipped.items() if count) + ".")
    if past:
        notes.append("A past-dated screen runs over today's listings, so anything delisted since is missing "
                     "(survivorship bias): read the outcome figures as an upper bound.")
    if horizon == "invest" and any(c["kind"] != "stock" for c in candidates):
        notes.append("Funds and crypto report no company fundamentals: their long-horizon score is momentum, "
                     "trend and stability.")
    return {
        "universe": universe, "universe_label": spec.label, "horizon": horizon,
        "horizon_label": HORIZONS[horizon]["label"], "holding": HORIZONS[horizon]["holding"],
        "as_of": as_of_date, "past": past, "screened": sum(1 for s in factors if s in own), "members": len(rows),
        "top": top,
        "weights": HORIZONS[horizon]["weights"], "component_labels": COMPONENT_LABELS,
        "regime": regime, "candidates": candidates[:top],
        "validation": _validation(candidates, top) if past else None, "notes": notes,
    }
