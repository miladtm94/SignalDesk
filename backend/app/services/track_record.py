"""How the console's past calls did: every completed run against what its price did next.

The memory log settles a decision after five sessions, and only for the log
the run wrote to. A swing or position plan plays out over weeks, and the
question a person asks of their history is broader: when it said buy, did the
stock beat the market over the horizon I trade, and when it said stay out, was
that money better off elsewhere? This answers it from the runs table and daily
closes, at several horizons at once, so a call is judged on its own timeframe.

A directional call is a hit when its alpha (the stock's return less its
benchmark's over the same sessions) has the sign the rating claims, as
upstream's backtest scores it; Hold claims no direction. For a long-only
person "Avoid" pays when the name lags its benchmark, which is the same test.
Nothing here is stored: it is recomputed from prices when asked, and kept for
a while in memory so the page does not download them on every visit.
"""

from __future__ import annotations

import logging
import threading
import time
from bisect import bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.adapters.tradingagents_adapter import benchmark_for, book_position, daily_closes

from ..database import SessionLocal
from ..models import Run
from .signals import RATING_VALUE, run_signal

logger = logging.getLogger(__name__)

HORIZONS = (5, 20, 60)
STRATEGY_SESSIONS = {"swing": 20, "position": 60, "long_term": 250}
CACHE_SECONDS = 30 * 60
_cache: dict[tuple, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def _closes(symbols: set[str]) -> dict[str, list[tuple[str, float]] | None]:
    """Daily closes for each symbol, fetched side by side; None for one that could not be had."""
    def fetch(symbol: str):
        try:
            return symbol, daily_closes(symbol)
        except Exception as exc:  # noqa: BLE001 - one symbol's outage is not the record's
            logger.info("No closes for %s: %s", symbol, exc)
            return symbol, None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(fetch, sorted(symbols)))


def _forward(series: list[tuple[str, float]] | None, day: str, sessions: int) -> tuple[float, str] | None:
    """The return from the close on or before ``day`` to ``sessions`` closes later, and the date it ends."""
    if not series:
        return None
    dates = [d for d, _ in series]
    start = bisect_right(dates, day) - 1
    if start < 0 or start + sessions >= len(series):
        return None
    return series[start + sessions][1] / series[start][1] - 1, series[start + sessions][0]


def _over(series, bench, day: str, sessions: int) -> dict[str, Any] | None:
    own = _forward(series, day, sessions)
    if own is None:
        return None
    raw, ended = own
    alpha = None
    if bench is not None:
        dates = [d for d, _ in bench]
        start, end = bisect_right(dates, day) - 1, bisect_right(dates, ended) - 1
        if 0 <= start < end:
            alpha = raw - (bench[end][1] / bench[start][1] - 1)
    return {"raw": round(raw * 100, 2), "alpha": None if alpha is None else round(alpha * 100, 2), "until": ended}


def _benchmark(run: Run) -> str | None:
    if run.benchmark_ticker:
        return run.benchmark_ticker
    if run.asset_type == "crypto":
        # A coin is measured against Bitcoin, Bitcoin against nothing.
        return None if run.ticker.upper().startswith("BTC") else "BTC-USD"
    return benchmark_for(run.ticker)


def _summary(calls: list[dict[str, Any]], sessions: int) -> dict[str, Any]:
    key = str(sessions)
    scored = [c for c in calls if c["outcomes"].get(key) and c["direction"] != 0]
    hits = [c for c in scored if _measure(c, key) * c["direction"] > 0]
    bullish = [c for c in scored if c["direction"] > 0]
    bearish = [c for c in scored if c["direction"] < 0]
    holds = [c for c in calls if c["outcomes"].get(key) and c["direction"] == 0]

    def mean(group, field="alpha"):
        values = [c["outcomes"][key][field] if c["outcomes"][key][field] is not None else c["outcomes"][key]["raw"]
                  for c in group]
        return round(fmean(values), 2) if values else None

    high = [c for c in scored if c.get("conviction") == "High"]
    return {
        "sessions": sessions, "scored": len(scored), "hits": len(hits),
        "hit_rate": round(len(hits) / len(scored) * 100) if scored else None,
        "bullish": len(bullish), "bullish_alpha": mean(bullish), "bullish_raw": mean(bullish, "raw"),
        "bearish": len(bearish), "bearish_alpha": mean(bearish), "bearish_raw": mean(bearish, "raw"),
        "holds": len(holds), "hold_alpha": mean(holds),
        "high_conviction": len(high),
        "high_conviction_hit_rate": (round(sum(1 for c in high if _measure(c, key) * c["direction"] > 0)
                                           / len(high) * 100) if high else None),
        "pending": sum(1 for c in calls if not c["outcomes"].get(key)),
    }


