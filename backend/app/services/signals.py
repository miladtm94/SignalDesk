"""One signal from a run's views, and the move it means for the caller's book (display only).

A run ends in one of five ratings, but the desk behind it often disagrees with
itself: the research manager leans one way, the sentiment the other, and the
timing says wait. The gauge shows where the views add up and how much they
agree, so a narrow Underweight reads differently from a unanimous one.

Every input is read from the agents' rendered sections at request time and
nothing parsed here is stored (the same rule as ``charts.py``): the rating is
the run's typed ``final_rating``; the research manager's recommendation, the
trader's action, the sentiment band and the Action Now line are labelled lines
of their reports.

The rating scale is written for a holder ("Underweight: reduce exposure"). The
move translates it for the book the run was decided against: with no position
and no shorting, a bearish call means do not buy, not "reduce".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from ..models import Decision, RunSection
from .charts import decision_stance, plan_tranches

# Five zones, from the platform's own five ratings: its Sell and Buy are the strong ends.
ZONES = (
    (-60.0, "Strong sell", "Sell"),
    (-20.0, "Underweight", "Underweight"),
    (20.0, "Neutral", "Hold"),
    (60.0, "Overweight", "Overweight"),
    (101.0, "Strong buy", "Buy"),
)
RATING_VALUE = {"buy": 1.0, "overweight": 0.5, "hold": 0.0, "underweight": -0.5, "sell": -1.0}
TRADER_VALUE = {"buy": 0.75, "hold": 0.0, "sell": -0.75}
SENTIMENT_VALUE = {"bullish": 1.0, "mildly bullish": 0.5, "neutral": 0.0, "mixed": 0.0,
                   "mildly bearish": -0.5, "bearish": -1.0}
# What to do at today's price: acting now is the strongest read either way.
TIMING_VALUE = {"Buy now": 1.0, "Wait for breakout": 0.25, "Wait for pullback": 0.25, "Hold": 0.0,
                "Take profit": -0.5, "Exit": -1.0, "Avoid": -1.0}
# The final decision carries most weight; the views it weighed share the rest.
WEIGHTS = {"rating": 0.40, "research": 0.20, "sentiment": 0.15, "timing": 0.15, "trader": 0.10}
FACTOR_LABELS = {"rating": "Portfolio manager", "research": "Research manager", "sentiment": "Sentiment",
                 "timing": "Timing (action now)", "trader": "Trader"}

_LINE = r"^[\s>*_#-]*{label}[\s*_]*[:=-]\s*[*_]*\s*([A-Za-z][A-Za-z ]+?)[*_]*\s*(?:\(|$|[.;,])"
_RECOMMENDATION = re.compile(_LINE.format(label="recommendation"), re.I | re.M)
_ACTION = re.compile(_LINE.format(label="action"), re.I | re.M)
_SENTIMENT = re.compile(_LINE.format(label="overall sentiment"), re.I | re.M)
_HORIZON = re.compile(r"^[\s>*_#-]*time horizon[\s*_]*[:=-]\s*(.+)$", re.I | re.M)
_SENTIMENT_SCORE = re.compile(r"overall sentiment[^\n]*?score:\s*(-?\d+(?:\.\d+)?)\s*/\s*10", re.I)


def zone_for(score: float) -> tuple[str, str]:
    """The zone a score in -100..100 falls in, and the rating it corresponds to."""
    for upper, label, rating in ZONES:
        if score < upper:
            return label, rating
    return ZONES[-1][1], ZONES[-1][2]


def _content(sections: Iterable[RunSection]) -> dict[str, str]:
    return {section.section_key: (section.content_md or "").replace("**", "") for section in sections}


def _word(pattern: re.Pattern, text: str, values: dict[str, float]) -> tuple[str, float] | None:
    found = pattern.search(text or "")
    if not found:
        return None
    word = " ".join(found.group(1).split()).lower()
    # Longest first, so "mildly bearish" is not read as "bearish".
    for key in sorted(values, key=len, reverse=True):
        if word.startswith(key):
            return key, values[key]
    return None


def _factors(decision: Decision | None, content: dict[str, str]) -> list[dict[str, Any]]:
    factors: list[dict[str, Any]] = []

    def add(key: str, value: float, reading: str) -> None:
        factors.append({"key": key, "label": FACTOR_LABELS[key], "value": round(value * 100),
                        "reading": reading, "weight": WEIGHTS[key]})

    rating = (decision.rating or "").strip().lower() if decision is not None else ""
    if rating in RATING_VALUE:
        add("rating", RATING_VALUE[rating], decision.rating)
    research = _word(_RECOMMENDATION, content.get("research_manager", ""), RATING_VALUE)
    if research:
        add("research", research[1], research[0].title())
    trader = _word(_ACTION, content.get("trader", ""), TRADER_VALUE)
    if trader:
        add("trader", trader[1], trader[0].title())
    sentiment_text = content.get("sentiment_report", "")
    band = _word(_SENTIMENT, sentiment_text, SENTIMENT_VALUE)
    score = _SENTIMENT_SCORE.search(sentiment_text)
    if score:
        value = max(-1.0, min(1.0, (float(score.group(1)) - 5) / 5))
        add("sentiment", value, f"{band[0].title() if band else 'Score'} {float(score.group(1)):g}/10")
    elif band:
        add("sentiment", band[1], band[0].title())
    stance = decision_stance(content_sections(content))
    if stance in TIMING_VALUE:
        add("timing", TIMING_VALUE[stance], stance)
    return factors


class _Section:
    """A section as ``decision_stance`` reads it, from already-flattened content."""

    def __init__(self, key: str, text: str) -> None:
        self.section_key, self.content_md = key, text


def content_sections(content: dict[str, str]) -> list[_Section]:
    return [_Section(key, text) for key, text in content.items()]


def _conviction(score: float, factors: list[dict[str, Any]]) -> tuple[str, int, int]:
    """How firmly the views back the signal: those on its side against those with a side."""
    sign = 1 if score > 0 else -1 if score < 0 else 0
    sided = [f for f in factors if f["value"] != 0]
    agree = sum(1 for f in sided if (f["value"] > 0) == (sign > 0)) if sign else 0
    if not sided or not sign:
        return "Low", agree, len(sided)
    share = agree / len(sided)
    if share >= 0.8 and abs(score) >= 40:
        return "High", agree, len(sided)
    if share >= 0.6:
        return "Medium", agree, len(sided)
    return "Low", agree, len(sided)


def _units(value: float) -> str:
    if abs(value) >= 10:
        return f"{value:,.0f}"
    return f"{value:,.1f}".removesuffix(".0") if abs(value) >= 1 else f"{value:.3g}"


def _money(value: float) -> str:
    return f"{value:,.2f}" if value < 1000 else f"{value:,.0f}"


def your_move(rating: str | None, stance: str | None, tranches: list[dict[str, Any]],
              book: dict[str, Any] | None, allow_short: bool = False) -> dict[str, Any] | None:
    """The rating and stance as one action the caller can take with the book the run was decided against."""
    direction = RATING_VALUE.get((rating or "").strip().lower())
    if direction is None:
        return None
    buys = [t for t in tranches if t.get("side") == "buy"]
    sells = [t for t in tranches if t.get("side") == "sell"]
    first_buy, first_sell = (buys[0] if buys else None), (sells[0] if sells else None)
    cash = (book or {}).get("cash")
    currency = (book or {}).get("currency") or ""

    def buy_detail() -> str:
        if not first_buy:
            return "No entry price was stated: set one before acting."
        amount = (f" (about {_money(cash * first_buy['size_pct'] / 100)}{' ' + currency if currency else ''})"
                  if cash else "")
        return (f"First tranche: {first_buy['size_pct']:g}% of cash{amount} at {_money(first_buy['price'])}"
                + (f", {first_buy['trigger']}" if first_buy.get("trigger") else "") + ".")

    if book is None:
        if direction > 0:
            return {"tone": "positive", "headline": "Buy or add" if stance == "Buy now" else "Buy on the plan's terms",
                    "detail": buy_detail() + " Decided without your book: size it against what you already hold."}
        if direction < 0:
            return {"tone": "negative", "headline": "Reduce if you hold it; don't buy if you don't",
                    "detail": "Decided without your book, so the rating is read both ways."}
        return {"tone": "neutral", "headline": "Hold if you own it; no entry yet",
                "detail": "Decided without your book."}

    units = float(book.get("units") or 0)
    if units > 0:
        held = f"your {_units(units)} units"
        if direction > 0 and stance == "Buy now":
            return {"tone": "positive", "headline": f"Add to {held}", "detail": buy_detail()}
        if direction > 0:
            return {"tone": "positive", "headline": f"Hold {held}; add on the plan's level",
                    "detail": buy_detail()}
        if direction == 0 and stance not in ("Take profit", "Exit"):
            return {"tone": "neutral", "headline": f"Hold {held}", "detail": "No add and no trim at this price."}
        if direction <= -1 or stance == "Exit":
            return {"tone": "negative", "headline": f"Exit {held}",
                    "detail": (f"Sell into {_money(first_sell['price'])} ({first_sell['trigger']})."
                               if first_sell else "The plan states no exit price: use the stop as the line.")}
        if first_sell:
            trim = units * first_sell["size_pct"] / 100
            if units >= 1:      # shares trade whole (a broker's fractional residue aside)
                trim = max(1.0, round(trim))
            return {"tone": "negative", "headline": f"Trim about {_units(trim)} of {held}",
                    "detail": f"{first_sell['size_pct']:g}% of the position at {_money(first_sell['price'])}"
                              + (f", {first_sell['trigger']}" if first_sell.get("trigger") else "") + "."}
        return {"tone": "negative", "headline": f"Trim {held}", "detail": "The plan states no sell price."}

    if units < 0:
        return {"tone": "neutral", "headline": f"You are short {_units(-units)} units",
                "detail": "The rating is written for a long holder: read a Buy as cover, a Sell as stay short."}
    if direction > 0 and stance == "Buy now":
        return {"tone": "positive", "headline": "Open a position", "detail": buy_detail()}
    if direction > 0:
        what = "pullback" if stance == "Wait for pullback" else "breakout" if stance == "Wait for breakout" else "entry"
        return {"tone": "positive", "headline": f"Set an alert: buy on the {what}", "detail": buy_detail()}
    if direction == 0:
        return {"tone": "neutral", "headline": "Watch: no entry yet",
                "detail": buy_detail() if first_buy else "Nothing to do until the setup changes."}
    if allow_short:
        return {"tone": "negative", "headline": "Short candidate, or stay out",
                "detail": "You hold none; a short needs its own entry, stop and target."}
    return {"tone": "negative", "headline": "Avoid: don't open a position",
            "detail": f"You hold none, so {rating} means do not buy. Revisit if the setup changes"
                      + (f" (a buy was planned only at {_money(first_buy['price'])})." if first_buy else ".")}


def run_signal(decision: Decision | None, sections: Iterable[RunSection], book: dict[str, Any] | None = None,
               config: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The run's gauge and the move it means; None until the final rating is in."""
    if decision is None or (decision.rating or "").strip().lower() not in RATING_VALUE:
        # Views without the final decision (a run under way or one that failed) are not a call.
        return None
    sections = list(sections)
    content = _content(sections)
    factors = _factors(decision, content)
    total = sum(f["weight"] for f in factors)
    score = sum(f["value"] * f["weight"] for f in factors) / total
    zone, rating_equivalent = zone_for(score)
    conviction, agree, sided = _conviction(score, factors)
    stance = decision_stance(content_sections(content))
    tranches, _source = plan_tranches(sections)
    config = config or {}
    return {
        "score": round(score), "zone": zone, "rating_equivalent": rating_equivalent,
        "conviction": conviction, "agree": agree, "sided": sided, "factors": factors,
        "move": your_move(decision.rating if decision else None, stance, tranches, book,
                          bool(config.get("allow_short"))),
        "strategy": config.get("strategy"),
        "horizon": _plan_horizon(content.get("portfolio_manager", "")),
    }


