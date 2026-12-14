"""Read the screen's shortlist with a model, before any full analysis is spent on it (fork-owned).

The screen ranks on numbers. This step gathers what the numbers cannot see for
each of the top candidates (the news of the last two weeks, the consensus, the
next earnings date, what a fund holds, how a coin is positioned), hands the
model one evidence pack per candidate with the market's regime, and asks for a
triage: which names deserve a full multi-agent analysis now, which to watch,
which to pass on, each with a thesis, catalysts, risks and how to act.

It is one model call over evidence already in the prompt, so it costs about as
much as a single analyst turn, against the dozen or more a full analysis takes
per ticker.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from tradingagents.agents.structured import NO_EXTERNAL_TOOLS, bind_structured, invoke_structured
from tradingagents.dataflows.errors import VendorError
from tradingagents.dataflows.vendors import crypto_market, google_news
from tradingagents.dataflows.vendors.yahoo import funds
from tradingagents.screener.engine import COMPONENT_LABELS, HORIZONS

logger = logging.getLogger(__name__)

NEWS_DAYS = 14
NEWS_CHARS = 1500
EXTRA_CHARS = 900
MAX_CANDIDATES = 15


class Pick(BaseModel):
    ticker: str = Field(description="The candidate's ticker, exactly as given in the evidence")
    verdict: Literal["Research now", "Watchlist", "Pass"] = Field(
        description="Research now: worth a full analysis today. Watchlist: a good name at the wrong moment "
                    "(its own earnings too close, the trend not yet turned, news still to settle). Pass: the "
                    "evidence argues against it. Trading above the buy zone is not by itself the wrong moment.")
    conviction: int = Field(ge=1, le=5, description="1 (weak) to 5 (the evidence lines up on every side)")
    thesis: str = Field(description="Two or three sentences: why this, why now, citing the evidence")
    catalysts: str = Field(description="What could move it over the horizon: dated events first")
    risks: str = Field(description="What would make this wrong, and what in the evidence already argues against it")
    plan: str = Field(description="How to act: the zone to buy in or the trigger to wait for, and the level that "
                                  "ends the idea, using the levels in the evidence")


class ScreenResearch(BaseModel):
    market_view: str = Field(description="What the regime and the shortlist together say about the market now")
    picks: list[Pick] = Field(description="Every candidate given, best first")
    summary: str = Field(description="Which names to analyse first and why, and what the shortlist has in common "
                                     "(sectors, themes) that concentrates risk")


def _pct(value: float | None, digits: int = 0, signed: bool = True) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}%" if signed else f"{value:.{digits}f}%"


def _fraction(value: float | None, digits: int = 0, signed: bool = False) -> str:
    return "n/a" if value is None else _pct(value * 100, digits, signed)


def _level(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.2f}" if abs(value) < 1000 else f"{value:,.0f}"


def _money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "n/a"
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(value) >= size:
            return f"{value / size:,.1f}{unit} {currency or ''}".strip()
    return f"{value:,.0f} {currency or ''}".strip()


def _numbers(candidate: dict, horizon: str) -> list[str]:
    metrics, structure = candidate["metrics"], candidate.get("structure") or {}
    parts = ", ".join(f"{COMPONENT_LABELS.get(key, key)} {value:.0f}" for key, value in candidate["components"].items()
                      if value is not None)
    lines = [
        f"- Screen: rank {candidate['rank']}, score {candidate['score']:.0f} of 100 ({parts}; each is a percentile "
        f"within the universe or a 0-100 rule score)",
        f"- Returns: 1 month {_fraction(metrics.get('ret_1m'), signed=True)}, 3 months "
        f"{_fraction(metrics.get('ret_3m'), signed=True)}, 6 months {_fraction(metrics.get('ret_6m'), signed=True)}, "
        f"12 months {_fraction(metrics.get('ret_12m'), signed=True)}; {_pct(metrics.get('pct_from_high'))} from the "
        f"52-week high; {_pct(metrics.get('pct_vs_50'))} against the 50-day average; "
        f"{'above' if metrics.get('above_200') else 'below'} the 200-day average; "
        f"{metrics.get('checks_passed')} of {metrics.get('checks_total')} trend checks",
        f"- Risk: daily range (ATR) {_pct(metrics.get('atr_pct'), 1, False)} of price, annualised volatility "
        f"{_pct(metrics.get('volatility'), 0, False)}, worst drawdown in a year {_pct(metrics.get('drawdown'))}; "
        f"average value traded a day {_money(metrics.get('dollar_volume'), candidate.get('currency'))}",
    ]
    if structure:
        zone, target = structure.get("buy_zone"), structure.get("target")
        lines.append(
            f"- Weekly setup: {structure.get('label')} (weekly trend {structure.get('trend')}, monthly trend "
            f"{structure.get('monthly_trend')}). {structure.get('new_money')} "
            f"Buy zone {_level(zone[0]) + '–' + _level(zone[1]) if zone else 'none'}; first target "
            f"{_level(target[0]) + '–' + _level(target[1]) if target else 'none'}; invalidation "
            f"{_level(structure.get('invalidation'))}; reward to risk "
            f"{'n/a' if structure.get('reward_risk') is None else format(structure['reward_risk'], '.1f') + 'x'}")
    if candidate["kind"] == "stock" and (metrics.get("roe") is not None or metrics.get("forward_pe") is not None):
        lines.append(
            f"- Fundamentals: P/E {_level(metrics.get('pe'))}, forward P/E {_level(metrics.get('forward_pe'))}; "
            f"ROE {_fraction(metrics.get('roe'))}, gross margin {_fraction(metrics.get('gross_margin'))}, operating "
            f"margin {_fraction(metrics.get('operating_margin'))}; revenue growth "
            f"{_fraction(metrics.get('revenue_growth'), signed=True)}, earnings growth "
            f"{_fraction(metrics.get('earnings_growth'), signed=True)}; debt to equity "
            f"{_level(metrics.get('debt_to_equity'))}%; free-cash-flow yield {_fraction(metrics.get('fcf_yield'), 1)}; "
            f"dividend yield {_pct(metrics.get('dividend_yield'), 1, False)}")
    if metrics.get("analysts"):
        lines.append(
            f"- Sell side: {metrics['analysts']:.0f} analysts, mean rating {_level(metrics.get('analyst_rating'))} "
            f"(1 strong buy … 5 strong sell), mean target {_pct(metrics.get('analyst_upside'))} from the price"
            + (f"; {_fraction(metrics.get('short_float'), 1)} of the float sold short"
               if metrics.get("short_float") else ""))
    if candidate.get("next_earnings"):
        lines.append(f"- Next earnings: {candidate['next_earnings']}")
    if candidate.get("flags"):
        lines.append("- Flags: " + "; ".join(candidate["flags"]))
    return lines


def _extra(candidate: dict, as_of: str) -> str:
    """What only a fund or a coin has: its holdings, or its supply and positioning."""
    try:
        if candidate["kind"] == "etf":
            text = funds.get_fund_profile(candidate["symbol"], as_of)
        elif candidate["kind"] == "crypto":
            text = crypto_market.get_crypto_profile(candidate["symbol"], as_of)
        else:
            return ""
    except VendorError as exc:
        logger.debug("No profile for %s: %s", candidate["symbol"], exc)
        return ""
    body = "\n".join(line for line in text.splitlines() if line and not line.startswith("#"))
    return body[:EXTRA_CHARS]


def evidence_pack(candidate: dict, horizon: str, as_of: str, live: bool) -> str:
    """Everything the model is told about one candidate."""
    title = f"### {candidate['symbol']} — {candidate['name']}"
    what = ", ".join(str(part) for part in (
        {"stock": "company", "etf": "fund", "crypto": "crypto asset"}.get(candidate["kind"]),
        candidate.get("sector"), candidate.get("industry"),
        f"market cap {_money(candidate.get('market_cap'), candidate.get('currency'))}" if candidate.get("market_cap") else None,
        f"price {_level(candidate['price'])} {candidate.get('currency') or ''}".strip()) if part)
    lines = [title, what, *_numbers(candidate, horizon)]
    if live:
        extra = _extra(candidate, as_of)
        if extra:
            lines += ["", extra]
        start = (date.fromisoformat(as_of) - timedelta(days=NEWS_DAYS)).isoformat()
        try:
            news = google_news.get_news_google(candidate["symbol"], start, as_of)
        except VendorError as exc:
            news = f"<news unavailable: {exc}; this is not an absence of news>"
        lines += ["", news[:NEWS_CHARS].rstrip()]
    return "\n".join(lines)


def render(research: ScreenResearch) -> str:
    lines = ["## Market view", "", research.market_view.strip(), "", "## Shortlist", ""]
    for position, pick in enumerate(research.picks, start=1):
        lines += [f"### {position}. {pick.ticker} — {pick.verdict} (conviction {pick.conviction}/5)", "",
                  f"**Thesis**: {pick.thesis.strip()}", "", f"**Catalysts**: {pick.catalysts.strip()}", "",
                  f"**Risks**: {pick.risks.strip()}", "", f"**Plan**: {pick.plan.strip()}", ""]
    return "\n".join([*lines, "## Summary", "", research.summary.strip(), ""])


def holdings_block(holdings: list[dict[str, Any]] | None, symbols: list[str]) -> str:
    """What the caller already holds, led by the shortlist's names, for the triage to weigh."""
    if not holdings:
        return ""
    units: dict[str, float] = {}
    for row in holdings:
        symbol = str(row.get("ticker") or "").upper()
        if symbol:
            units[symbol] = units.get(symbol, 0.0) + float(row.get("quantity") or 0)
    listed = [s for s in symbols if units.get(s.upper())]
    others = [s for s in units if s not in {x.upper() for x in listed} and units[s]]
    lines = ["## The caller's holdings", ""]
    lines += [f"- Already held: {s} ({units[s.upper()]:,.4g} units)" for s in listed] or ["- None of the candidates is held."]
    if others:
        lines.append("- Also held: " + ", ".join(others))
    return "\n".join(lines)


