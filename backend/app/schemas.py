from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ANALYST_KEYS = {"market", "social", "news", "fundamentals"}


def _compact_symbol(value: str) -> str:
    value = value.strip().upper()
    if not value or any(char.isspace() for char in value):
        raise ValueError("ticker must be a compact exchange symbol")
    return value


class AnalysisSettings(BaseModel):
    """What produces a decision: the analyst desk, models and debate depth."""

    asset_type: Literal["stock", "crypto"] = "stock"
    selected_analysts: list[str] = Field(
        default_factory=lambda: ["market", "social", "news", "fundamentals"],
        min_length=1,
    )
    llm_provider: str
    deep_think_llm: str
    quick_think_llm: str
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_debate_rounds: int = Field(default=1, ge=1, le=10)
    max_risk_discuss_rounds: int = Field(default=1, ge=1, le=10)
    output_language: str = Field(default="English", min_length=2, max_length=40)
    google_thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    openai_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] | None = None
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    # Decide against the saved book (Holdings) instead of without portfolio context.
    use_portfolio: bool = False
    # The caller's horizon, which every agent reads; None for a run launched
    # before strategies (its agents chose a horizon themselves).
    strategy: Literal["swing", "position", "long_term"] | None = None
    # Long only unless the caller says they short: a bearish call on a name
    # they do not hold then reads "do not buy", not "reduce".
    allow_short: bool = False

    @field_validator("selected_analysts")
    @classmethod
    def validate_analysts(cls, value: list[str]) -> list[str]:
        unique = list(dict.fromkeys(value))
        unknown = set(unique) - ANALYST_KEYS
        if unknown:
            raise ValueError(f"unknown analysts: {', '.join(sorted(unknown))}")
        return unique


class RunCreate(AnalysisSettings):
    ticker: str = Field(min_length=1, max_length=32)
    trade_date: date
    checkpoint_enabled: bool = True
    benchmark_ticker: str | None = Field(default=None, max_length=32)
    data_vendors: dict[str, str] | None = None

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return _compact_symbol(value)


class RunCreated(BaseModel):
    run_id: str
    status: str
    estimated_cost_usd: float


class SectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    section_key: str
    content_md: str
    structured_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class DecisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rating: str | None
    action: str | None
    price_target: float | None
    time_horizon: str | None
    confidence: str | None
    entry_price: float | None
    stop_loss: float | None


class UsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    llm_calls: int
    tool_calls: int
    tokens_in: int
    tokens_out: int
    estimated_cost_usd: float
    api_equivalent_usd: float | None = None
    data_coverage: dict[str, dict[str, int]] | None = None


class NoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    note_text: str
    tags: list[str]
    starred: bool
    created_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sequence: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class SignalFactorOut(BaseModel):
    key: str
    label: str
    value: int
    reading: str
    weight: float


class SignalMoveOut(BaseModel):
    tone: Literal["positive", "neutral", "negative"]
    headline: str
    detail: str


class SignalOut(BaseModel):
    """The run's views on one gauge, and the move it means for the book (read from the reports, not stored)."""

    score: int
    zone: str
    rating_equivalent: str
    conviction: Literal["High", "Medium", "Low"]
    agree: int
    sided: int
    factors: list[SignalFactorOut]
    move: SignalMoveOut | None = None
    strategy: str | None = None
    # The final decision's stated holding period, as written.
    horizon: str | None = None


class RunSummary(BaseModel):
    id: str
    ticker: str
    trade_date: date
    asset_type: str
    selected_analysts: list[str]
    llm_provider: str
    deep_think_llm: str
    quick_think_llm: str
    temperature: float | None
    max_debate_rounds: int
    max_risk_discuss_rounds: int
    checkpoint_enabled: bool
    output_language: str
    estimated_cost_usd: float
    status: str
    error_message: str | None
    starred: bool
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    decision: DecisionOut | None = None
    usage: UsageOut | None = None
    used_portfolio: bool = False
    backtest_id: str | None = None
    signal: SignalOut | None = None
    strategy: str | None = None


class RunDetail(RunSummary):
    benchmark_ticker: str | None
    config_snapshot: dict[str, Any]
    sections: list[SectionOut]
    notes: list[NoteOut]
    events: list[EventOut]
    portfolio_snapshot: dict[str, Any] | None = None
    # The portfolio block exactly as the trader, risk analysts and portfolio
    # manager read it for this run's ticker.
    portfolio_context: str | None = None


