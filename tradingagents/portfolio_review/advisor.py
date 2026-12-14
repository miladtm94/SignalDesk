"""Advice on every holding and on the whole book, from evidence gathered first (fork-owned).

Two passes, the way a fund's desk works through a book:

1. **Position reviews**: one model call per holding, a few side by side, each
   over that holding's evidence: what it is and what the book holds of it,
   what it is worth against what was paid, its trend and weekly setup, its
   fundamentals and consensus, analyst actions and two weeks of news, what the
   desk's last full analysis of it said, and the job it does in this book (its
   weight against the limit, the holdings it moves with, its share of the
   risk). Each returns an action (Add, Hold, Trim, Sell), a target weight, the
   levels and the plan.
2. **Portfolio manager**: one call over the book's health, performance, risk
   and regime, every position review, the week's market news and the latest
   screen's shortlist. It reconciles the reviews into one plan that fits the
   cash: ordered trades with target weights, what the cash and the proceeds
   should do, and where to look for what the book lacks.

Trade sizes are worked out here from the target weights and today's prices,
never asked of the model: a model judges what a position should be well, and
does arithmetic badly.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from tradingagents.agents.signaldesk_strategy import STRATEGIES
from tradingagents.agents.structured import NO_EXTERNAL_TOOLS, bind_structured, invoke_structured
from tradingagents.dataflows.errors import VendorError
from tradingagents.dataflows.vendors import google_news
from tradingagents.dataflows.vendors.yahoo import street
from tradingagents.portfolio_review.analytics import BENCHMARKS, MARKET_LABELS, RISK_PROFILES
from tradingagents.screener.research import _extra as instrument_profile

logger = logging.getLogger(__name__)

Progress = Callable[[str, int, int], None]

NEWS_DAYS = 14
NEWS_CHARS = 1800
SUMMARY_CHARS = 1200
COVERAGE_CHARS = 1600
MAX_POSITIONS = 30
WORKERS = 3


class PositionReview(BaseModel):
    ticker: str = Field(description="The holding's ticker, exactly as given in the evidence")
    action: Literal["Add", "Hold", "Trim", "Sell"] = Field(
        description="Add: buy more. Hold: keep the units. Trim: sell part. Sell: exit the whole position.")
    timing: Literal["Now", "At a level", "On a trigger", "No trade"] = Field(
        description="Now: at market this week. At a level: a limit order at a stated price. On a trigger: after a "
                    "stated weekly close. No trade: nothing to do now.")
    conviction: int = Field(ge=1, le=5, description="1 (a close call) to 5 (the evidence lines up on every side)")
    thesis_status: Literal["Strengthening", "Intact", "Weakening", "Broken"] = Field(
        description="Whether the reason to own it is getting stronger, holds, is fading, or no longer holds")
    target_weight: float = Field(ge=0, le=100, description=(
        "Percent of the whole book, cash included, this holding should be once the plan is carried out: 0 for "
        "Sell, the current weight for Hold"))
    assessment: str = Field(description=(
        "Four to six sentences: the business or asset now, the trend and weekly setup, valuation and the "
        "consensus, what the news says, and what the position does for this book; cite the evidence"))
    plan: str = Field(description=(
        "Exactly how to act: tranches with their size, the prices or triggers in the instrument's own currency, "
        "the order type, and what to do if the price never gets there"))
    stop: float | None = Field(default=None, description=(
        "The price, in the instrument's own currency, at which the thesis is wrong and the position should go"))
    take_profit: float | None = Field(default=None, description=(
        "The price, in the instrument's own currency, at which to take profit or trim"))
    catalysts: str = Field(description="What could move it over the horizon, dated events first")
    risks: str = Field(description="What would make this call wrong, and what in the evidence already argues against it")


class Order(BaseModel):
    ticker: str = Field(description="A held ticker exactly as given, or a new instrument to buy")
    action: Literal["Buy", "Add", "Hold", "Trim", "Sell"] = Field(
        description="Buy: a new position. Add, Hold, Trim, Sell: what to do with a holding.")
    target_weight: float = Field(ge=0, le=100, description="Percent of the whole book, cash included, after the trade")
    priority: int = Field(ge=1, description="1 is the first thing to do")
    timing: str = Field(description="When and how: at market this week, a limit at a stated price, or a stated trigger")
    reason: str = Field(description="One or two sentences; say so when this overrules the position review, and why")


class Opportunity(BaseModel):
    idea: str = Field(description="A name from the screen's shortlist, or a market, sector or theme the book lacks")
    ticker: str | None = Field(default=None, description="The ticker, when the idea is one instrument from the evidence")
    why: str = Field(description="What it adds to this book, citing the evidence")
    size: str = Field(description="How much of the book, and in how many tranches")
    next_step: str = Field(description="What to do before buying: run a full analysis, run a screen, wait for a level")


class PortfolioPlan(BaseModel):
    summary: str = Field(description="Three to five sentences: the state of the book and the few moves that matter most now")
    health: str = Field(description="The diagnosis: concentration, diversification, risk, trend and cash, citing the checks")
    performance: str = Field(description=(
        "How the book has done against the benchmarks over the windows, what drove it, and whether the risk "
        "taken was paid for"))
    risks: str = Field(description="The book's main risks now, most serious first, each with what would reduce it")
    orders: list[Order] = Field(description=(
        "One order for every holding (Hold when nothing changes), then any new buys, in priority order"))
    cash_plan: str = Field(description="The target cash weight, and how the cash and the proceeds of sales fund the buys")
    opportunities: list[Opportunity] = Field(description="Where to look for what the book lacks, best first; may be empty")
    watch: str = Field(description="Dated events and price levels to watch over the horizon, and what each would change")


# --- text helpers ----------------------------------------------------------------------


def _pct(value: float | None, digits: int = 1, signed: bool = True) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.{digits}f}%" if signed else f"{value:.{digits}f}%"


def _frac(value: float | None, digits: int = 0, signed: bool = False) -> str:
    return "n/a" if value is None else _pct(value * 100, digits, signed)


def _price(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.4g}" if abs(value) < 1 else f"{value:,.2f}" if abs(value) < 10000 else f"{value:,.0f}"


def _amount(value: float | None, currency: str) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.0f} {currency}"


def _units(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 100 else f"{value:,.4g}"


def _language(language: str | None) -> str:
    return "" if not language or language.lower() == "english" else f"\n- Write every field in {language}."


def _client(analytics: dict[str, Any], allow_short: bool, notes: str | None) -> str:
    """Who the advice is for: horizon, risk profile, limits, currency, and their own words."""
    spec = STRATEGIES.get(analytics.get("strategy") or "")
    profile = RISK_PROFILES[analytics["risk_profile"]]
    limits = analytics["limits"]
    low, high = limits["cash_band"]
    lines = [
        f"- Horizon: {spec['label'].lower()}, held {spec['holding']}. {spec['guidance']}" if spec
        else "- Horizon: not stated; judge each holding over months, the way a position trader would.",
        f"- Risk profile: {profile['label']}. {profile['description']}",
        f"- Limits this review checks: no single company or coin above {limits['max_position']:.0f}% of the book, no "
        f"fund above {limits['max_position'] * limits['fund_multiple']:.0f}%, no group of holdings that move together "
        f"above {limits['max_cluster']:.0f}%; cash {low:.0f}–{high:.0f}% suits the horizon.",
        "- They can sell short." if allow_short else "- They trade long only: no short sales.",
        f"- They count their money in {analytics['currency']}; every amount below is in {analytics['currency']} "
        "unless it says otherwise.",
    ]
    if notes and notes.strip():
        lines.append(f"- In their own words: {notes.strip()[:1200]}")
    return "\n".join(lines)


def _regime(analytics: dict[str, Any]) -> str:
    lines = [f"- {r['label']} ({r['benchmark']}): {r['text']}; {_pct(r['ret_3m'])} over 3 months, "
             f"{_pct(r['from_high'])} from its 52-week high." for r in analytics.get("regime") or []]
    vix = analytics.get("volatility_index")
    if vix:
        lines.append(f"- VIX {vix['level']}, higher than on {vix['percentile']:.0f}% of the last year's days.")
    return "\n".join(lines) or "- Not measured."


def _desk_line(analysis: dict[str, Any] | None) -> str | None:
    if not analysis:
        return None
    parts = [f"{analysis['trade_date']}, rated {analysis.get('rating') or 'unrated'}"]
    if analysis.get("action_now"):
        parts.append(f"action now: {analysis['action_now']}")
    if analysis.get("signal") is not None:
        parts.append(f"signal {analysis['signal']:+d} ({analysis.get('zone')}, {analysis.get('conviction')} conviction)")
    if analysis.get("strategy"):
        parts.append(f"for a {analysis['strategy'].replace('_', '-')} strategy")
    return "- The desk's last full multi-agent analysis: " + "; ".join(parts) + "."


def evidence_pack(holding: dict[str, Any], analytics: dict[str, Any], analysis: dict[str, Any] | None,
                  live_reads: bool = True) -> str:
    """Everything the position reviewer is told about one holding."""
    ccy, base = holding["currency"], analytics["currency"]
    kind = {"stock": "company", "etf": "fund (ETF)", "fund": "managed fund", "crypto": "crypto asset"}.get(holding["kind"], holding["kind"])
    what = ", ".join(part for part in (kind, holding.get("sector"), holding.get("industry"),
                                       MARKET_LABELS.get(holding["market"]), f"quoted in {ccy}") if part)
    lines = [f"### {holding['ticker']} — {holding['name']}", what]
    held = f"- Held: {_units(holding['quantity'])} units"
    if holding.get("accounts"):
        held += f" at {', '.join(holding['accounts'])}"
    if holding.get("average_price"):
        held += f", average price {_price(holding['average_price'])} {holding.get('cost_currency') or ccy}"
    held += (f"; last close {_price(holding['price'])} {ccy} ({holding['price_date']}); worth "
             f"{_amount(holding['value'], ccy)}" + (f" = {_amount(holding['value_base'], base)}" if ccy != base else "")
             + f"; {holding['weight']:.1f}% of the book (limit {holding['limit']:.0f}%)")
    if holding.get("pnl_pct") is not None:
        held += f"; unrealised {_pct(holding['pnl_pct'])} ({holding['pnl_base']:+,.0f} {base})"
    lines.append(held + ".")
    role = []
    cluster = holding.get("cluster")
    if cluster is not None and cluster < len(analytics["clusters"]):
        group = analytics["clusters"][cluster]
        others = [m for m in group["members"] if m != holding["symbol"]]
        role.append(f"moves with {', '.join(others)} (average correlation {group['correlation']}; the group is "
                    f"{group['weight']:.0f}% of the book)")
    if holding.get("risk_share") is not None:
        role.append(f"brings {holding['risk_share']:.0f}% of the book's risk for {holding['weight']:.0f}% of its value")
    if holding.get("beta") is not None and holding.get("benchmark"):
        role.append(f"beta {holding['beta']:.2f} to {holding['benchmark']}")
    if role:
        lines.append("- Role in the book: " + "; ".join(role) + ".")
    r, rel = holding["returns"], holding["relative"]
    lines.append(
        f"- Returns in {ccy}: 1 month {_pct(r.get('1M'))}, 3 months {_pct(r.get('3M'))}, 6 months {_pct(r.get('6M'))}, "
        f"year to date {_pct(r.get('YTD'))}, 1 year {_pct(r.get('1Y'))}"
        + (f"; against {holding['benchmark']}: {_pct(rel.get('3M'))} over 3 months, {_pct(rel.get('1Y'))} over a year"
           " (percentage points)" if holding.get("benchmark") else "") + ".")
    if holding.get("checks_total"):
        lines.append(
            f"- Trend: {holding['checks_passed']} of {holding['checks_total']} trend checks; "
            f"{_pct(holding.get('pct_vs_50'), 0)} against the 50-day average; "
            f"{'above' if holding.get('above_200') else 'below'} the 200-day; {_pct(holding.get('pct_from_high'), 0)} "
            f"from the 52-week high; daily range {_pct(holding.get('atr_pct'), 1, False)}; volatility "
            f"{_pct(holding.get('volatility'), 0, False)} a year; worst fall in a year {_pct(holding.get('drawdown'), 0)}.")
    structure = holding.get("structure")
    if structure:
        zone, target = structure.get("buy_zone"), structure.get("target")
        lines.append(
            f"- Weekly setup: {structure['label']} (weekly trend {structure['trend']}, monthly trend "
            f"{structure['monthly_trend']}). {structure.get('new_money') or ''} Buy zone "
            f"{_price(zone[0]) + '–' + _price(zone[1]) if zone else 'none'}; first target "
            f"{_price(target[0]) + '–' + _price(target[1]) if target else 'none'}; trigger "
            f"{_price(structure.get('trigger'))}; invalidation {_price(structure.get('invalidation'))}"
            + (" — the price is below it now" if holding.get("below_invalidation") else "") + ".")
    f = holding.get("fundamentals") or {}
    if holding["kind"] == "stock" and any(v is not None for v in f.values()):
        lines.append(
            f"- Fundamentals: P/E {_price(f.get('pe'))}, forward P/E {_price(f.get('forward_pe'))}; ROE "
            f"{_frac(f.get('roe'))}, gross margin {_frac(f.get('gross_margin'))}, operating margin "
            f"{_frac(f.get('operating_margin'))}; revenue growth {_frac(f.get('revenue_growth'), signed=True)}, "
            f"earnings growth {_frac(f.get('earnings_growth'), signed=True)}; debt to equity "
            f"{_price(f.get('debt_to_equity'))}%; free-cash-flow yield {_frac(f.get('fcf_yield'), 1)}; dividend yield "
            f"{_pct(f.get('dividend_yield'), 1, False)}.")
        if f.get("analysts"):
            lines.append(f"- Sell side: {f['analysts']:.0f} analysts, mean rating {_price(f.get('analyst_rating'))} "
                         f"(1 strong buy … 5 strong sell), mean target {_pct(f.get('analyst_upside'), 0)} from the price"
                         + (f"; {_frac(f.get('short_float'), 1)} of the float sold short" if f.get("short_float") else "")
                         + ".")
    if holding["kind"] in ("etf", "fund") and (holding.get("expense_ratio") or holding.get("dividend_yield")):
        lines.append(f"- Fund costs and income: expense ratio {_pct(holding.get('expense_ratio'), 2, False)}; "
                     f"yield {_frac(holding.get('dividend_yield'), 1)}.")
    if holding.get("next_earnings"):
        lines.append(f"- Next earnings: {holding['next_earnings']}.")
    if holding.get("flags"):
        lines.append("- Flags: " + "; ".join(holding["flags"]) + ".")
    desk = _desk_line(analysis)
    if desk:
        lines.append(desk)
    if not live_reads:
        return "\n".join(lines)

    extra = instrument_profile({"kind": holding["kind"], "symbol": holding["symbol"]}, analytics["generated"])
    if extra:
        lines += ["", extra]
    today = analytics["generated"]
    start = (date.fromisoformat(today) - timedelta(days=NEWS_DAYS)).isoformat()
    if holding["kind"] == "stock":
        try:
            coverage = street.get_analyst_coverage(holding["symbol"], today)
            body = "\n".join(line for line in coverage.splitlines() if line.strip() and not line.startswith("# "))
            lines += ["", body[:COVERAGE_CHARS].rstrip()]
        except VendorError as exc:
            lines += ["", f"<analyst coverage unavailable: {exc}>"]
    try:
        news = google_news.get_news_google(holding["symbol"], start, today)
    except VendorError as exc:
        news = f"<news unavailable: {exc}; this is not an absence of news>"
    lines += ["", news[:NEWS_CHARS].rstrip()]
    try:
        summaries = google_news.article_summaries(holding["symbol"], start, today)
        if summaries and summaries.strip():
            lines += ["", summaries[:SUMMARY_CHARS].rstrip()]
    except VendorError as exc:
        logger.debug("No article summaries for %s: %s", holding["symbol"], exc)
    return "\n".join(lines)


def _book_brief(analytics: dict[str, Any], focus: str | None = None) -> str:
    """The book around one holding: its size, cash, largest positions and correlated groups."""
    totals, base = analytics["totals"], analytics["currency"]
    top = ", ".join(f"{h['ticker']} {h['weight']:.1f}%" for h in analytics["holdings"][:10] if h["ticker"] != focus)
    lines = [f"- Value {_amount(totals['value'], base)}: {_amount(totals['invested'], base)} invested in "
             f"{totals['priced']} holdings, cash {_amount(totals['cash'], base)} ({totals['cash_pct']:.1f}%).",
             f"- Largest other holdings: {top or 'none'}."]
    for group in analytics["clusters"][:3]:
        lines.append(f"- Moving together: {', '.join(group['members'])} ({group['weight']:.0f}% of the book, "
                     f"correlation {group['correlation']}).")
    health = analytics["health"]
    lines.append(f"- Health score {health['score']}/100 ({health['grade']}).")
    return "\n".join(lines)


def position_prompt(holding: dict[str, Any], pack: str, analytics: dict[str, Any], *, allow_short: bool,
                    notes: str | None, language: str | None) -> list[tuple[str, str]]:
    system = (
        "You are a senior portfolio manager and financial adviser reviewing one holding of a client's book, as "
        "part of a full portfolio review. Judge it as a whole: the business or asset itself, its price trend and "
        "weekly setup, valuation against growth, the sell-side view, the last two weeks of news and analyst "
        "actions, the market backdrop, and the job the position does in this book (its weight against the "
        "client's limit, the holdings it moves with, its share of the book's risk). Then decide what to do with "
        "it now.\n\n"
        f"The client:\n{_client(analytics, allow_short, notes)}\n\n"
        "Rules:\n"
        f"- {NO_EXTERNAL_TOOLS}\n"
        "- Add when the thesis is intact or stronger, the weight is below what the conviction justifies and the "
        "price is at a level worth adding at (or say the level to wait for). Hold when the position is right as it "
        "is. Trim when it is above the limit, extended far above its averages into resistance, or the conviction "
        "is lower than the weight. Sell when the thesis is broken, the weekly setup has failed with nothing to "
        "argue for staying, or the money clearly works harder elsewhere.\n"
        "- Decide from here: a loss is not a reason to sell, nor a gain a reason to hold.\n"
        "- target_weight is the percent of the whole book after acting; for Hold it is the current weight. Keep "
        "within the limits, or say why not.\n"
        "- Every level (stop, take_profit, and the zones in the plan) is a price in the instrument's own currency, "
        "taken from the evidence: the weekly zones, trigger and invalidation, the averages, the 52-week high, the "
        "consensus target. Do not invent a level the evidence does not support.\n"
        "- Tax lots and purchase dates are not known. When you trim or sell a gain, say to check the holding period "
        "first (an Australian resident needs 12 months for the capital-gains discount).\n"
        "- When earnings fall inside the horizon, say whether to act before or after the report.\n"
        "- Where evidence is thin or a source was unavailable, say so and lower the conviction; do not fill gaps "
        "from memory.\n"
        "- Write for the client: plain, specific and brief. This is decision support for a client who places "
        "their own orders." + _language(language)
    )
    human = (f"## Holding under review\n\n{pack}\n\n## The book around it\n\n{_book_brief(analytics, holding['ticker'])}"
             f"\n\n## Market backdrop\n\n{_regime(analytics)}")
    return [("system", system), ("human", human)]


def render_position(review: dict[str, Any], holding: dict[str, Any]) -> str:
    ccy = holding["currency"]
    lines = [f"### {review['ticker']} — {review['action']} ({review['timing']}, conviction {review['conviction']}/5, "
             f"thesis {review['thesis_status'].lower()})", "",
             f"**Target weight**: {review['target_weight']:.1f}% of the book (now {holding['weight']:.1f}%)", "",
             f"**Assessment**: {review['assessment'].strip()}", "", f"**Plan**: {review['plan'].strip()}", ""]
    if review.get("stop") is not None or review.get("take_profit") is not None:
        lines += [f"**Levels**: stop {_price(review.get('stop'))} {ccy} · take profit "
                  f"{_price(review.get('take_profit'))} {ccy}", ""]
    lines += [f"**Catalysts**: {review['catalysts'].strip()}", "", f"**Risks**: {review['risks'].strip()}", ""]
    return "\n".join(lines)


def _text(answer: Any) -> str:
    text = getattr(answer, "content", answer)
    if isinstance(text, list):   # some providers answer in content blocks
        text = "".join(block.get("text", "") if isinstance(block, dict) else str(block) for block in text)
    return str(text)


def review_position(holding: dict[str, Any], pack: str, analytics: dict[str, Any], llm: Any, *,
                    callbacks: list | None, allow_short: bool, notes: str | None,
                    language: str | None) -> dict[str, Any]:
    prompt = position_prompt(holding, pack, analytics, allow_short=allow_short, notes=notes, language=language)
    config = {"callbacks": callbacks} if callbacks else None
    structured = bind_structured(llm, PositionReview, f"Position review {holding['ticker']}")
    answer = None
    if structured is not None:
        answer = invoke_structured(structured.with_config(config) if config else structured, prompt,
                                   f"Position review {holding['ticker']}")
    if isinstance(answer, PositionReview):
        review = answer.model_dump()
        review["ticker"] = holding["ticker"]
        if review["action"] == "Trim" and review["target_weight"] <= 0:
            review["action"] = "Sell"      # trimming to nothing is selling
        if review["action"] == "Sell":
            review["target_weight"] = 0.0
        elif review["action"] == "Hold":
            review["target_weight"] = holding["weight"]
        review["markdown"] = render_position(review, holding)
        return review
    return {"ticker": holding["ticker"], "action": None, "markdown": _text(llm.invoke(prompt, config=config))}


# --- the portfolio manager ------------------------------------------------------------------


def analytics_brief(analytics: dict[str, Any]) -> str:
    """The book's numbers for the portfolio manager: health, performance, risk, allocation."""
    base, totals, risk = analytics["currency"], analytics["totals"], analytics["risk"]
    perf = analytics["performance"]
    labels = {b["symbol"]: b["label"] for b in perf["benchmarks"]}
    lines = ["### Health", f"- Score {analytics['health']['score']}/100 ({analytics['health']['grade']})."]
    lines += [f"- {c['label']}: {c['score']}/100 — {c['detail']}." for c in analytics["health"]["components"]]
    lines += [f"- [{flag['severity']}] {flag['text']}" for flag in analytics["health"]["flags"]]
    blend = ", ".join(f"{b['weight']:.0f}% {labels.get(b['benchmark'], b['benchmark'])}" for b in perf["blend"])
    lines += ["", f"### Performance in {base} (today's holdings over each window; blended benchmark: {blend or 'n/a'})"]
    for window in perf["windows"]:
        others = ", ".join(f"{labels.get(sym, sym)} {_pct(value)}" for sym, value in window["benchmarks"].items())
        lines.append(f"- {window['key']}: book {_pct(window['portfolio'])}, blended {_pct(window['blended'])}; {others}")
    lines += ["", "### Risk over the last year",
              f"- Volatility {_pct(risk.get('volatility'), 0, False)} against {_pct(risk.get('benchmark_volatility'), 0, False)} "
              f"for the blend; worst fall {_pct(risk.get('drawdown'), 0)} against {_pct(risk.get('benchmark_drawdown'), 0)}; "
              f"beta {risk.get('beta', 'n/a')} to the blend, {risk.get('beta_spy', 'n/a')} to the S&P 500; correlation "
              f"{risk.get('correlation', 'n/a')}; tracking error {_pct(risk.get('tracking_error'), 0, False)}; "
              f"excess return over the year {_pct(risk.get('excess_1y'))}; information ratio "
              f"{risk.get('information_ratio', 'n/a')}; down capture {risk.get('down_capture', 'n/a')}%, up capture "
              f"{risk.get('up_capture', 'n/a')}%; one day in twenty loses more than "
              f"{_amount(risk.get('var_95_day'), base)} ({_pct(risk.get('var_95_day_pct'), 2, False)}); diversification "
              f"ratio {risk.get('diversification_ratio', 'n/a')}."]
    alloc = analytics["allocation"]
    for key, title in (("kind", "Asset class"), ("market", "Market"), ("currency", "Currency"), ("sector", "Sector")):
        lines.append(f"- {title}: " + ", ".join(f"{row['label']} {row['pct']:.0f}%" for row in alloc[key][:8]))
    conc = analytics["concentration"]
    lines.append(f"- Concentration: top holding {conc['top_holding']} {conc['top_weight']:.1f}%, top five "
                 f"{conc['top5_weight']:.0f}%, {conc.get('effective_positions')} effective positions.")
    for group in analytics["clusters"]:
        lines.append(f"- Moving together: {', '.join(group['members'])} — {group['weight']:.0f}% of the book, "
                     f"correlation {group['correlation']}.")
    lines += ["", f"### Totals\n- Value {_amount(totals['value'], base)}; invested {_amount(totals['invested'], base)}; "
                  f"cash {_amount(totals['cash'], base)} ({totals['cash_pct']:.1f}%); unrealised "
                  f"{_amount(totals.get('pnl'), base)} ({_pct(totals.get('pnl_pct'))}) on the holdings with a cost."]
    if analytics.get("unpriced"):
        lines.append("- Not priced, so not in these figures: " + "; ".join(u["error"] for u in analytics["unpriced"]))
    return "\n".join(lines)


