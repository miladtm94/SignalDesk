"""The caller's strategy as the agents read it: horizon and whether they short (fork-owned).

Upstream's agents pick a horizon themselves, and every run in the console's
history said "3-6 months" whatever the caller traded. Its rating scale is also
written for someone who holds the instrument: "Underweight: reduce exposure".
For a name the caller does not own and cannot short, that is not an action, and
most of the bearish calls in the console's history were exactly that. The
strategy block states both facts once, so the analysts weigh the right
timeframe and the decision agents say what the caller can actually do.

Kept apart from upstream's prompts: the block joins the instrument context the
graph builds at run start (see the console's graph subclass), so no upstream
agent file changes.
"""

from __future__ import annotations

from typing import Any

STRATEGIES: dict[str, dict[str, Any]] = {
    "swing": {
        "label": "Swing trade",
        "holding": "about 2 to 8 weeks",
        "sessions": 20,
        "guidance": (
            "The daily and weekly price structure, the reward against the risk to the stop, and the "
            "events of the next few weeks (earnings, data, index changes) decide. Targets and the stop "
            "should be ones the price can reach within the holding period; a thesis that needs quarters "
            "to play out is not a swing setup. Earnings inside the window is a risk to size or wait for."
        ),
    },
    "position": {
        "label": "Position trade",
        "holding": "about 1 to 6 months",
        "sessions": 60,
        "guidance": (
            "The weekly and monthly trend, the next one or two earnings reports, estimate revisions and "
            "valuation against growth decide. Daily swings matter only for where to enter. Scale in at "
            "weekly support rather than chasing, and set the stop below the weekly structure."
        ),
    },
    "long_term": {
        "label": "Long-term investment",
        "holding": "a year or more",
        "sessions": 250,
        "guidance": (
            "The quality of the business, its competitive position, growth and valuation decide. A weak "
            "chart is a reason to scale in slowly, not to pass, and short-term sentiment is noise unless "
            "it reveals something about the business. Name what would break the thesis rather than a "
            "tight stop."
        ),
    },
}


# Why the trading strategies carry a decision discipline: over the console's history the
# desk turned nearly every screened leader into "do not buy now". The plans stacked gates
# (wait for the FOMC and the CPI print, read a filing first, confirm the price), measured the
# reward only to the prior high (so any stock near its high looked like a coin flip), and
# entered only on a pullback. A walk-forward check of 35 past screens (Jun 2025 to Oct 2026)
# found the pullback limit filled about a third of the time, and the names it missed rose
# about 3% over the next month; a buy on a close above resistance did best in every market
# tested. The memory log's lessons, scored over five sessions, kept adding caution on top.
DISCIPLINE = (
    " Decision discipline: scheduled macro releases (the Fed, inflation, jobs data) come every "
    "month and are known to everyone, so they are a reason to size a position, not to delay it; "
    "only the instrument's own event inside the window (its earnings, a vote, an unlock) justifies "
    "waiting. A check nobody has made (a filing not yet read, two feeds that disagree on the price) "
    "lowers the size or the conviction; it is not a precondition for acting. For a name at or near "
    "its highs, measure the reward to a target the trend can reach in the holding period (a "
    "projection of two to three ATRs, or the next resistance above the high), not to the prior "
    "high it is already pressing. A Buy or Overweight should leave the caller an order they can "
    "place today: a starter at the close, or a buy on a close above resistance, beside any pullback "
    "tranche, since a plan whose every buy waits for a dip and an event is a Hold in practice. "
    "Lessons from past calls were scored over five sessions, shorter than this horizon, and mostly "
    "on other instruments: weigh them as anecdotes, not rules."
)


def strategy_sessions(strategy: str | None) -> int | None:
    """Trading sessions over which the strategy's calls should be judged."""
    spec = STRATEGIES.get(strategy or "")
    return spec["sessions"] if spec else None


def render_strategy(strategy: str | None, allow_short: bool = False) -> str:
    """The strategy block for the instrument context; empty when no strategy was given."""
    spec = STRATEGIES.get(strategy or "")
    if spec is None:
        return ""
    text = (
        f" The caller's strategy: {spec['label'].lower()}, held {spec['holding']}. Judge the "
        f"evidence over that horizon. {spec['guidance']} State the plan's time horizon within it."
    )
    if strategy in ("swing", "position"):
        text += DISCIPLINE
    if allow_short:
        return text + (" The caller can sell short, so a bearish call on an instrument they do not hold "
                       "can be a short with its own entry, stop and target.")
    return text + (
        " The caller trades long only and does not sell short. For an instrument they do not hold, "
        "Underweight and Sell can only mean do not buy: say so (Avoid, or wait for a stated price) "
        "instead of recommending a reduction or a short they cannot make."
    )
