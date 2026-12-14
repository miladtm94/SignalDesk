"""Version-sensitive adapter around the upstream TradingAgents package.

No module outside ``backend.adapters`` may import ``tradingagents``. Keeping
the semi-private streaming surface here gives upgrades one repair point.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import LLMResult
from pydantic import BaseModel, Field, PrivateAttr, ValidationError

from backend.app.settings import (
    LIVE_DATA_GRACE_DAYS,
    LLM_MAX_RETRIES,
    LLM_REQUEST_TIMEOUT_SECONDS,
    RESULTS_DIR,
)
from tradingagents import __version__ as CORE_VERSION
from tradingagents.agents.rating import run_rating
from tradingagents.agents.signaldesk_strategy import STRATEGIES, render_strategy, strategy_sessions
from tradingagents.backtest import iter_grid, summarize as summarize_backtest
from tradingagents.dataflows import (
    coverage as data_coverage,
    health as data_health,
    price_structure,
)
from tradingagents.dataflows.config import run_config
from tradingagents.dataflows.symbols import normalize_symbol
from tradingagents.dataflows.vendors.yahoo import lookup as symbol_lookup
from tradingagents.dataflows.vendors.yahoo.ohlcv import load_ohlcv
from tradingagents.default_config import DEFAULT_CONFIG, news_vendor_chain
from tradingagents.graph import trading_graph as _trading_graph
from tradingagents.graph.trading_graph import TradingAgentsGraph
from tradingagents.llm_clients import (
    claude_code,
    create_tier_client as _create_tier_client,
    tier_provider,
)
from tradingagents.llm_clients.api_key_env import PROVIDER_API_KEY_ENV
from tradingagents.llm_clients.model_catalog import MODEL_OPTIONS
from tradingagents.memory import TradingMemoryLog
from tradingagents.memory.settlement import resolve_benchmark
from tradingagents.output_languages import OUTPUT_LANGUAGE_OPTIONS
from tradingagents.portfolio import PortfolioContext, Position
from tradingagents.portfolio_review import (
    BENCHMARKS as REVIEW_BENCHMARKS,
    RISK_PROFILES,
    advise_book,
    review_book,
)
from tradingagents.portfolio_review.advisor import analytics_brief as review_brief
from tradingagents.portfolio_review.analytics import book_overview
from tradingagents.screener import (
    HORIZONS as SCREEN_HORIZONS,
    UNIVERSES as SCREEN_UNIVERSES,
    run_screen,
)
from tradingagents.screener.research import (
    MAX_CANDIDATES as SCREEN_RESEARCH_MAX,
    research_shortlist,
)

logger = logging.getLogger(__name__)

# Providers billed to the person's own plan rather than per token.
PLAN_PROVIDERS = frozenset({"claude", "chatgpt"})


class RunStopped(Exception):
    """The run was stopped on request between two of its steps."""


def _console_tier_client(config: dict[str, Any], tier: str, **extra: Any):
    """Upstream's tier client, with the console's request timeout when one is set.

    v0.6 builds each tier's client inside ``TradingAgentsGraph.__init__`` and no
    longer exposes a provider-kwargs hook, so the console's ``llm_timeout`` is
    applied here. Graphs built without that key are unaffected.
    """
    timeout = config.get("llm_timeout")
    if timeout is not None:
        # A Claude plan call is one Claude Code process, so its timeout covers the
        # whole answer, not one read of a stream: never cut it below upstream's.
        if tier_provider(config, tier) == claude_code.PROVIDER:
            timeout = max(float(timeout), claude_code.DEFAULT_TIMEOUT)
        extra.setdefault("timeout", float(timeout))
    return _create_tier_client(config, tier, **extra)


_trading_graph.create_tier_client = _console_tier_client


_REASONING_CONTROLS: dict[str, dict[str, Any]] = {
    "openai": {
        "config_key": "openai_reasoning_effort",
        "env_var": "TRADINGAGENTS_OPENAI_REASONING_EFFORT",
        "label": "Reasoning effort",
        "levels": ["none", "low", "medium", "high", "xhigh", "max"],
        "default": "medium",
    },
    "google": {
        "config_key": "google_thinking_level",
        "env_var": "TRADINGAGENTS_GOOGLE_THINKING_LEVEL",
        "label": "Thinking level",
        "levels": ["minimal", "low", "medium", "high"],
        "default": "medium",
    },
    "anthropic": {
        "config_key": "anthropic_effort",
        "env_var": "TRADINGAGENTS_ANTHROPIC_EFFORT",
        "label": "Reasoning effort",
        "levels": ["low", "medium", "high"],
        "default": "high",
    },
    # The Claude plan takes the same setting through Claude Code's --effort; on a
    # plan, effort spends usage limits rather than money, so medium is suggested.
    "claude": {
        "config_key": "anthropic_effort",
        "env_var": "TRADINGAGENTS_ANTHROPIC_EFFORT",
        "label": "Reasoning effort",
        "levels": ["low", "medium", "high", "xhigh", "max"],
        "default": "medium",
    },
    "chatgpt": {
        "config_key": "openai_reasoning_effort",
        "env_var": "TRADINGAGENTS_OPENAI_REASONING_EFFORT",
        "label": "Reasoning effort",
        "levels": ["low", "medium", "high"],
        "default": "medium",
    },
}


def _reasoning_control(provider: str, model: str) -> dict[str, Any] | None:
    """Describe the provider knobs that upstream forwards to its LLM clients.

    Upstream v0.5.0 no longer publishes UI metadata in ``model_catalog`` even
    though the three configuration keys remain supported. Keep this web-only
    presentation metadata at the adapter boundary instead of restoring it to
    the core package.
    """
    control = _REASONING_CONTROLS.get(provider.lower())
    if control is None:
        return None
    result = copy.deepcopy(control)
    model_name = model.lower()
    if provider == "google" and model_name != "custom" and "flash-lite" in model_name:
        result["default"] = "minimal"
    return result


class ConsoleTradingAgentsGraph(TradingAgentsGraph):
    """The upstream graph as the console runs it; see ``_console_tier_client``.

    ``strategy_note`` (the caller's horizon and whether they short) joins the
    instrument context every agent reads, so no upstream prompt changes.
    """

    strategy_note: str = ""

    def resolve_instrument_context(self, ticker: str, asset_type: str = "stock",
                                   trade_date: str | None = None) -> str:
        return super().resolve_instrument_context(ticker, asset_type, trade_date) + self.strategy_note


@dataclass(frozen=True)
class SectionEvent:
    section_key: str
    content_md: str
    structured_json: dict[str, Any] | None = None


@dataclass(frozen=True)
class AdapterResult:
    final_state: dict[str, Any]
    decision: str | None
    usage: dict[str, Any]
    report_path: Path
    degraded_streaming: bool = False


@dataclass(frozen=True)
class MarketChartData:
    symbol: str
    as_of: str
    candles: list[dict[str, str | float]]
    # Bars before the first candle, so a 200-day average is defined from the
    # chart's first day instead of starting 200 sessions in.
    history: list[dict[str, str | float]] = field(default_factory=list)


def core_version() -> str:
    """The version of the core package this console runs.

    Read from the code, not the install's metadata: an editable install keeps the
    version it was installed at until it is reinstalled, so after an upstream
    merge the metadata named the release before it.
    """
    return CORE_VERSION or "unknown"


def load_current_market_chart(
    symbol: str, limit: int = 180, since: date | None = None, warmup: int = 0
) -> MarketChartData:
    """Load current daily OHLCV candles through the upstream market-data path.

    ``since`` keeps that date on the chart, with a few weeks before it, however
    long ago it was: what the price did after an analysis is how it is judged.
    ``warmup`` returns up to that many earlier bars as ``history`` for indicators.
    """
    canonical = normalize_symbol(symbol)
    frame = load_ohlcv(symbol, date.today().isoformat())
    start = len(frame) - limit
    if since is not None:
        before = int((frame["Date"] < pd.Timestamp(since)).sum())
        start = min(start, before - 40)
    start = max(0, start)

    def bars(rows: pd.DataFrame) -> list[dict[str, str | float]]:
        return [
            {
                "time": row.Date.strftime("%Y-%m-%d"),
                "open": float(row.Open),
                "high": float(row.High),
                "low": float(row.Low),
                "close": float(row.Close),
                "volume": float(row.Volume) if "Volume" in rows and pd.notna(row.Volume) else 0.0,
            }
            for row in rows.itertuples()
        ]

    candles = bars(frame.iloc[start:])
    if not candles:
        raise RuntimeError(f"No current market candles are available for {symbol}")
    history = bars(frame.iloc[max(0, start - warmup):start]) if warmup else []
    return MarketChartData(symbol=canonical, as_of=str(candles[-1]["time"]), candles=candles,
                           history=history)


def search_symbols(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Instruments matching a symbol or name; raises SymbolLookupUnavailable when Yahoo cannot be asked."""
    try:
        return symbol_lookup.search(query, limit)
    except symbol_lookup.LookupUnavailable as exc:
        raise SymbolLookupUnavailable(str(exc)) from None


def resolve_symbol(symbol: str, asset_type: str | None = None) -> dict[str, Any] | None:
    """The instrument ``symbol`` names with its last close, None when Yahoo has no prices for it."""
    try:
        return symbol_lookup.resolve(symbol, asset_type)
    except symbol_lookup.LookupUnavailable as exc:
        raise SymbolLookupUnavailable(str(exc)) from None


class SymbolLookupUnavailable(RuntimeError):
    """Yahoo could not be asked; whether the symbol exists is unknown."""


def daily_closes(symbol: str) -> list[tuple[str, float]]:
    """Every daily close the price path has for ``symbol`` up to today, oldest first."""
    frame = load_ohlcv(symbol, date.today().isoformat(), fill_gaps=False)
    frame = frame.dropna(subset=["Close"])
    return [(row.Date.strftime("%Y-%m-%d"), float(row.Close)) for row in frame.itertuples()]


def benchmark_for(ticker: str) -> str:
    """The regional index a decision on ``ticker`` is measured against (SPY, ^AXJO, ...)."""
    return resolve_benchmark(ticker, DEFAULT_CONFIG)


def load_price_structure(symbol: str, trade_date: date) -> dict[str, Any]:
    """Weekly and monthly bars to today, and the structure read at the analysis date and now.

    The read at the analysis date is the one the market analyst's
    ``get_price_structure`` gave the run (same rules, same bars); the read now
    is where the price stands today, for acting on the run later.
    """
    frame = load_ohlcv(symbol, date.today().isoformat(), fill_gaps=False)
    analysis = price_structure.read_structure(frame, trade_date.isoformat())
    latest = price_structure.read_structure(frame)
    if analysis is not None and latest is not None and latest["as_of"] == analysis["as_of"]:
        latest = None
    return {"frames": price_structure.chart_bars(frame), "analysis": analysis, "latest": latest,
            "stances": dict(price_structure.STANCES)}


DATA_OUTCOMES = ("ok", "empty", "withheld", "unavailable", "error")


def data_outcome(output: Any) -> str:
    """What a data tool's answer was: data, none found, withheld, unavailable, or an error.

    Upstream answers in text: a vendor that failed returns a ``DATA_UNAVAILABLE``
    or ``<... unavailable ...>`` placeholder, a past run is told live-only data is
    "withheld for" its date, and a tool error comes back as "Error: ...".
    """
    text = str(getattr(output, "content", output) or "").lstrip()
    head = text[:400]
    if not text:
        return "empty"
    if head.startswith(("DATA_UNAVAILABLE", "NO_DATA_AVAILABLE")) or (
        head.startswith("<") and " unavailable " in head
    ):
        return "unavailable"
    if "withheld for" in head.lower():
        return "withheld"
    if head.startswith(("Error", "start_date", "Indicator ")) or "is not supported" in head:
        return "error"
    # A tool asked about the wrong kind of instrument (statements for a fund,
    # SEC filings for an ASX listing) answered correctly that there is nothing.
    if head.startswith(("No headlines", "No news found", "No market headlines", "No global news",
                        "No analyst coverage", "No insider transactions", "No SEC filings",
                        "NOT_A_FUND", "NOT_CRYPTO")):
        return "empty"
    return "ok"


class StatsCallbackHandler(BaseCallbackHandler):
    """Thread-safe equivalent of the upstream CLI stats callback.

    It also tallies what each data tool returned, so a run that decided without
    its news or fundamentals says so instead of reading like a full analysis.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.llm_calls = 0
        self.tool_calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        # Reported by plan-billed calls (Claude Code): the same tokens at API prices.
        self.api_equivalent_usd = 0.0
        self._open_tools: dict[Any, str] = {}
        self.data: dict[str, dict[str, int]] = {}

    def on_llm_start(self, serialized, prompts, **kwargs) -> None:
        with self._lock:
            self.llm_calls += 1

    def on_chat_model_start(self, serialized, messages, **kwargs) -> None:
        with self._lock:
            self.llm_calls += 1

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:
        try:
            generation = response.generations[0][0]
        except (IndexError, TypeError):
            return
        message = getattr(generation, "message", None)
        usage = getattr(message, "usage_metadata", None) if isinstance(message, AIMessage) else None
        metadata = getattr(message, "response_metadata", None) or {}
        notional = metadata.get("api_equivalent_cost_usd")
        with self._lock:
            if usage:
                self.tokens_in += int(usage.get("input_tokens", 0))
                self.tokens_out += int(usage.get("output_tokens", 0))
            if isinstance(notional, (int, float)):
                self.api_equivalent_usd += float(notional)

    def on_tool_start(self, serialized, input_str, **kwargs) -> None:
        name = (serialized or {}).get("name") or kwargs.get("name") or "tool"
        with self._lock:
            self.tool_calls += 1
            self._open_tools[kwargs.get("run_id")] = name

    def on_tool_end(self, output, **kwargs) -> None:
        self._tally(kwargs.get("run_id"), data_outcome(output))

    def on_tool_error(self, error, **kwargs) -> None:
        self._tally(kwargs.get("run_id"), "error")

    def _tally(self, run_id: Any, outcome: str) -> None:
        with self._lock:
            name = self._open_tools.pop(run_id, None)
            if name is not None:
                counts = self.data.setdefault(name, dict.fromkeys(DATA_OUTCOMES, 0))
                counts[outcome] += 1

    def record_source(self, source: str, outcome: str) -> None:
        """Tally a source an agent fetched itself, outside any tool call.

        The sentiment analyst reads its social sources before the model runs, so
        no callback sees them; they report here through ``dataflows.coverage``.
        """
        if outcome in DATA_OUTCOMES:
            with self._lock:
                self.data.setdefault(f"social:{source}", dict.fromkeys(DATA_OUTCOMES, 0))[outcome] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "llm_calls": self.llm_calls,
                "tool_calls": self.tool_calls,
                "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out,
                "api_equivalent_usd": round(self.api_equivalent_usd, 6),
                "data": {name: dict(counts) for name, counts in self.data.items()},
            }


def upstream_catalog() -> dict[str, Any]:
    """Return upstream provider/model metadata without leaking key values."""
    providers = {}
    google_flash_lite = None
    custom_only = {
        "quick": [("Custom model ID", "custom")],
        "deep": [("Custom model ID", "custom")],
    }
    for provider in sorted(set(MODEL_OPTIONS) | set(PROVIDER_API_KEY_ENV)):
        modes = MODEL_OPTIONS.get(provider, custom_only)
        quick_options = list(modes["quick"])
        deep_options = list(modes["deep"])
        # Gemini Flash Lite is a valid upstream-known model and is useful as a
        # low-cost synthesis default even though the CLI catalogs it under the
        # quick-model column only.
        if provider == "google":
            flash_lite = next(
                (option for option in quick_options if "flash-lite" in option[1]), None
            )
            if flash_lite and flash_lite not in deep_options:
                deep_options.insert(0, flash_lite)
            google_flash_lite = flash_lite[1] if flash_lite else quick_options[0][1]
        def model_option(option: tuple[str, str], provider_name: str = provider) -> dict[str, Any]:
            label, value = option
            reasoning = _reasoning_control(provider_name, value)
            return {
                "label": label,
                "value": value,
                "reasoning_levels": reasoning["levels"] if reasoning else [],
                "default_reasoning_level": reasoning["default"] if reasoning else None,
            }

        provider_reasoning = _reasoning_control(provider, "custom")
        providers[provider] = {
            "key_env": PROVIDER_API_KEY_ENV.get(provider),
            "quick": [model_option(option) for option in quick_options],
            "deep": [model_option(option) for option in deep_options],
            "reasoning": provider_reasoning,
        }
    return {
        "providers": providers,
        "output_languages": [
            {"label": label, "value": value}
            for label, value in OUTPUT_LANGUAGE_OPTIONS
        ],
        "defaults": {
            "llm_provider": "google",
            "deep_think_llm": google_flash_lite,
            "quick_think_llm": google_flash_lite,
            "temperature": DEFAULT_CONFIG.get("temperature"),
            "max_debate_rounds": DEFAULT_CONFIG["max_debate_rounds"],
            "max_risk_discuss_rounds": DEFAULT_CONFIG["max_risk_discuss_rounds"],
            "checkpoint_enabled": True,
            "output_language": DEFAULT_CONFIG["output_language"],
            "google_thinking_level": DEFAULT_CONFIG.get("google_thinking_level"),
            "openai_reasoning_effort": DEFAULT_CONFIG.get("openai_reasoning_effort"),
            "anthropic_effort": DEFAULT_CONFIG.get("anthropic_effort"),
        },
        "vendors": copy.deepcopy(DEFAULT_CONFIG.get("data_vendors", {})),
    }


def _jsonable(value: Any) -> dict[str, Any] | None:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        try:
            json.dumps(value)
        except (TypeError, ValueError):
            return None
        return value
    return None


# UI section -> (state container, key), in pipeline order. Since v0.5.2 each
# decision has one name in the state: the Research Manager's is
# ``investment_plan`` and the Portfolio Manager's ``final_trade_decision``; the
# debate states no longer carry a ``judge_decision`` copy.
_SECTION_SOURCES: tuple[tuple[str, str | None, str], ...] = (
    ("market_report", None, "market_report"),
    ("sentiment_report", None, "sentiment_report"),
    ("news_report", None, "news_report"),
    ("fundamentals_report", None, "fundamentals_report"),
    ("bull", "investment_debate_state", "bull_history"),
    ("bear", "investment_debate_state", "bear_history"),
    ("research_manager", None, "investment_plan"),
    ("trader", None, "trader_investment_plan"),
    ("risk_aggressive", "risk_debate_state", "aggressive_history"),
    ("risk_conservative", "risk_debate_state", "conservative_history"),
    ("risk_neutral", "risk_debate_state", "neutral_history"),
    ("portfolio_manager", None, "final_trade_decision"),
)


def _extract_section_events(state: dict[str, Any]) -> list[SectionEvent]:
    """Map accumulated LangGraph state to UI sections.

    Upstream renders typed decisions back to markdown before placing them in
    state. We intentionally do not regex those documents. If an upstream
    release exposes its Pydantic value alongside the rendered text, this helper
    will persist it through the conventional ``*_structured`` keys.
    """
    events: list[SectionEvent] = []
    for section_key, container, key in _SECTION_SOURCES:
        source = (state.get(container) or {}) if container else state
        content = source.get(key)
        if content:
            structured = _jsonable(content) or _jsonable(source.get(f"{key}_structured"))
            events.append(SectionEvent(section_key, str(content), structured))
    return events


def _build_config(
    config_overrides: dict[str, Any],
    results_dir: Path,
    memory_log_path: Path | None = None,
) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    # DEFAULT_CONFIG was built at import; a Finnhub key saved in Settings since
    # then joins the news chain from the next run.
    config["data_vendors"]["news_data"] = news_vendor_chain()
    # A backtest cell (it brings its sweep's memory log) stays strictly
    # point-in-time; an analysis launched by hand may be dated a few days back
    # and still read today's snapshots.
    config["live_data_grace_days"] = 0 if memory_log_path is not None else LIVE_DATA_GRACE_DAYS
    allowed = {
        "llm_provider",
        "deep_think_llm",
        "quick_think_llm",
        "temperature",
        "max_debate_rounds",
        "max_risk_discuss_rounds",
        "checkpoint_enabled",
        "output_language",
        "benchmark_ticker",
        "data_vendors",
        "google_thinking_level",
        "openai_reasoning_effort",
        "anthropic_effort",
    }
    # Optional request fields arrive as None when omitted. Never replace a
    # populated upstream default (notably data_vendors) with that sentinel.
    config.update(
        {
            key: value
            for key, value in config_overrides.items()
            if key in allowed and value is not None
        }
    )
    # Upstream writes each run's JSON state log under results_dir; the report
    # tree itself goes to the run's own report directory.
    config["results_dir"] = str(results_dir)
    if memory_log_path is not None:
        config["memory_log_path"] = str(memory_log_path)
        # A sweep has its own memory log, so its cells can be scored over the
        # horizon of the strategy they were decided for rather than upstream's
        # five sessions. The live log stays at five: it holds every strategy.
        sessions = strategy_sessions(config_overrides.get("strategy"))
        if sessions:
            config["holding_period_days"] = sessions
    config["llm_timeout"] = LLM_REQUEST_TIMEOUT_SECONDS
    config["llm_max_retries"] = LLM_MAX_RETRIES
    return config


# --- the caller's book --------------------------------------------------------------


class PricedPosition(Position):
    currency: str | None = Field(default=None, description="Currency of the average price, e.g. USD or AUD")


class ConsolePosition(PricedPosition):
    account: str | None = Field(default=None, description="Where it is held, e.g. IBKR or Betashares")


class CashBalance(BaseModel):
    """Cash in one account, in that account's currency."""

    account: str | None = None
    amount: float
    currency: str | None = None
    # Units of the book's currency per unit of this one, when the two differ.
    rate: float | None = None


class _PricedBook(PortfolioContext):
    """The book as saved before accounts: what such a book's fingerprint is taken over."""

    positions: list[PricedPosition] = Field(default_factory=list)


class ConsolePortfolio(PortfolioContext):
    """Upstream's book, with each position's price currency and account, and cash per account.

    A mixed book (US shares bought in USD, ASX shares in AUD, cash in AUD) would
    otherwise reach the agents as bare prices beside one currency label, and cash
    spread over brokers as one sum without its parts. Upstream only calls
    ``render`` and ``fingerprint`` on the book, so this subclass changes what the
    agents read without touching upstream; a book without these extras renders
    and fingerprints exactly as it did before them.
    """

    positions: list[ConsolePosition] = Field(default_factory=list)
    cash_balances: list[CashBalance] = Field(default_factory=list)
    # What a run adds for its own ticker; private, so the fingerprint (and with
    # it a run's resume) is the book's alone.
    _mark: float | None = PrivateAttr(default=None)
    _strategy: str | None = PrivateAttr(default=None)
    _allow_short: bool = PrivateAttr(default=False)
    _for_run: bool = PrivateAttr(default=False)

    def for_run(self, mark: float | None, strategy: str | None, allow_short: bool) -> ConsolePortfolio:
        """This book with the analysis-date close and the caller's strategy, for one run's block.

        Without it the block is the one runs read before strategies, so an older
        run's page still shows what its agents saw.
        """
        self._mark, self._strategy, self._allow_short, self._for_run = mark, strategy, allow_short, True
        return self

    def render(self, ticker: str) -> str:
        return self._render_book(ticker) + (self._render_actions(ticker) if self._for_run else "")

    def _render_actions(self, ticker: str) -> str:
        """What the caller can do with this instrument: the position's worth, its weight, the moves open to them.

        Upstream's block lists units and an average price. Without the price
        they were bought against the current one, the agents cannot tell a
        winner to protect from a loser to cut; without the position's share of
        the book, they cannot tell a starter position from a concentrated one;
        and with no word on shorting, a name the caller does not own was rated
        "Underweight: reduce exposure", which is not an action anyone can take.
        """
        held = self.positions_in(ticker)
        units = sum(p.quantity for p in held)
        mark = self._mark
        lines: list[str] = []
        if units > 0 and mark:
            quote = next((p.currency for p in held if p.currency), None)
            cost = sum(p.quantity * p.average_price for p in held if p.average_price is not None)
            costed = sum(p.quantity for p in held if p.average_price is not None)
            value = units * mark
            text = f"- At the analysis-date close of {mark:,.4g} the position is worth about {value:,.0f}"
            text += f" {quote}" if quote else ""
            if costed and cost > 0:
                text += f", {(mark / (cost / costed) - 1) * 100:+.1f}% against its average price"
            lines.append(text + ".")
            book = self._book_at_cost(quote)
            if book:
                lines.append(f"- It is about {value / (book - cost + value) * 100:.0f}% of the book "
                             f"(other positions at cost, cash included, in {quote}).")
        if units > 0:
            lines.append(f"- Executable now: add, hold, trim or sell the {units:,.4g} units held"
                         + ("." if not self._allow_short else ", or go short."))
        elif units == 0:
            if self._allow_short:
                lines.append(f"- Executable now: buy {normalize_symbol(ticker)}, wait for a price, stay out, "
                             "or sell it short.")
            else:
                lines.append(
                    f"- Executable now: buy {normalize_symbol(ticker)} (now, or at a stated price or breakout) "
                    "or stay out. The caller trades long only, so with no position Underweight and Sell "
                    "both mean do not buy: say Avoid, not reduce.")
        spec = STRATEGIES.get(self._strategy or "")
        if spec:
            lines.append(f"- Strategy: {spec['label']}, held {spec['holding']}.")
        return ("\n" + "\n".join(lines)) if lines else ""

    def _book_at_cost(self, currency: str | None) -> float | None:
        """The book's total at cost in ``currency``, or None when a part of it is in another currency."""
        if not currency:
            return None
        total = 0.0
        for position in self.positions:
            if position.average_price is None or (position.currency or self.currency) != currency:
                return None
            total += position.quantity * position.average_price
        balances = self.cash_balances or ([CashBalance(amount=self.cash, currency=self.currency)]
                                          if self.cash is not None else [])
        for balance in balances:
            if (balance.currency or self.currency) == currency:
                total += balance.amount
            elif balance.rate and self.currency == currency:
                total += balance.amount * balance.rate
            else:
                return None
        return total if total > 0 else None

    def _render_book(self, ticker: str) -> str:
        lines = super().render(ticker).split("\n")
        # Upstream writes one "Current position" line per holding of the instrument
        # (several when a broker lists it under more than one spelling), in this order.
        rows = [i for i, line in enumerate(lines) if line.startswith("- Current position in ")]
        notes: list[str] = []
        for row, held in zip(rows, self.positions_in(ticker), strict=False):
            if held.currency and held.average_price is not None:
                price = f", average price {held.average_price:,.2f}"
                lines[row] = lines[row].replace(price, f"{price} {held.currency}", 1)
                note = f"- The average price is in {held.currency}; cash is in {self.currency}."
                if self.currency and held.currency != self.currency and note not in notes:
                    notes.append(note)
            if held.account:
                lines[row] += f", held at {held.account}"
        if len(self.cash_balances) > 1 or any(b.currency and b.currency != self.currency for b in self.cash_balances):
            parts = []
            for balance in self.cash_balances:
                amount = f"{balance.amount:,.2f} {balance.currency or self.currency or ''}".strip()
                if balance.rate and balance.currency != self.currency:
                    amount += f" (about {balance.amount * balance.rate:,.2f} {self.currency})"
                parts.append(f"{balance.account or 'unnamed account'} {amount}")
            cash = next((i for i, line in enumerate(lines) if line.startswith("- Cash available:")), len(lines) - 1)
            lines.insert(cash + 1, "- Cash by account: " + "; ".join(parts))
        return "\n".join(lines + notes)

    def fingerprint(self) -> str:
        if self.cash_balances or any(p.account for p in self.positions):
            return super().fingerprint()
        # Unchanged for a book saved before accounts (or before position currencies), so its runs resume.
        book = self.model_dump(exclude={"cash_balances": True, "positions": {"__all__": {"account"}}})
        if any(p.currency for p in self.positions):
            return _PricedBook.model_validate(book).fingerprint()
        return PortfolioContext.model_validate(
            self.model_dump(exclude={"cash_balances": True, "positions": {"__all__": {"currency", "account"}}})
        ).fingerprint()


def normalize_portfolio(data: dict[str, Any]) -> dict[str, Any]:
    """The book as upstream reads it; raises ValueError naming what is wrong."""
    try:
        book = ConsolePortfolio.model_validate(data).model_dump(mode="json")
    except ValidationError as exc:
        raise ValueError(str(exc)) from None
    # A book without accounts keeps the shape it had before them.
    if not book["cash_balances"]:
        del book["cash_balances"]
    for position in book["positions"]:
        if position.get("account") is None:
            position.pop("account", None)
    return book


def _portfolio(snapshot: dict[str, Any] | None) -> PortfolioContext | None:
    # None is "no portfolio context", which upstream keeps distinct from a flat
    # book (a snapshot whose positions list is empty).
    return None if snapshot is None else ConsolePortfolio.model_validate(snapshot)


def portfolio_context(snapshot: dict[str, Any] | None, ticker: str, strategy: str | None = None,
                      allow_short: bool = False, mark: float | None = None) -> str | None:
    """The portfolio block the trader, risk analysts and portfolio manager read."""
    book = _portfolio(snapshot)
    if book is None:
        return None
    if isinstance(book, ConsolePortfolio) and (strategy or allow_short or mark):
        book.for_run(mark, strategy, allow_short)
    return book.render(ticker)


def _close_on(ticker: str, trade_date: str) -> float | None:
    """The last close on or before ``trade_date``, or None when prices cannot be had."""
    try:
        frame = load_ohlcv(ticker, trade_date)
        closes = frame[frame["Date"] <= pd.Timestamp(trade_date)]["Close"]
        return float(closes.iloc[-1]) if len(closes) else None
    except Exception as exc:  # noqa: BLE001 - the mark adds to the block; it never stops a run
        logger.info("No analysis-date close for %s: %s", ticker, exc)
        return None


def book_position(snapshot: dict[str, Any] | None, ticker: str) -> dict[str, Any] | None:
    """The cash and the units of ``ticker`` in a run's book, to put amounts on its plan.

    Units are summed over every spelling the broker lists the instrument under.
    """
    book = _portfolio(snapshot)
    if book is None:
        return None
    held = book.positions_in(ticker)
    return {"cash": book.cash, "currency": book.currency, "units": sum(p.quantity for p in held)}


# --- one analysis -------------------------------------------------------------------


def run_streaming_analysis(
    *,
    run_id: str,
    ticker: str,
    trade_date: str,
    asset_type: str,
    selected_analysts: list[str],
    config_overrides: dict[str, Any],
    report_dir: Path,
    on_section: Callable[[SectionEvent, dict[str, Any]], None],
    on_status: Callable[[str, dict[str, Any]], None],
    portfolio: dict[str, Any] | None = None,
    results_dir: Path | None = None,
    memory_log_path: Path | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> AdapterResult:
    """Execute TradingAgents with accumulated-state streaming and safe fallback.

    ``portfolio`` is the saved book the decision agents work against (None for
    none). A backtest cell passes its sweep's ``results_dir`` and
    ``memory_log_path``. ``should_stop`` is polled between graph steps; when it
    returns True the run raises ``RunStopped``, keeping any checkpoint.
    """
    report_dir.mkdir(parents=True, exist_ok=True)
    config = _build_config(config_overrides, results_dir or RESULTS_DIR, memory_log_path)
    strategy = config_overrides.get("strategy")
    allow_short = bool(config_overrides.get("allow_short"))
    strategy_note = render_strategy(strategy, allow_short)
    book = _portfolio(portfolio)
    if isinstance(book, ConsolePortfolio):
        book.for_run(_close_on(ticker, trade_date), strategy, allow_short)
        # The block exactly as the decision agents read it, for the run's page.
        on_status("book_context", {"text": book.render(ticker)})
    stats = StatsCallbackHandler()
    seen: dict[str, tuple[str, dict[str, Any] | None]] = {}
    graph: ConsoleTradingAgentsGraph | None = None
    checkpoint_started = False

    def emit_changed(state: dict[str, Any]) -> None:
        for event in _extract_section_events(state):
            signature = (event.content_md, event.structured_json)
            if seen.get(event.section_key) != signature:
                seen[event.section_key] = signature
                on_section(event, stats.snapshot())

    def check_stop() -> None:
        if should_stop is not None and should_stop():
            raise RunStopped()

    try:
        check_stop()
        graph = ConsoleTradingAgentsGraph(
            selected_analysts=selected_analysts,
            debug=False,
            config=config,
            callbacks=[stats],
        )
        graph.strategy_note = strategy_note
        init_state = graph.create_run_state(ticker, trade_date, asset_type, book)
        args = graph.propagator.get_graph_args(callbacks=[stats])
        checkpoint_tid = graph.begin_checkpoint(ticker, trade_date, asset_type, book)
        checkpoint_started = True
        if checkpoint_tid is not None:
            args.setdefault("config", {}).setdefault("configurable", {})["thread_id"] = checkpoint_tid

        # stream_run yields whole top-level states and, as each parallel analyst
        # files its report, that analyst's report alone. Merge them as the CLI
        # does so a report appears the moment its analyst finishes.
        final_state: dict[str, Any] = {}
        # The stream copies this context as it starts, so the sources the
        # sentiment analyst fetches itself are tallied with the tool calls.
        with data_coverage.recording(stats.record_source):
            for _messages, chunk in graph.stream_run(graph.checkpoint_input(init_state), **args):
                check_stop()
                if chunk is None:
                    continue
                final_state.update(chunk)
                emit_changed(final_state)
        if not final_state.get("final_trade_decision"):
            raise RuntimeError("TradingAgents completed without returning a final decision")

        # record_decision writes the state log as well as the memory log entry.
        graph.record_decision(ticker, trade_date, final_state)
        graph.clear_checkpoint_on_success(ticker, trade_date, asset_type, book)
        decision = run_rating(final_state)
        report_path = graph.save_reports(final_state, ticker, save_path=report_dir)
        return AdapterResult(final_state, decision, stats.snapshot(), report_path)
    except Exception as streaming_error:
        # Once real graph output exists, this is an execution/provider failure,
        # not a streaming-interface incompatibility. Re-running from scratch
        # would duplicate calls and can hang a second time; let the orchestrator
        # surface a resumable failure instead.
        compatibility_error = isinstance(
            streaming_error, (AttributeError, NotImplementedError, TypeError)
        )
        if seen or not compatibility_error:
            raise
        logger.exception("Streaming adapter failed for run %s; falling back to propagate", run_id)
        on_status(
            "streaming_degraded",
            {
                "message": "Granular progress is temporarily unavailable; the run continues in compatibility mode.",
                "adapter_error": type(streaming_error).__name__,
            },
        )
        if graph is not None and checkpoint_started:
            graph.end_checkpoint()
            checkpoint_started = False
        fallback = ConsoleTradingAgentsGraph(
            selected_analysts=selected_analysts,
            debug=False,
            config=config,
            callbacks=[stats],
        )
        fallback.strategy_note = strategy_note
        with data_coverage.recording(stats.record_source):
            final_state, decision = fallback.propagate(
                ticker, trade_date, asset_type=asset_type, portfolio=book
            )
        emit_changed(final_state)
        report_path = fallback.save_reports(final_state, ticker, save_path=report_dir)
        return AdapterResult(final_state, decision, stats.snapshot(), report_path, degraded_streaming=True)
    finally:
        if graph is not None and checkpoint_started:
            graph.end_checkpoint()


# --- plan-billed providers ----------------------------------------------------------


def _masked_account(email: str | None) -> str | None:
    if not email or "@" not in email:
        return email
    name, _, domain = email.partition("@")
    return f"{name[:1]}•••@{domain}"


def claude_plan_status(fresh: bool = False) -> dict[str, Any]:
    """Whether Claude Code on this machine can run analyses on a Claude plan.

    The console never sees the plan credential: it asks Claude Code. A plan
    token in ``CLAUDE_CODE_OAUTH_TOKEN`` (from ``claude setup-token``, for a
    container) counts as signed in, as it does for the provider itself.
    """
    login = "tradingagents login claude"
    try:
        cli = claude_code.find_cli()
    except claude_code.ClaudeCodeError as exc:
        return {"ready": False, "installed": False, "message": str(exc), "login_command": login}
    version = claude_code.cli_version(cli)
    base = {
        "installed": True,
        "cli_path": cli,
        "version": ".".join(str(part) for part in version) if version else None,
        "login_command": login,
        "token_env": claude_code.TOKEN_ENV,
    }
    try:
        claude_code.ensure_supported(cli)
    except claude_code.ClaudeCodeError as exc:
        return {**base, "ready": False, "message": str(exc)}
    token = bool(os.environ.get(claude_code.TOKEN_ENV))
    status = claude_code.auth_status(cli, fresh=fresh)
    signed_in = claude_code.on_plan(status)
    if signed_in:
        message = f"Signed in to a Claude {str(status.get('subscriptionType') or '').title()} plan".replace("  ", " ")
    elif token:
        message = f"Using the plan token in {claude_code.TOKEN_ENV}"
    elif status.get("loggedIn"):
        message = "Claude Code is signed in to Anthropic API billing, not a Claude plan."
    else:
        message = "Claude Code is not signed in to a Claude plan."
    return {
        **base,
        "ready": signed_in or token,
        "signed_in": signed_in,
        "token": token,
        "account": _masked_account(status.get("email")),
        "plan": status.get("subscriptionType"),
        "message": message,
    }


class PlanSignInError(RuntimeError):
    """A sign-in to a plan that could not be started or finished; the message says why."""


def claude_sign_in_start() -> dict[str, Any]:
    """Start Claude Code's own login here and return the claude.com link to approve it at.

    For a backend without a browser (a container): the person opens the link in
    theirs and pastes back the code claude.com shows. Claude Code keeps the
    sign-in in its config directory and refreshes it; the console relays the
    one-time code only.
    """
    try:
        url = claude_code.start_browser_sign_in()
    except claude_code.ClaudeCodeError as exc:
        raise PlanSignInError(str(exc)) from None
    return {"url": url, "expires_in": int(claude_code.LOGIN_WINDOW)}


def claude_sign_in_finish(code: str) -> dict[str, Any]:
    """Pass the code claude.com showed to the waiting login; returns the plan status."""
    try:
        claude_code.finish_browser_sign_in(code)
    except claude_code.ClaudeCodeError as exc:
        raise PlanSignInError(str(exc)) from None
    return claude_plan_status(fresh=True)


def claude_sign_in_cancel() -> None:
    claude_code.cancel_browser_sign_in()


def chatgpt_plan_status() -> dict[str, Any]:
    """Whether this machine is signed in to a ChatGPT plan (``tradingagents login chatgpt``)."""
    from tradingagents.llm_clients import chatgpt_auth

    email = chatgpt_auth.signed_in_as()
    return {
        "ready": email is not None,
        "installed": True,
        "account": _masked_account(email),
        "login_command": "tradingagents login chatgpt",
        "message": "Signed in to a ChatGPT plan" if email else "Not signed in to a ChatGPT plan.",
    }


# --- backtests ----------------------------------------------------------------------


def backtest_dates(start_date: str, end_date: str, every_n_days: int) -> list[str]:
    """The analysis dates of a grid, exactly as upstream's backtest builds them."""
    return iter_grid(start_date, end_date, every_n_days)


def backtest_benchmark(ticker: str, config_overrides: dict[str, Any]) -> str:
    """The index a ticker's alpha is measured against."""
    return resolve_benchmark(ticker, _build_config(config_overrides, RESULTS_DIR))


def _percent(text: str | None) -> float | None:
    """A memory-log percentage ("+1.2%") as a fraction, or None when there is none."""
    value = (text or "").strip().rstrip("%")
    try:
        return float(value) / 100
    except ValueError:
        return None


def _days(text: str | None) -> int | None:
    value = (text or "").strip().rstrip("d")
    return int(value) if value.isdigit() else None


def backtest_outcomes(memory_log_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Each logged decision of a sweep, keyed by (ticker, date): its rating and, once settled, outcome."""
    if not memory_log_path.is_file():
        return {}
    outcomes = {}
    for entry in TradingMemoryLog({"memory_log_path": str(memory_log_path)}).load_entries():
        outcomes[(entry["ticker"], entry["date"])] = {
            "rating": entry["rating"],
            "pending": bool(entry["pending"]),
            "raw_return": _percent(entry.get("raw")),
            "alpha_return": _percent(entry.get("alpha")),
            "holding_days": _days(entry.get("holding")),
            "resolved_date": entry.get("resolved"),
            "reflection": entry.get("reflection") or None,
        }
    return outcomes


def backtest_scores(memory_log_path: Path) -> dict[str, Any] | None:
    """Upstream's score of a sweep's settled decisions, grouped by rating."""
    if not memory_log_path.is_file():
        return None
    summary = summarize_backtest(memory_log_path)
    return {
        "resolved": summary.resolved,
        "pending": summary.pending,
        "unscored": summary.unscored,
        "holding": summary.holding,
        "by_rating": {
            rating: {"count": score.count, "hit_rate": score.hit_rate, "mean_alpha": score.mean_alpha}
            for rating, score in summary.by_rating.items()
        },
        "text": summary.render(),
    }


def settle_backtest(
    *,
    selected_analysts: list[str],
    config_overrides: dict[str, Any],
    results_dir: Path,
    memory_log_path: Path,
    tickers: list[str],
) -> dict[str, Any]:
    """Settle every decision of a sweep whose holding window has traded.

    A run settles the log's due decisions while its analysts work, so a
    ticker's last cell stays pending until this pass, as in upstream's
    ``run_backtest``. Each settlement asks the quick model for a reflection.
    """
    config = _build_config(config_overrides, results_dir, memory_log_path)
    stats = StatsCallbackHandler()
    graph = ConsoleTradingAgentsGraph(
        selected_analysts=selected_analysts, debug=False, config=config, callbacks=[stats]
    )
    settled: list[tuple[str, str]] = []
    failed: list[tuple[str, str, str]] = []
    for ticker in tickers:
        try:
            done = graph.settle_pending(ticker)
        except Exception as exc:  # reflection calls a provider; one ticker's failure is not the sweep's
            logger.warning("Settling %s failed: %s", ticker, exc)
            failed.append((ticker, "", str(exc)))
            continue
        settled.extend(done.settled)
        failed.extend(done.failed)
    return {"settled": settled, "failed": failed, "usage": stats.snapshot()}


# What each rating claims will happen, as upstream's backtest scores it: Hold
# claims no direction, so no outcome proves it right or wrong.
RATING_DIRECTION = {"Buy": 1, "Overweight": 1, "Hold": 0, "Underweight": -1, "Sell": -1}


def sweep_blocker(error_message: str | None) -> str | None:
    """Why every remaining backtest cell would fail the same way, or None.

    A reached plan limit, a refused sign-in or a missing Claude Code is not about
    one cell: the sweep stops instead of failing each cell in turn, and resumes
    once the cause is fixed.
    """
    text = error_message or ""
    if "usage limit is reached" in text:
        return "Your Claude plan's usage limit is reached. Resume this backtest once it resets."
    if claude_code.LOGIN_HINT in text:
        return "Claude Code is not signed in to a Claude plan. Run `tradingagents login claude`, then resume."
    if claude_code.INSTALL_HINT in text:
        return "Claude Code was not found on the backend's machine. Install it, then resume."
    return None


# --- the screener and the data-source check -----------------------------------------


def screen_catalog() -> dict[str, Any]:
    """The universes and horizons a screen can be run for."""
    return {
        "universes": [
            {"id": u.id, "label": u.label, "market": u.market, "kind": u.kind, "description": u.description,
             "benchmark": u.benchmark}
            for u in SCREEN_UNIVERSES.values()
        ],
        "horizons": [
            {"id": key, "label": spec["label"], "holding": spec["holding"], "weights": spec["weights"]}
            for key, spec in SCREEN_HORIZONS.items()
        ],
        "research_max": SCREEN_RESEARCH_MAX,
    }


def run_market_screen(
    *,
    universe: str,
    horizon: str,
    tickers: list[str] | None,
    top: int,
    as_of: str | None,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Rank a universe for a horizon; no model is called."""
    return _jsonable_tree(run_screen(universe, horizon, tickers=tickers, top=top, as_of=as_of, progress=progress))


def research_screen(
    *,
    result: dict[str, Any],
    config_overrides: dict[str, Any],
    count: int,
    progress: Callable[[str, int, int], None] | None = None,
    holdings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Have the deep model triage a screen's shortlist: one call over gathered evidence."""
    config = _build_config(config_overrides, RESULTS_DIR)
    stats = StatsCallbackHandler()
    llm = _console_tier_client(config, "deep").get_llm()
    # The evidence packs read news and profiles through the data layer, which
    # takes its vendors and cache directory from the run's config.
    with run_config(config):
        answer = research_shortlist(result, llm, count=count, callbacks=[stats], progress=progress,
                                    holdings=holdings)
    usage = stats.snapshot()
    return {**answer, "model": config.get("deep_think_llm"), "provider": tier_provider(config, "deep"),
            "usage": {key: usage[key] for key in ("llm_calls", "tokens_in", "tokens_out", "api_equivalent_usd")}}


# --- the portfolio review --------------------------------------------------------------


def review_catalog() -> dict[str, Any]:
    """The risk profiles, horizons and benchmarks a portfolio review can be run with."""
    return {
        "risk_profiles": [{"id": key, **spec} for key, spec in RISK_PROFILES.items()],
        "strategies": [{"id": key, "label": spec["label"], "holding": spec["holding"]} for key, spec in STRATEGIES.items()],
        "benchmarks": [{"symbol": symbol, **spec} for symbol, spec in REVIEW_BENCHMARKS.items()],
    }


def review_portfolio(
    *,
    book: dict[str, Any],
    currency: str | None,
    strategy: str | None,
    risk_profile: str,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Price and measure the book: its health, risk and performance against benchmarks; no model is called."""
    with run_config(_build_config({}, RESULTS_DIR)):
        return _jsonable_tree(review_book(book, currency=currency, strategy=strategy, risk_profile=risk_profile,
                                          progress=progress))


def holdings_overview(book: dict[str, Any], currency: str | None = None, fresh: bool = False) -> dict[str, Any]:
    """The book priced in one currency: each position's sector and moves, per account and consolidated.

    ``fresh`` reads prices and rates from Yahoo again rather than from the last minutes' cache.
    """
    with run_config(_build_config({}, RESULTS_DIR)):
        return _jsonable_tree(book_overview(book, currency=currency, fresh=fresh))


def _rate_into(base: str) -> Callable[[str], float | None]:
    def rate(currency: str) -> float | None:
        if currency == base:
            return 1.0
        try:
            return float(load_current_market_chart(f"{currency}{base}=X", limit=5).candles[-1]["close"])
        except Exception as exc:  # noqa: BLE001 - without a rate the trade is shown in value only
            logger.info("No %s%s rate: %s", currency, base, exc)
            return None

    return rate


def advise_portfolio(
    *,
    analytics: dict[str, Any],
    config_overrides: dict[str, Any],
    analyses: dict[str, dict[str, Any]],
    screen: dict[str, Any] | None,
    allow_short: bool,
    notes: str | None,
    position_tier: str = "deep",
    progress: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Review every holding with a model, then plan the whole book: one call per holding and one for the plan."""
    config = _build_config(config_overrides, RESULTS_DIR)
    stats = StatsCallbackHandler()
    llm = _console_tier_client(config, "deep").get_llm()
    quick = position_tier == "quick" and config.get("quick_think_llm") not in (None, config.get("deep_think_llm"))
    position_llm = _console_tier_client(config, "quick").get_llm() if quick else llm
    # A plan's calls are Claude Code or Codex processes on the person's own limits: fewer at once.
    workers = 2 if tier_provider(config, "deep") in PLAN_PROVIDERS else 3
    with run_config(config):
        answer = advise_book(analytics, llm, position_llm=position_llm, analyses=analyses, screen=screen,
                             allow_short=allow_short, notes=notes, language=config.get("output_language"),
                             callbacks=[stats], progress=progress, workers=workers,
                             fx=_rate_into(analytics["currency"]))
    usage = stats.snapshot()
    return _jsonable_tree({
        **answer, "model": config.get("deep_think_llm"), "provider": tier_provider(config, "deep"),
        "position_model": config.get("quick_think_llm") if quick else config.get("deep_think_llm"),
        "usage": {key: usage[key] for key in ("llm_calls", "tokens_in", "tokens_out", "api_equivalent_usd")},
    })


def review_markdown(analytics: dict[str, Any], advice: dict[str, Any] | None) -> str:
    """The review as one Markdown document: the book's numbers, then the advice when there is one."""
    head = (f"# Portfolio review — {analytics['as_of']}\n\nReported in {analytics['currency']}; risk profile "
            f"{RISK_PROFILES[analytics['risk_profile']]['label'].lower()}.\n\n## The book's numbers\n\n"
            f"{review_brief(analytics)}\n")
    if not advice:
        return head
    body = advice.get("markdown") or ""
    # The advice starts with its own title.
    body = body.split("\n", 2)[2] if body.startswith("# ") and body.count("\n") >= 2 else body
    return f"{head}\n{body}"


def check_data_sources(ticker: str, as_of: str | None = None) -> dict[str, Any]:
    """Ask every data source for one ticker, as an analysis launched by hand would."""
    return data_health.check_sources(ticker, as_of, _build_config({}, RESULTS_DIR))


def data_source_keys() -> list[dict[str, Any]]:
    """The optional data keys, what each unlocks and whether it is set (never its value)."""
    return data_health.key_status()


def _jsonable_tree(value: Any) -> Any:
    """A result with only JSON types: numpy numbers and NaN do not survive a JSON column."""
    if isinstance(value, dict):
        return {str(key): _jsonable_tree(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable_tree(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)) or hasattr(value, "item"):
        number = value.item() if hasattr(value, "item") else value
        if isinstance(number, float) and (number != number or number in (float("inf"), float("-inf"))):
            return None
        return number
    return str(value)