def _review_brief(holding: dict[str, Any], review: dict[str, Any] | None) -> str:
    head = (f"- {holding['ticker']} ({holding['name']}; {holding['weight']:.1f}% of the book, limit {holding['limit']:.0f}%; "
            f"{_price(holding['price'])} {holding['currency']}; 3 months {_pct(holding['returns'].get('3M'))}"
            + (f"; weekly setup {holding['structure']['label']}" if holding.get("structure") else "") + ")")
    if not review:
        return head + ": not reviewed."
    if not review.get("action"):
        return head + ": the review came back as free text — " + review["markdown"][:500].replace("\n", " ")
    return (head + f": **{review['action']}** to {review['target_weight']:.1f}% ({review['timing']}, conviction "
            f"{review['conviction']}/5, thesis {review['thesis_status'].lower()}). {review['assessment'][:420]} "
            f"Plan: {review['plan'][:320]}")


def _screen_brief(screen: dict[str, Any] | None) -> str:
    if not screen:
        return ("No recent screen. When the book lacks a market, sector or factor, name it and the screen to run "
                "(SignalDesk's Screener ranks the ASX 200, US large caps, US and ASX ETFs, and the top coins).")
    picks = {p["ticker"]: p for p in screen.get("picks") or []}
    lines = [f"The latest screen: {screen['universe_label']}, {screen['horizon_label'].lower()}, as of {screen['as_of']}."]
    for c in screen["candidates"][:12]:
        pick = picks.get(c["symbol"])
        lines.append(
            f"- {c['symbol']} ({c.get('name')}; {c.get('sector') or c.get('kind')}; {_price(c.get('price'))} "
            f"{c.get('currency') or ''}; score {c.get('score', 0):.0f}"
            + (f"; weekly setup {c['structure']['label']}" if c.get("structure") else "")
            + (f"; {'; '.join(c.get('reasons') or [])}" if c.get("reasons") else "")
            + (f"; flags: {'; '.join(c['flags'])}" if c.get("flags") else "") + ")"
            + (f" — triage: {pick['verdict']}, conviction {pick['conviction']}/5: {pick['thesis']}" if pick else ""))
    return "\n".join(lines)