class ChartCandleOut(BaseModel):
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None


class ChartPointOut(BaseModel):
    time: str
    value: float


class ChartCrossOut(BaseModel):
    time: str
    kind: Literal["golden", "death"]


class PriceLevelOut(BaseModel):
    """A support or resistance level clustered from swing pivots."""

    price: float
    touches: int
    last_date: str


class TechnicalSignalOut(BaseModel):
    name: str
    tone: Literal["bullish", "bearish", "neutral"]
    text: str


class TechnicalReadOut(BaseModel):
    """A rule-based read of one bar from it and the bars before it."""

    date: str
    close: float
    bias: Literal["bullish", "bearish", "neutral"]
    score: int
    signals: list[TechnicalSignalOut]
    notes: list[str] = Field(default_factory=list)
    supports: list[PriceLevelOut] = Field(default_factory=list)
    resistances: list[PriceLevelOut] = Field(default_factory=list)
    values: dict[str, float | None] = Field(default_factory=dict)


class ChartTechnicalsOut(BaseModel):
    series: dict[str, list[ChartPointOut]] = Field(default_factory=dict)
    crosses: list[ChartCrossOut] = Field(default_factory=list)
    analysis: TechnicalReadOut | None = None
    latest: TechnicalReadOut | None = None


class PlanTrancheOut(BaseModel):
    number: int
    side: Literal["buy", "sell"]
    price: float
    size_pct: float
    trigger: str = ""
    distance_pct: float
    reached: str | None = None
    # From the run's book: the cash a Buy commits, the units a Sell takes off.
    amount: float | None = None
    units: float | None = None


class PlanSummaryOut(BaseModel):
    """What the tranches add up to; percentages of available cash, or of the
    position's value at the analysis close for a plan that only sells."""

    basis: Literal["cash", "position"]
    committed_pct: float
    sold_pct: float
    remaining_pct: float | None = None
    average_entry: float | None = None
    stop: float | None = None
    protective_stop: bool = False
    risk_pct: float | None = None
    reward_pct: float | None = None
    reward_risk: float | None = None
    cash: float | None = None
    currency: str | None = None
    held_units: float | None = None


class PlanFillOut(BaseModel):
    number: int
    date: str


class PlanStopOut(BaseModel):
    date: str
    price: float


class PlanReplayOut(BaseModel):
    """The plan traded on the sessions since the analysis."""

    filled: list[PlanFillOut] = Field(default_factory=list)
    stopped: PlanStopOut | None = None
    result_pct: float
    all_at_close_pct: float
    open_pct: float
    latest_close: float
    sessions: int


class PositionPlanOut(BaseModel):
    source: str | None = None
    reference: float
    tranches: list[PlanTrancheOut] = Field(default_factory=list)
    summary: PlanSummaryOut | None = None
    replay: PlanReplayOut | None = None
    notes: list[str] = Field(default_factory=list)


class StructureZoneOut(BaseModel):
    """A support or resistance zone clustered from weekly and monthly swings."""

    low: float
    high: float
    mid: float
    kind: Literal["support", "resistance"]
    touches: int
    timeframes: list[str]
    last_date: str
    contains_price: bool
    distance_pct: float


class StructureRegionOut(BaseModel):
    low: float
    high: float
    why: str


class StructureLevelOut(BaseModel):
    price: float
    why: str


class StructurePlanOut(BaseModel):
    """Where to buy, take profit and give up, and what to do at the close."""

    stance: Literal["buy_zone", "wait_pullback", "wait_breakout", "hold", "take_profit", "avoid"]
    label: str
    text: str
    new_money: str
    holders: str
    buy_zone: StructureRegionOut | None = None
    targets: list[StructureRegionOut] = Field(default_factory=list)
    targets_projected: bool = False
    invalidation: StructureLevelOut | None = None
    trigger: StructureLevelOut | None = None


class TimeframeReadOut(BaseModel):
    lens: str
    unit: str
    bars: int
    trend: Literal["up", "down", "range"]
    trend_text: str
    structure_text: str | None = None
    sma_fast: float | None = None
    sma_slow: float | None = None
    rsi14: float | None = None
    atr: float
    averages: str
    plan: StructurePlanOut


class StructureReadOut(BaseModel):
    as_of: str
    close: float
    zones: list[StructureZoneOut] = Field(default_factory=list)
    timeframes: dict[str, TimeframeReadOut]
    range: dict[str, float | str]