def _measure(call: dict[str, Any], key: str) -> float:
    outcome = call["outcomes"][key]
    return outcome["alpha"] if outcome["alpha"] is not None else outcome["raw"]


def track_record(include_backtests: bool = False) -> dict[str, Any]:
    """Every completed, rated run with what its price did after it, and hit rates per horizon."""
    with SessionLocal() as session:
        query = select(Run).options(selectinload(Run.decision), selectinload(Run.sections)).where(
            Run.status == "completed")
        if not include_backtests:
            query = query.where(Run.backtest_id.is_(None))
        runs = [run for run in session.scalars(query).unique().all()
                if run.decision is not None and (run.decision.rating or "").lower() in RATING_VALUE]
        rows = []
        for run in runs:
            book = book_position(run.portfolio_snapshot, run.ticker)
            signal = run_signal(run.decision, run.sections, book, run.config_snapshot)
            rows.append({
                "run_id": run.id, "ticker": run.ticker, "trade_date": run.trade_date.isoformat(),
                "asset_type": run.asset_type, "rating": run.decision.rating,
                "direction": (RATING_VALUE[run.decision.rating.lower()] > 0) - (RATING_VALUE[run.decision.rating.lower()] < 0),
                "held": None if book is None else book["units"], "backtest": run.backtest_id is not None,
                "strategy": (run.config_snapshot or {}).get("strategy"),
                "signal": signal and signal["score"], "conviction": signal and signal["conviction"],
                "move": signal and signal["move"] and signal["move"]["headline"],
                "benchmark": _benchmark(run), "model": run.deep_think_llm,
            })
    signature = (include_backtests, tuple(sorted((r["run_id"], r["rating"]) for r in rows)), time.strftime("%Y-%m-%d"))
    with _lock:
        cached = _cache.get(signature)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]

    prices = _closes({r["ticker"] for r in rows} | {r["benchmark"] for r in rows if r["benchmark"]})
    missing = sorted({r["ticker"] for r in rows if prices.get(r["ticker"]) is None})
    for row in rows:
        series, bench = prices.get(row["ticker"]), prices.get(row["benchmark"]) if row["benchmark"] else None
        sessions = sorted({*HORIZONS, *([STRATEGY_SESSIONS[row["strategy"]]] if row["strategy"] in STRATEGY_SESSIONS else [])})
        row["outcomes"] = {str(n): _over(series, bench, row["trade_date"], n) for n in sessions}
        row["strategy_sessions"] = STRATEGY_SESSIONS.get(row["strategy"])
        after = sum(1 for day, _ in series or [] if day > row["trade_date"])
        row["since"] = _over(series, bench, row["trade_date"], after) if after else None

    # The same ticker and date decided more than once: the spread is run-to-run noise, not new evidence.
    groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows:
        groups[(row["ticker"], row["trade_date"])].add(row["rating"])
    repeats = [{"ticker": t, "trade_date": d, "ratings": sorted(r)} for (t, d), r in groups.items() if len(r) > 1]

    bearish_unheld = [r for r in rows if r["direction"] < 0 and r["held"] == 0]
    result = {
        "calls": sorted(rows, key=lambda r: (r["trade_date"], r["ticker"]), reverse=True),
        "horizons": [_summary(rows, n) for n in HORIZONS],
        "ratings": {rating: sum(1 for r in rows if r["rating"] == rating)
                    for rating in ("Buy", "Overweight", "Hold", "Underweight", "Sell")},
        "bearish_on_unheld": len(bearish_unheld),
        "bearish": sum(1 for r in rows if r["direction"] < 0),
        "disagreeing_repeats": repeats,
        "missing_prices": missing,
        "as_of": max((series[-1][0] for series in prices.values() if series), default=None),
    }
    with _lock:
        _cache[signature] = (time.monotonic(), result)
    return result