def manager_prompt(analytics: dict[str, Any], reviews: dict[str, dict[str, Any]], *, allow_short: bool,
                   notes: str | None, language: str | None, market_news: str, screen: dict[str, Any] | None
                   ) -> list[tuple[str, str]]:
    system = (
        "You are the chief investment officer of a private wealth desk, finishing a full review of one client's "
        "portfolio. You have the book's numbers (health checks, performance against benchmarks, risk, allocation "
        "and the holdings that move together), a review of every holding by your portfolio managers, the "
        "market's regime and the week's news, and the latest screen's shortlist. Turn them into one plan the "
        "client can carry out this week.\n\n"
        f"The client:\n{_client(analytics, allow_short, notes)}\n\n"
        "Rules:\n"
        f"- {NO_EXTERNAL_TOOLS}\n"
        "- One order for every holding, using its ticker exactly as given, then any new buys. Start from the "
        "position reviews and overrule one only for a reason of the whole book (the limits, the cash, a group that "
        "moves together and is too large, a better use of the money); say so in that order's reason.\n"
        "- Make the plan fundable: buys are paid for by cash above the target cash weight and by sales and trims. "
        "The target weights of every holding and new buy plus the target cash weight should add up to about 100.\n"
        "- Fix the health flags that matter, biggest first. Do not trade for its own sake: a small drift is not "
        "worth the costs and the tax.\n"
        "- Compare honestly with the benchmarks: if the book has trailed a cheap index fund after its risk, say so "
        "and say what would change it.\n"
        "- Opportunities: name what the book lacks (a market, a sector, a factor, defensive ballast, income) and "
        "the best ways to fill it. Prefer names from the screen's shortlist, quoting its evidence; otherwise name "
        "the theme and the screen or analysis to run. Never invent prices, figures or news for a name the evidence "
        "does not cover.\n"
        "- Tax lots are not known: where the plan sells gains, say to check holding periods first.\n"
        "- Write for the client: plain, specific and brief. This is decision support for a client who places "
        "their own orders." + _language(language)
    )
    holdings = analytics["holdings"]
    human = (
        f"## The book as of {analytics['as_of']}\n\n{analytics_brief(analytics)}\n\n"
        "## Position reviews\n\n" + "\n".join(_review_brief(h, reviews.get(h["ticker"])) for h in holdings)
        + f"\n\n## Market backdrop\n\n{_regime(analytics)}\n\n{market_news.strip()}\n\n"
        f"## Opportunities on file\n\n{_screen_brief(screen)}"
    )
    return [("system", system), ("human", human)]