class StructureFrameOut(BaseModel):
    """One timeframe's bars and averages, for drawing."""

    unit: str
    fast: int
    slow: int
    candles: list[ChartCandleOut]
    series: dict[str, list[ChartPointOut]] = Field(default_factory=dict)


class PriceStructureOut(BaseModel):
    frames: dict[str, StructureFrameOut] = Field(default_factory=dict)
    analysis: StructureReadOut | None = None
    latest: StructureReadOut | None = None
    stances: dict[str, str] = Field(default_factory=dict)


class StrategyLevelOut(BaseModel):
    kind: Literal["entry", "take_profit", "stop_loss"]
    price: float
    source: str
    # What the level means for this decision's side ("Sell / trim at" on an Underweight).
    label: str | None = None


class LevelTouchOut(BaseModel):
    kind: Literal["entry", "take_profit", "stop_loss"]
    label: str | None = None
    price: float
    date: str | None = None


class AnalysisOutcomeOut(BaseModel):
    """What the price did after the analysis date, from the chart's candles."""

    date: str
    close: float
    latest_date: str
    latest_close: float
    change_pct: float
    sessions: int
    high: float | None = None
    high_date: str | None = None
    low: float | None = None
    low_date: str | None = None
    touches: list[LevelTouchOut] = Field(default_factory=list)


class RunChartOut(BaseModel):
    symbol: str
    as_of: str
    current_price: float
    candles: list[ChartCandleOut]
    levels: list[StrategyLevelOut]
    analysis_date: str | None = None
    direction: Literal["long", "hold", "reduce"] | None = None
    notes: list[str] = Field(default_factory=list)
    outcome: AnalysisOutcomeOut | None = None
    technicals: ChartTechnicalsOut | None = None
    plan: PositionPlanOut | None = None
    structure: PriceStructureOut | None = None
    # The Portfolio Manager's "what to do at today's price", read for display.
    action_now: str | None = None


class RunPatch(BaseModel):
    starred: bool


class NoteCreate(BaseModel):
    note_text: str = Field(min_length=1, max_length=10_000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    starred: bool = False

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(tag.strip().lower() for tag in value if tag.strip()))


class WatchlistCreate(BaseModel):
    ticker: str = Field(min_length=1, max_length=32)
    notes: str = Field(default="", max_length=2_000)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return value.strip().upper()


class WatchlistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticker: str
    notes: str
    added_at: datetime


class SecretWrite(BaseModel):
    name: str
    value: str = Field(min_length=1, max_length=10_000)


class SignInCode(BaseModel):
    """The code claude.com shows once the person approves the sign-in."""

    code: str = Field(min_length=1, max_length=2_000)


class SecretMask(BaseModel):
    name: str
    configured: bool
    masked_value: str | None


class PreferencesWrite(BaseModel):
    selected_analysts: list[str] = Field(
        default_factory=lambda: ["market", "social", "news", "fundamentals"], min_length=1
    )
    llm_provider: str | None = None
    deep_think_llm: str | None = None
    quick_think_llm: str | None = None
    max_debate_rounds: int = Field(default=1, ge=1, le=10)
    max_risk_discuss_rounds: int = Field(default=1, ge=1, le=10)
    checkpoint_enabled: bool = True
    output_language: str = Field(default="English", min_length=2, max_length=40)
    google_thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    openai_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] | None = None
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    custom_models: dict[str, list[str]] = Field(default_factory=dict)

    @field_validator("selected_analysts")
    @classmethod
    def validate_preference_analysts(cls, value: list[str]) -> list[str]:
        unique = list(dict.fromkeys(value))
        if set(unique) - ANALYST_KEYS:
            raise ValueError("Preferences include an unknown analyst")
        return unique

    @field_validator("custom_models")
    @classmethod
    def clean_custom_models(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        cleaned: dict[str, list[str]] = {}
        for provider, models in value.items():
            provider_id = provider.strip().lower()
            if not provider_id:
                continue
            valid = [model.strip() for model in models if model.strip() and not any(char.isspace() for char in model.strip())]
            cleaned[provider_id] = list(dict.fromkeys(valid))[:50]
        return cleaned


def _currency_label(value: str | None) -> str | None:
    value = (value or "").strip().upper()
    return value or None


def _account_label(value: str | None) -> str | None:
    value = " ".join((value or "").split())
    return value or None


class PositionIn(BaseModel):
    ticker: str = Field(min_length=1, max_length=32)
    quantity: float = Field(description="Signed units held; negative is short")
    average_price: float | None = Field(default=None, gt=0)
    currency: str | None = Field(default=None, max_length=12, description="Currency of the average price")
    account: str | None = Field(default=None, max_length=40, description="Where it is held, e.g. IBKR")

    @field_validator("account")
    @classmethod
    def clean_account(cls, value: str | None) -> str | None:
        return _account_label(value)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        return _compact_symbol(value)

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, value: str | None) -> str | None:
        return _currency_label(value)

    @field_validator("quantity")
    @classmethod
    def held(cls, value: float) -> float:
        if value == 0:
            raise ValueError("a position needs a non-zero quantity; remove it to show none is held")
        return value