def _plan_horizon(text: str) -> str | None:
    found = _HORIZON.search(text or "")
    value = found.group(1).strip() if found else ""
    return None if not value or value.lower().startswith("not provided") else value[:120]


# --- the screener -------------------------------------------------------------------

SETUP_VALUE = {"buy_zone": 1.0, "wait_breakout": 0.4, "wait_pullback": 0.1, "hold": 0.0,
               "take_profit": -0.4, "avoid": -0.8}
REGIME_VALUE = {"risk_on": 0.6, "mixed": 0.0, "risk_off": -0.6}
SCREEN_ONLY_LIMIT = 59.0
SCREEN_LABELS = {"rank": "Screen score", "setup": "Weekly setup", "trend": "Trend checks",
                 "regime": "Market regime", "triage": "Model triage"}


def screen_signal(candidate: dict[str, Any], horizon: str, regime: str | None,
                  pick: dict[str, Any] | None = None) -> dict[str, Any]:
    """One candidate of a screen on the same gauge as a run.

    The screen score is a percentile inside the universe, so it says how a name
    ranks, not whether to buy it: the setup says whether today's price is an
    entry, the regime whether the market is helping, and the model's triage,
    when asked, what the numbers cannot see.
    """
    swing = horizon == "swing"
    weights = {"rank": 0.40, "setup": 0.25 if swing else 0.15, "trend": 0.15 if swing else 0.20,
               "regime": 0.10, "triage": 0.30}
    factors: list[dict[str, Any]] = []

    def add(key: str, value: float, reading: str) -> None:
        factors.append({"key": key, "label": SCREEN_LABELS[key], "value": round(max(-1, min(1, value)) * 100),
                        "reading": reading, "weight": weights[key]})

    score = candidate.get("score")
    if isinstance(score, (int, float)):
        add("rank", (score - 50) / 50, f"{score:.0f} of 100")
    structure = candidate.get("structure") or {}
    if structure.get("stance") in SETUP_VALUE:
        add("setup", SETUP_VALUE[structure["stance"]], structure.get("label") or structure["stance"])
    metrics = candidate.get("metrics") or {}
    passed, total = metrics.get("checks_passed"), metrics.get("checks_total")
    if isinstance(passed, (int, float)) and total:
        add("trend", passed / total * 2 - 1, f"{passed} of {total}")
    if regime in REGIME_VALUE:
        add("regime", REGIME_VALUE[regime], regime.replace("_", "-").title())
    if pick and pick.get("verdict"):
        conviction = int(pick.get("conviction") or 3)
        value = {"Research now": conviction / 5, "Watchlist": 0.1, "Pass": -conviction / 5}.get(pick["verdict"], 0)
        add("triage", value, f"{pick['verdict']} · {conviction}/5")
    total_weight = sum(f["weight"] for f in factors) or 1
    value = sum(f["value"] * f["weight"] for f in factors) / total_weight
    if not (pick and pick.get("verdict")):
        # Numbers alone cannot see a guidance cut or an offering: until the model
        # has read the news, a candidate stops short of the strong ends.
        value = max(-SCREEN_ONLY_LIMIT, min(SCREEN_ONLY_LIMIT, value))
    zone, rating_equivalent = zone_for(value)
    conviction, agree, sided = _conviction(value, factors)
    return {"score": round(value), "zone": zone, "rating_equivalent": rating_equivalent, "conviction": conviction,
            "agree": agree, "sided": sided, "factors": factors, "move": None, "strategy": None}


def with_screen_signals(result: dict[str, Any] | None, research: dict[str, Any] | None) -> dict[str, Any] | None:
    """A screen's result with each candidate's signal added, computed as it is read."""
    if not result:
        return result
    picks = {pick.get("ticker"): pick for pick in ((research or {}).get("picks") or [])}
    regime = (result.get("regime") or {}).get("state")
    return {**result, "candidates": [
        {**candidate, "signal": screen_signal(candidate, result.get("horizon", "swing"), regime,
                                              picks.get(candidate.get("symbol")))}
        for candidate in result.get("candidates") or []
    ]}