def build_prompt(result: dict, packs: list[str], holdings: str = "") -> list[tuple[str, str]]:
    horizon = HORIZONS[result["horizon"]]
    regime = result["regime"]
    breadth = regime.get("breadth_above_200")
    system = (
        f"You are a portfolio strategist triaging a screen for a {horizon['label'].lower()} held "
        f"{horizon['holding']}. A quantitative screen ranked {result['screened']} instruments in "
        f"{result['universe_label']} as of {result['as_of']}; below are its top candidates, each with the "
        "numbers the screen used, the weekly price structure, fundamentals and consensus where they exist, and "
        "the last two weeks of news. A full multi-agent analysis is expensive, so decide where it should go.\n\n"
        "For every candidate give a verdict (Research now, Watchlist or Pass), a conviction from 1 to 5, a "
        "thesis, the catalysts, the risks, and a plan that names the buy zone or trigger and the invalidation "
        "level from the evidence. Rank them best first.\n\n"
        "Rules:\n"
        "- " + NO_EXTERNAL_TOOLS + "\n"
        "- A high screen score is where you start, not your conclusion: news can break a chart (an officer "
        "leaving, a guidance cut, an offering) and a strong name can be the wrong price today.\n"
        "- Weigh the horizon. For a swing trade the setup, the reward against the risk and events in the next "
        "weeks decide; earnings within days is a reason to wait unless the plan is to hold through them. For a "
        "long-term investment the quality of the business, its valuation and its growth decide, and a weak "
        "chart is a reason to scale in slowly, not to pass.\n"
        "- A leader extended above its buy zone is not a Watchlist name for that alone: checked over 35 past "
        "screens, such names kept outperforming more often than names sitting in their buy zone, and a "
        "pullback limit filled only about a third of the time. Give it a plan with a way in that does not "
        "depend on a pullback (a close above resistance or the recent high, or a small starter with the "
        "stop under the last weekly swing low) alongside the buy zone.\n"
        "- Weigh the regime: in a risk-off market fewer names deserve Research now.\n"
        "- Say when candidates are the same bet (one sector, one theme, one commodity) and rank the best "
        "expression of it first rather than recommending all of them.\n"
        "- Give Research now to no more than half of the candidates. Passing is a result.\n"
        "- When the caller's holdings are given: a candidate they already hold is a question of adding, not "
        "of a new entry, so say whether to add; prefer names that are not the same bet as what they hold, and "
        "say when a pick would concentrate the book in one sector or theme. They trade long only.\n"
        "- Quote figures and levels as given. Where the evidence is thin or a source was unavailable, say so "
        "and lower the conviction; do not fill gaps from memory.\n"
        "- This is research triage, not a trade instruction or personal financial advice."
    )
    human = (
        f"## Market regime ({regime.get('benchmark')})\n\n{regime.get('text')} "
        + (f"{breadth:.0f}% of the universe is above its 200-day average; " if breadth is not None else "")
        + f"{regime.get('near_highs')} names are within 3% of a 52-week high and {regime.get('near_lows')} within "
        f"3% of a 52-week low.\n\n## Candidates\n\n" + "\n\n".join(packs)
        + ("\n\nNotes on the screen: " + " ".join(result["notes"]) if result.get("notes") else "")
        + (f"\n\n{holdings}" if holdings else "")
    )
    return [("system", system), ("human", human)]