class CashBalanceIn(BaseModel):
    """Cash held in one account, in that account's currency."""

    account: str | None = Field(default=None, max_length=40)
    amount: float = Field(ge=0)
    currency: str | None = Field(default=None, max_length=12)
    rate: float | None = Field(default=None, gt=0, description="Book-currency units per unit; set on save")

    @field_validator("account")
    @classmethod
    def clean_account(cls, value: str | None) -> str | None:
        return _account_label(value)

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, value: str | None) -> str | None:
        return _currency_label(value)


class PortfolioWrite(BaseModel):
    """The caller's book: an empty positions list is a flat book, not a missing one.

    With cash_balances, cash is their total in the book's currency, worked out on save.
    """

    cash: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, max_length=12)
    positions: list[PositionIn] = Field(default_factory=list, max_length=200)
    cash_balances: list[CashBalanceIn] = Field(default_factory=list, max_length=20)
    # New analyses and backtests start on "decide against my book" when set.
    use_by_default: bool = False

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, value: str | None) -> str | None:
        return _currency_label(value)

    @field_validator("positions")
    @classmethod
    def one_row_per_ticker(cls, value: list[PositionIn]) -> list[PositionIn]:
        # The same instrument may be held at two brokers, but once per account.
        seen: set[tuple[str, str]] = set()
        for position in value:
            key = (position.ticker, (position.account or "").lower())
            if key in seen:
                where = f" in {position.account}" if position.account else ""
                raise ValueError(f"{position.ticker} is listed twice{where}; combine it into one position")
            seen.add(key)
        return value


class PortfolioOut(BaseModel):
    configured: bool
    cash: float | None = None
    currency: str | None = None
    positions: list[PositionIn] = Field(default_factory=list)
    cash_balances: list[CashBalanceIn] = Field(default_factory=list)
    use_by_default: bool = False
    updated_at: datetime | None = None


class IbkrBookOut(BaseModel):
    """A book read from an IBKR Flex statement, for review before it is saved."""

    cash: float | None = None
    currency: str | None = None
    positions: list[PositionIn] = Field(default_factory=list)
    cash_balances: list[CashBalanceIn] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    account: str | None = None
    as_of: str | None = None


class PortfolioPreview(BaseModel):
    ticker: str
    held: PositionIn | None
    context: str


class SymbolSuggestion(BaseModel):
    symbol: str
    name: str
    last_close: float | None = None
    currency: str | None = None
    # True when the account or the average price points to it; else only a note.
    likely: bool = False
    reason: str


class PortfolioQuote(BaseModel):
    ticker: str
    last_close: float | None
    as_of: str | None
    error: str | None = None
    name: str | None = None
    kind: str | None = None
    kind_label: str | None = None
    currency: str | None = None
    suggestion: SymbolSuggestion | None = None


class BacktestCreate(AnalysisSettings):
    name: str | None = Field(default=None, max_length=120)
    tickers: list[str] = Field(min_length=1, max_length=12)
    start_date: date
    end_date: date
    every_n_days: int = Field(default=7, ge=1, le=365)

    @field_validator("tickers")
    @classmethod
    def normalize_tickers(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(_compact_symbol(ticker) for ticker in value if ticker.strip()))
        if not cleaned:
            raise ValueError("name at least one ticker")
        return cleaned

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None


class BacktestCreated(BaseModel):
    backtest_id: str
    status: str
    cells: int
    estimated_cost_usd: float


class GridPreview(BaseModel):
    dates: list[str]
    cells: int
    max_cells: int


class BacktestCellOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    ticker: str
    trade_date: date
    status: str
    run_id: str | None
    rating: str | None
    pending: bool
    raw_return: float | None
    alpha_return: float | None
    holding_days: int | None
    resolved_date: str | None
    benchmark: str | None
    reflection: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None


class BacktestSummary(BaseModel):
    id: str
    name: str | None
    tickers: list[str]
    start_date: date
    end_date: date
    every_n_days: int
    dates: list[str]
    asset_type: str
    selected_analysts: list[str]
    llm_provider: str
    deep_think_llm: str
    quick_think_llm: str
    status: str
    error_message: str | None
    estimated_cost_usd: float
    used_portfolio: bool
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    settled_at: datetime | None
    progress: dict[str, int]
    scores: dict[str, Any] | None = None
    usage: dict[str, Any]


class BacktestDetail(BacktestSummary):
    config_snapshot: dict[str, Any]
    portfolio_snapshot: dict[str, Any] | None
    cells: list[BacktestCellOut]


class ResearchModel(BaseModel):
    """The model that triages a screen's shortlist, and how hard it thinks."""

    llm_provider: str
    deep_think_llm: str
    quick_think_llm: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    output_language: str = Field(default="English", min_length=2, max_length=40)
    google_thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    openai_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] | None = None
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    count: int = Field(default=10, ge=3, le=15)


class ScreenCreate(BaseModel):
    universe: str = Field(min_length=2, max_length=40)
    horizon: Literal["swing", "invest"] = "swing"
    tickers: list[str] = Field(default_factory=list, max_length=80)
    top: int = Field(default=25, ge=5, le=60)
    # Run the screen as of a past date and report what its picks did afterwards.
    as_of: date | None = None
    # Triage the shortlist with a model once the screen is ranked.
    research: ResearchModel | None = None

    @field_validator("tickers")
    @classmethod
    def normalize_tickers(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(_compact_symbol(ticker) for ticker in value if ticker.strip()))


class ScreenSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    universe: str
    universe_label: str
    horizon: str
    params: dict[str, Any]
    status: str
    progress: dict[str, Any] | None = None
    research_status: str | None = None
    error_message: str | None = None
    research_error: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    as_of: str | None = None
    screened: int | None = None
    regime: str | None = None
    leaders: list[str] = Field(default_factory=list)


class ScreenDetail(ScreenSummary):
    result: dict[str, Any] | None = None
    research: dict[str, Any] | None = None
    # ticker -> the latest full analysis of it: its run id, date, status and rating.
    analyses: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ReviewModel(BaseModel):
    """The models that advise on a portfolio review, and how hard they think."""

    llm_provider: str
    deep_think_llm: str
    quick_think_llm: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    output_language: str = Field(default="English", min_length=2, max_length=40)
    google_thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    openai_reasoning_effort: Literal["none", "low", "medium", "high", "xhigh", "max"] | None = None
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    # Which model reviews each holding: the deep one (careful) or the quick one (faster, cheaper).
    position_tier: Literal["deep", "quick"] = "deep"


class ReviewCreate(BaseModel):
    # Every amount is reported in this currency; the book's currency when omitted.
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    strategy: Literal["swing", "position", "long_term"] | None = "position"
    risk_profile: Literal["conservative", "balanced", "growth", "aggressive"] = "balanced"
    allow_short: bool = False
    # The investor's own goals and constraints, read by the advisers.
    notes: str | None = Field(default=None, max_length=1200)
    # Advise on every holding once the book is measured; None measures it only (no model).
    advice: ReviewModel | None = None


class ReviewSummary(BaseModel):
    id: str
    params: dict[str, Any]
    status: str
    progress: dict[str, Any] | None = None
    advice_status: str | None = None
    error_message: str | None = None
    advice_error: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    as_of: str | None = None
    currency: str | None = None
    value: float | None = None
    score: int | None = None
    grade: str | None = None
    return_1y: float | None = None
    benchmark_1y: float | None = None
    positions: int | None = None
    actions: dict[str, int] = Field(default_factory=dict)


class ReviewDetail(ReviewSummary):
    book_snapshot: dict[str, Any]
    analytics: dict[str, Any] | None = None
    advice: dict[str, Any] | None = None
    # ticker -> the latest full analysis of it: its run id, date, status and rating.
    analyses: dict[str, dict[str, Any]] = Field(default_factory=dict)