def _round_units(units: float, kind: str) -> float:
    """Whole units for shares and funds; coins in fractions."""
    if kind == "crypto":
        return math.copysign(math.floor(abs(units) * 10000) / 10000, units)
    return math.copysign(math.floor(abs(units)), units)


def size_orders(plan_orders: list[dict[str, Any]], analytics: dict[str, Any], screen: dict[str, Any] | None,
                fx: Callable[[str], float | None] | None = None) -> dict[str, Any]:
    """Each order's trade in units and in the review currency, the cash it leaves, and what does not add up.

    ``fx`` gives today's rate from a currency into the review's, for a new name
    priced in a currency the book does not hold.
    """
    total, base = analytics["totals"]["value"], analytics["currency"]
    held = {h["ticker"]: h for h in analytics["holdings"]}
    candidates = {c["symbol"]: c for c in (screen or {}).get("candidates") or []}
    rates = {h["currency"]: h["rate"] for h in analytics["holdings"] if h.get("rate")}
    rates.setdefault(base, 1.0)
    cash = analytics["totals"]["cash"]
    sized, warnings, ordered = [], [], set()
    for order in sorted(plan_orders, key=lambda o: o.get("priority") or 99):
        ticker = str(order["ticker"]).strip().upper()
        if ticker in ordered or any(row["ticker"] == ticker for row in sized):
            warnings.append(f"{ticker} had more than one order; the first, by priority, is kept.")
            continue
        holding = held.get(ticker)
        row = {**order, "ticker": ticker, "held": holding is not None, "current_weight": 0.0, "trade_value": None,
               "trade_units": None, "price": None, "currency": None, "name": None}
        if holding is not None:
            ordered.add(ticker)
            row |= {"current_weight": holding["weight"], "price": holding["price"], "currency": holding["currency"],
                    "name": holding["name"]}
            if order["action"] == "Hold":
                row["target_weight"] = holding["weight"]
                row["trade_value"], row["trade_units"] = 0.0, 0.0
            elif order["action"] == "Sell":
                row["target_weight"] = 0.0
                row["trade_units"] = -holding["quantity"]
                row["trade_value"] = -holding["value_base"]
            else:
                delta = (order["target_weight"] - holding["weight"]) / 100 * total
                rate = holding.get("rate") or 1.0
                units = _round_units(delta / (holding["price"] * rate), holding["kind"]) if holding["price"] else 0.0
                if order["action"] == "Trim":
                    units = max(units, -holding["quantity"])
                    if units > 0:
                        warnings.append(f"{ticker}: a trim to {order['target_weight']:.1f}% is above today's "
                                        f"{holding['weight']:.1f}%, so no units are sold.")
                        units = 0.0
                elif order["action"] == "Add" and units < 0:
                    warnings.append(f"{ticker}: an add to {order['target_weight']:.1f}% is below today's "
                                    f"{holding['weight']:.1f}%, so no units are bought.")
                    units = 0.0
                row["trade_units"] = units
                row["trade_value"] = round(units * holding["price"] * rate, 2)
        else:
            candidate = candidates.get(ticker)
            value = order["target_weight"] / 100 * total
            row["trade_value"] = round(value, 2)
            if candidate and candidate.get("price"):
                ccy = candidate.get("currency") or base
                rate = rates.get(ccy) or (fx(ccy) if fx else None)
                row |= {"price": candidate["price"], "currency": ccy, "name": candidate.get("name")}
                if rate:
                    units = _round_units(value / (candidate["price"] * rate), candidate.get("kind") or "stock")
                    row["trade_units"] = units
                    row["trade_value"] = round(units * candidate["price"] * rate, 2)
        if row["trade_value"] is not None:
            cash -= row["trade_value"]
        sized.append(row)
    missing = [h["ticker"] for h in analytics["holdings"] if h["ticker"] not in ordered]
    if missing:
        warnings.append(f"No order for {', '.join(missing)}: read as Hold.")
    cash_pct = cash / total * 100 if total else None
    if cash < -0.005 * total:
        warnings.append(f"The plan spends {-cash:,.0f} {base} more than the cash and the proceeds: do the sales and "
                        "trims first and scale the buys to what they raise.")
    low, _high = analytics["limits"]["cash_band"]
    if cash_pct is not None and 0 <= cash_pct < low / 2:
        warnings.append(f"The plan leaves {cash_pct:.1f}% in cash, under half the {low:.0f}% the horizon suits.")
    return {"orders": sized, "cash_after": round(cash, 2), "cash_after_pct": None if cash_pct is None else round(cash_pct, 2),
            "turnover": round(sum(abs(o["trade_value"] or 0) for o in sized), 2), "warnings": warnings}