def research_shortlist(
    result: dict[str, Any],
    llm: Any,
    *,
    count: int = 10,
    callbacks: list | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    holdings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Triage the top ``count`` candidates of a screen ``result`` with ``llm``.

    ``holdings`` (the caller's positions: ticker and quantity) lets the triage
    tell an add from a new entry and a diversifier from more of the same bet.

    Returns the rendered markdown and, where the provider returned the typed
    answer, the picks as dictionaries.
    """
    candidates = result["candidates"][:max(1, min(count, MAX_CANDIDATES))]
    live = not result.get("past")
    packs = []
    for done, candidate in enumerate(candidates, start=1):
        if progress:
            progress(f"Gathering evidence for {candidate['symbol']}", done, len(candidates))
        packs.append(evidence_pack(candidate, result["horizon"], result["as_of"], live))
    prompt = build_prompt(result, packs, holdings_block(holdings, [c["symbol"] for c in candidates]))
    if progress:
        progress("Reading the shortlist", len(candidates), len(candidates))
    config = {"callbacks": callbacks} if callbacks else None
    structured = bind_structured(llm, ScreenResearch, "Screen research")
    answer = None
    if structured is not None:
        answer = invoke_structured(structured.with_config(config) if config else structured, prompt, "Screen research")
    if isinstance(answer, ScreenResearch):
        known = {candidate["symbol"] for candidate in candidates}
        picks = [pick.model_dump() for pick in answer.picks if pick.ticker in known]
        return {"markdown": render(answer), "picks": picks, "symbols": [c["symbol"] for c in candidates],
                "evidence_chars": sum(len(pack) for pack in packs)}
    text = llm.invoke(prompt, config=config).content
    if isinstance(text, list):   # some providers answer in content blocks
        text = "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in text)
    return {"markdown": str(text), "picks": None, "symbols": [c["symbol"] for c in candidates],
            "evidence_chars": sum(len(pack) for pack in packs)}