def render(analytics: dict[str, Any], reviews: list[dict[str, Any]], plan: dict[str, Any] | None,
           sizing: dict[str, Any] | None, plan_text: str | None) -> str:
    base = analytics["currency"]
    lines = [f"# Portfolio review — {analytics['as_of']}", ""]
    if plan:
        lines += ["## Summary", "", plan["summary"].strip(), "", "## Health", "", plan["health"].strip(), "",
                  "## Performance", "", plan["performance"].strip(), "", "## Risks", "", plan["risks"].strip(), "",
                  "## The plan", "", "| # | Ticker | Action | Now | Target | Trade | When | Why |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for order in (sizing or {}).get("orders") or []:
            trade = "—"
            if order.get("trade_units"):
                trade = f"{order['trade_units']:+,.4g} units ({order['trade_value']:+,.0f} {base})"
            elif order.get("trade_value"):
                trade = f"{order['trade_value']:+,.0f} {base}"
            lines.append(f"| {order.get('priority')} | {order['ticker']} | {order['action']} | "
                         f"{order['current_weight']:.1f}% | {order['target_weight']:.1f}% | {trade} | "
                         f"{order['timing']} | {order['reason']} |")
        if sizing:
            lines += ["", f"Cash after the plan: {sizing['cash_after']:,.0f} {base} ({sizing['cash_after_pct']}%)."]
            lines += [f"- {warning}" for warning in sizing["warnings"]]
        lines += ["", "## Cash", "", plan["cash_plan"].strip(), "", "## Opportunities", ""]
        for idea in plan["opportunities"]:
            lines.append(f"- **{idea['idea']}**{' (' + idea['ticker'] + ')' if idea.get('ticker') else ''}: "
                         f"{idea['why']} Size: {idea['size']}. Next: {idea['next_step']}")
        lines += ["", "## What to watch", "", plan["watch"].strip(), ""]
    elif plan_text:
        lines += [plan_text.strip(), ""]
    lines += ["## Position reviews", ""] + [review["markdown"] for review in reviews]
    return "\n".join(lines)


def advise_book(
    analytics: dict[str, Any],
    llm: Any,
    *,
    position_llm: Any | None = None,
    analyses: dict[str, dict[str, Any]] | None = None,
    screen: dict[str, Any] | None = None,
    allow_short: bool = False,
    notes: str | None = None,
    language: str | None = None,
    callbacks: list | None = None,
    progress: Progress | None = None,
    workers: int = WORKERS,
    fx: Callable[[str], float | None] | None = None,
) -> dict[str, Any]:
    """Review every holding with ``position_llm`` (``llm`` when not given), then plan the book with ``llm``.

    ``analyses`` maps a ticker to the desk's last full analysis of it, ``screen``
    is the latest screen's result with its triage (opportunities to weigh).
    Raises RuntimeError when no holding could be reviewed.
    """
    def step(stage: str, done: int = 0, total: int = 0) -> None:
        if progress:
            progress(stage, done, total)

    analyses = analyses or {}
    holdings = analytics["holdings"][:MAX_POSITIONS]
    total = len(holdings)
    step("Gathering news and analyst actions", 0, total)
    packs: dict[str, str] = {}

    def gather(holding: dict[str, Any]) -> tuple[str, str]:
        analysis = analyses.get(holding["ticker"])
        try:
            return holding["ticker"], evidence_pack(holding, analytics, analysis)
        except Exception as exc:  # noqa: BLE001 - a vendor's odd answer costs the news, not the review
            logger.warning("Evidence for %s is numbers only: %s", holding["ticker"], exc)
            return holding["ticker"], (evidence_pack(holding, analytics, analysis, live_reads=False)
                                       + f"\n\n<news, analyst actions and profile unavailable: {type(exc).__name__}>")

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(copy_context().run, gather, h) for h in holdings]
        for done, future in enumerate(futures, start=1):
            ticker, pack = future.result()
            packs[ticker] = pack
            step("Gathering news and analyst actions", done, total)

    reviewer = position_llm or llm
    reviews: dict[str, dict[str, Any]] = {}
    errors: list[str] = []

    def one(holding: dict[str, Any]) -> dict[str, Any]:
        return review_position(holding, packs[holding["ticker"]], analytics, reviewer, callbacks=callbacks,
                               allow_short=allow_short, notes=notes, language=language)

    step("Reviewing each holding", 0, total)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(copy_context().run, one, h): h for h in holdings}
        for done, (future, holding) in enumerate(futures.items(), start=1):
            try:
                reviews[holding["ticker"]] = future.result()
            except Exception as exc:  # noqa: BLE001 - one failed review leaves the others usable
                logger.warning("Position review of %s failed: %s", holding["ticker"], exc)
                errors.append(f"{holding['ticker']}: {exc}")
            step(f"Reviewed {holding['ticker']}", done, total)
    if not reviews:
        raise RuntimeError("No holding could be reviewed. " + (errors[0] if errors else ""))

    step("Writing the portfolio plan", total, total)
    try:
        market_news = google_news.get_global_news_google(analytics["generated"], 7, 14)
    except VendorError as exc:
        market_news = f"<market news unavailable: {exc}>"
    prompt = manager_prompt(analytics, reviews, allow_short=allow_short, notes=notes, language=language,
                            market_news=market_news[:3500], screen=screen)
    config = {"callbacks": callbacks} if callbacks else None
    structured = bind_structured(llm, PortfolioPlan, "Portfolio plan")
    answer = None
    if structured is not None:
        answer = invoke_structured(structured.with_config(config) if config else structured, prompt, "Portfolio plan")
    ordered = [reviews[h["ticker"]] for h in holdings if h["ticker"] in reviews]
    if isinstance(answer, PortfolioPlan):
        plan = answer.model_dump()
        sizing = size_orders(plan["orders"], analytics, screen, fx)
        markdown = render(analytics, ordered, plan, sizing, None)
        plan_text = None
    else:
        plan, sizing = None, None
        plan_text = _text(llm.invoke(prompt, config=config))
        markdown = render(analytics, ordered, None, None, plan_text)
    if errors:
        sizing = sizing or {"warnings": []}
        sizing["warnings"] = [*sizing.get("warnings", []), *(f"Not reviewed — {e}" for e in errors)]
    return {"positions": ordered, "plan": plan, "plan_text": plan_text, "sizing": sizing, "markdown": markdown,
            "reviewed": len(reviews), "skipped": [h["ticker"] for h in analytics["holdings"][MAX_POSITIONS:]],
            "errors": errors, "benchmarks": list(BENCHMARKS)}
