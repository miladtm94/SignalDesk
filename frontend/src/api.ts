export type ModelOption = {
  label: string;
  value: string;
  reasoning_levels: string[];
  default_reasoning_level: string | null;
};
export type OutputLanguageOption = { label: string; value: string };
export type ReasoningControl = {
  config_key: "google_thinking_level" | "openai_reasoning_effort" | "anthropic_effort";
  env_var: string;
  label: string;
  levels: string[];
  default: string | null;
};
export type Subscription = {
  ready: boolean;
  installed: boolean;
  message: string;
  login_command: string;
  signed_in?: boolean;
  token?: boolean;
  token_env?: string;
  account?: string | null;
  plan?: string | null;
  cli_path?: string;
  version?: string | null;
};
export type Provider = {
  id: string;
  availability: string;
  configured: boolean;
  key_env: string | null;
  quick_models: ModelOption[];
  deep_models: ModelOption[];
  reasoning: ReasoningControl | null;
  masked_key: string | null;
  subscription: Subscription | null;
};

export type ProviderResponse = {
  providers: Provider[];
  output_languages: OutputLanguageOption[];
  defaults: {
    llm_provider: string;
    deep_think_llm: string;
    quick_think_llm: string;
    temperature: number | null;
    max_debate_rounds: number;
    max_risk_discuss_rounds: number;
    checkpoint_enabled: boolean;
    output_language: string;
    google_thinking_level: string | null;
    openai_reasoning_effort: string | null;
    anthropic_effort: string | null;
  };
};

export type Decision = {
  rating: string | null;
  action: string | null;
  price_target: number | null;
  time_horizon: string | null;
  confidence: string | null;
  entry_price: number | null;
  stop_loss: number | null;
};

export type DataOutcome = "ok" | "empty" | "withheld" | "unavailable" | "error";

export type Usage = {
  llm_calls: number;
  tool_calls: number;
  tokens_in: number;
  tokens_out: number;
  estimated_cost_usd: number;
  api_equivalent_usd: number | null;
  // What each data tool returned during the run, by outcome.
  data_coverage: Record<string, Record<DataOutcome, number>> | null;
};

export type RunStatus = "queued" | "running" | "completed" | "failed" | "stopped";
export type RunSummary = {
  id: string;
  ticker: string;
  trade_date: string;
  asset_type: string;
  selected_analysts: string[];
  llm_provider: string;
  deep_think_llm: string;
  quick_think_llm: string;
  temperature: number | null;
  max_debate_rounds: number;
  max_risk_discuss_rounds: number;
  checkpoint_enabled: boolean;
  output_language: string;
  estimated_cost_usd: number;
  status: RunStatus;
  error_message: string | null;
  starred: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  decision: Decision | null;
  usage: Usage | null;
  used_portfolio: boolean;
  backtest_id: string | null;
  signal: RunSignal | null;
  strategy: Strategy | null;
};

export type Strategy = "swing" | "position" | "long_term";
export type SignalFactor = { key: string; label: string; value: number; reading: string; weight: number };
export type SignalMove = { tone: "positive" | "neutral" | "negative"; headline: string; detail: string };
/** The run's views on one -100..100 gauge, read from its reports, and the move it means for the book. */
export type RunSignal = {
  score: number;
  zone: string;
  rating_equivalent: string;
  conviction: "High" | "Medium" | "Low";
  agree: number;
  sided: number;
  factors: SignalFactor[];
  move: SignalMove | null;
  strategy: Strategy | null;
  horizon?: string | null;
};

export type CallOutcome = { raw: number; alpha: number | null; until: string } | null;
export type TrackCall = {
  run_id: string; ticker: string; trade_date: string; asset_type: string; rating: string; direction: number;
  held: number | null; backtest: boolean; strategy: Strategy | null; signal: number | null; conviction: string | null;
  move: string | null; benchmark: string | null; model: string; outcomes: Record<string, CallOutcome>;
  strategy_sessions: number | null; since: CallOutcome;
};
export type HorizonScore = {
  sessions: number; scored: number; hits: number; hit_rate: number | null; bullish: number; bullish_alpha: number | null;
  bullish_raw: number | null; bearish: number; bearish_alpha: number | null; bearish_raw: number | null; holds: number;
  hold_alpha: number | null; high_conviction: number; high_conviction_hit_rate: number | null; pending: number;
};
export type TrackRecordData = {
  calls: TrackCall[]; horizons: HorizonScore[]; ratings: Record<string, number>; bearish_on_unheld: number; bearish: number;
  disagreeing_repeats: { ticker: string; trade_date: string; ratings: string[] }[]; missing_prices: string[]; as_of: string | null;
};

export type RunSection = {
  section_key: string;
  content_md: string;
  structured_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type RunNote = {
  id: number;
  note_text: string;
  tags: string[];
  starred: boolean;
  created_at: string;
};

export type RunEvent = {
  sequence: number;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
};

export type RunDetail = RunSummary & {
  benchmark_ticker: string | null;
  config_snapshot: Record<string, unknown>;
  sections: RunSection[];
  notes: RunNote[];
  events: RunEvent[];
  portfolio_snapshot: Portfolio | null;
  portfolio_context: string | null;
};

export type ChartCandle = {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number | null;
};

export type ChartPoint = { time: string; value: number };
export type PriceLevel = { price: number; touches: number; last_date: string };
export type Tone = "bullish" | "bearish" | "neutral";
export type TechnicalRead = {
  date: string;
  close: number;
  bias: Tone;
  score: number;
  signals: { name: string; tone: Tone; text: string }[];
  notes: string[];
  supports: PriceLevel[];
  resistances: PriceLevel[];
  values: Record<string, number | null>;
};
export type ChartTechnicals = {
  series: Record<string, ChartPoint[]>;
  crosses: { time: string; kind: "golden" | "death" }[];
  analysis: TechnicalRead | null;
  latest: TechnicalRead | null;
};
export type PlanTranche = {
  number: number;
  side: "buy" | "sell";
  price: number;
  size_pct: number;
  trigger: string;
  distance_pct: number;
  reached: string | null;
  amount: number | null;
  units: number | null;
};
export type PositionPlan = {
  source: string | null;
  reference: number;
  tranches: PlanTranche[];
  summary: {
    basis: "cash" | "position";
    committed_pct: number;
    sold_pct: number;
    remaining_pct: number | null;
    average_entry: number | null;
    stop: number | null;
    protective_stop: boolean;
    risk_pct: number | null;
    reward_pct: number | null;
    reward_risk: number | null;
    cash: number | null;
    currency: string | null;
    held_units: number | null;
  } | null;
  replay: {
    filled: { number: number; date: string }[];
    stopped: { date: string; price: number } | null;
    result_pct: number;
    all_at_close_pct: number;
    open_pct: number;
    latest_close: number;
    sessions: number;
  } | null;
  notes: string[];
};

export type StructureZone = {
  low: number;
  high: number;
  mid: number;
  kind: "support" | "resistance";
  touches: number;
  timeframes: string[];
  last_date: string;
  contains_price: boolean;
  distance_pct: number;
};
export type StructureRegion = { low: number; high: number; why: string };
export type Stance = "buy_zone" | "wait_pullback" | "wait_breakout" | "hold" | "take_profit" | "avoid";
export type StructurePlan = {
  stance: Stance;
  label: string;
  text: string;
  new_money: string;
  holders: string;
  buy_zone: StructureRegion | null;
  targets: StructureRegion[];
  targets_projected: boolean;
  invalidation: { price: number; why: string } | null;
  trigger: { price: number; why: string } | null;
};
export type TimeframeRead = {
  lens: string;
  unit: string;
  bars: number;
  trend: "up" | "down" | "range";
  trend_text: string;
  structure_text: string | null;
  sma_fast: number | null;
  sma_slow: number | null;
  rsi14: number | null;
  atr: number;
  averages: string;
  plan: StructurePlan;
};
export type StructureRead = {
  as_of: string;
  close: number;
  zones: StructureZone[];
  timeframes: Record<"weekly" | "monthly", TimeframeRead>;
  range: Record<string, number | string>;
};
export type StructureFrame = { unit: string; fast: number; slow: number; candles: ChartCandle[]; series: Record<string, ChartPoint[]> };
export type PriceStructure = {
  frames: Record<"weekly" | "monthly", StructureFrame>;
  analysis: StructureRead | null;
  latest: StructureRead | null;
  stances: Record<string, string>;
};

export type StrategyLevel = {
  kind: "entry" | "take_profit" | "stop_loss";
  price: number;
  source: string;
  label: string | null;
};

export type AnalysisOutcome = {
  date: string;
  close: number;
  latest_date: string;
  latest_close: number;
  change_pct: number;
  sessions: number;
  high: number | null;
  high_date: string | null;
  low: number | null;
  low_date: string | null;
  touches: { kind: StrategyLevel["kind"]; label: string | null; price: number; date: string | null }[];
};

export type RunChart = {
  symbol: string;
  as_of: string;
  current_price: number;
  candles: ChartCandle[];
  levels: StrategyLevel[];
  analysis_date: string | null;
  direction: "long" | "hold" | "reduce" | null;
  notes: string[];
  outcome: AnalysisOutcome | null;
  technicals: ChartTechnicals | null;
  plan: PositionPlan | null;
  structure: PriceStructure | null;
  action_now: string | null;
};
export type IbkrBook = Portfolio & { notes: string[]; account: string | null; as_of: string | null };

export type SecretMask = { name: string; configured: boolean; masked_value: string | null };
export type Preferences = {
  selected_analysts: string[];
  llm_provider: string | null;
  deep_think_llm: string | null;
  quick_think_llm: string | null;
  max_debate_rounds: number;
  max_risk_discuss_rounds: number;
  checkpoint_enabled: boolean;
  output_language: string;
  google_thinking_level: string | null;
  openai_reasoning_effort: string | null;
  anthropic_effort: string | null;
  custom_models: Record<string, string[]>;
};

export type RunPayload = {
  ticker: string;
  trade_date: string;
  asset_type: "stock" | "crypto";
  selected_analysts: string[];
  llm_provider: string;
  deep_think_llm: string;
  quick_think_llm: string;
  temperature: number | null;
  max_debate_rounds: number;
  max_risk_discuss_rounds: number;
  checkpoint_enabled: boolean;
  output_language: string;
  google_thinking_level: string | null;
  openai_reasoning_effort: string | null;
  anthropic_effort: string | null;
  use_portfolio: boolean;
  strategy: Strategy | null;
  allow_short: boolean;
};

// currency: what the average price is in (USD for NVDA, AUD for NXT.AX); the book's own currency labels the cash.
export type Position = { ticker: string; quantity: number; average_price: number | null; currency?: string | null; account?: string | null };
/** Cash held in one account, in its own currency; rate converts it to the book's currency (set on save). */
export type CashBalance = { account: string | null; amount: number; currency: string | null; rate?: number | null };
// use_by_default: new analyses and backtests start on deciding against this book.
export type Portfolio = { cash: number | null; currency: string | null; positions: Position[]; cash_balances?: CashBalance[]; use_by_default?: boolean };
export type SavedPortfolio = Portfolio & { configured: boolean; use_by_default: boolean; updated_at: string | null };
export type PortfolioPreview = { ticker: string; held: Position | null; context: string };
export type OverviewWindow = "1W" | "1M" | "3M" | "YTD" | "1Y";
/** Value, P/L, today's move and trailing returns of a set of holdings and their cash, in the overview's currency. */
export type OverviewSummary = {
  value: number; invested: number; cash: number; weight: number | null; positions: number; priced: number;
  cost: number | null; pnl: number | null; pnl_pct: number | null; day_change: number; day_change_pct: number | null;
  returns: Partial<Record<OverviewWindow, number | null>>;
};
export type OverviewPosition = {
  ticker: string; symbol: string; account: string; quantity: number; name: string; kind: string; sector: string; industry: string | null;
  exposure: string; currency: string | null; average_price: number | null; price: number | null; price_date?: string; rate?: number | null;
  value_base: number | null; cost_base: number | null; pnl_base: number | null; pnl_pct: number | null; weight: number | null;
  day_change_pct: number | null; day_change_base: number | null; returns: Partial<Record<OverviewWindow, number | null>>; error: string | null;
  // The same moves in the overview's currency: price and exchange rate of each day, so a currency move counts.
  day_change_pct_base: number | null; returns_base: Partial<Record<OverviewWindow, number | null>>;
};
export type HoldingsOverview = { currency: string; as_of: string | null; priced_at: string; rates: Record<string, number | null>; notes: string[]; consolidated: OverviewSummary; accounts: (OverviewSummary & { account: string })[]; positions: OverviewPosition[] };
export type SymbolSuggestion = { symbol: string; name: string; last_close: number | null; currency: string | null; likely: boolean; reason: string };
export type Quote = { ticker: string; last_close: number | null; as_of: string | null; error: string | null; name?: string | null; kind?: string | null; kind_label?: string | null; currency?: string | null; suggestion?: SymbolSuggestion | null };
/** One instrument a search or a check found: what it is and where it lists. */
export type SymbolMatch = { symbol: string; name: string; kind: string; kind_label: string; asset_type: "stock" | "crypto"; exchange: string | null };
export type ResolvedSymbol = SymbolMatch & { currency: string | null; last_close: number; as_of: string; alternative?: ResolvedSymbol };
export type SymbolCheck = ({ found: true } & ResolvedSymbol) | { found: false; symbol: string };

export type BacktestStatus = "queued" | "running" | "stopping" | "settling" | "completed" | "stopped" | "failed";
export type CellStatus = "queued" | "running" | "completed" | "failed" | "stopped";
export type BacktestCell = {
  position: number;
  ticker: string;
  trade_date: string;
  status: CellStatus;
  run_id: string | null;
  rating: string | null;
  pending: boolean;
  raw_return: number | null;
  alpha_return: number | null;
  holding_days: number | null;
  resolved_date: string | null;
  benchmark: string | null;
  reflection: string | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
};
export type RatingScore = { count: number; hit_rate: number | null; mean_alpha: number };
export type GroupScore = { resolved: number; directional: number; hit_rate: number | null; mean_alpha: number | null };
export type BacktestScores = {
  upstream: { resolved: number; pending: number; unscored: number; holding: string; by_rating: Record<string, RatingScore>; text: string } | null;
  console: (GroupScore & { per_ticker: Record<string, GroupScore> }) | null;
  settlement: { settled: number; failed: { ticker: string; date: string; reason: string }[] } | null;
};
export type BacktestSummary = {
  id: string;
  name: string | null;
  tickers: string[];
  start_date: string;
  end_date: string;
  every_n_days: number;
  dates: string[];
  asset_type: string;
  selected_analysts: string[];
  llm_provider: string;
  deep_think_llm: string;
  quick_think_llm: string;
  status: BacktestStatus;
  error_message: string | null;
  estimated_cost_usd: number;
  used_portfolio: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  settled_at: string | null;
  progress: Record<CellStatus | "total" | "scored", number>;
  scores: BacktestScores | null;
  usage: { llm_calls: number; tokens_in: number; tokens_out: number; estimated_cost_usd: number; api_equivalent_usd: number };
};
export type BacktestDetail = BacktestSummary & {
  config_snapshot: Record<string, unknown>;
  portfolio_snapshot: Portfolio | null;
  cells: BacktestCell[];
};
export type BacktestPayload = Omit<RunPayload, "ticker" | "trade_date" | "checkpoint_enabled"> & {
  name: string | null;
  tickers: string[];
  start_date: string;
  end_date: string;
  every_n_days: number;
};

// --- screens: a universe ranked for a horizon, and the model's triage of its shortlist ---
export type ScreenUniverse = { id: string; label: string; market: string; kind: string; description: string; benchmark: string };
export type ScreenHorizon = { id: "swing" | "invest"; label: string; holding: string; weights: Record<string, number> };
export type ScreenCatalog = { universes: ScreenUniverse[]; horizons: ScreenHorizon[]; research_max: number };
export type ScreenStructure = {
  stance: string; label: string; new_money: string; trend: string; monthly_trend: string; rsi: number | null;
  buy_zone: [number, number] | null; target: [number, number] | null; invalidation: number | null; trigger: number | null; reward_risk: number | null;
};
export type ScreenCandidate = {
  rank: number; symbol: string; kind: "stock" | "etf" | "crypto"; market: string; name: string; sector: string | null; industry: string | null;
  currency: string | null; market_cap: number | null; price: number; score: number;
  components: Record<string, number | null>; metrics: Record<string, number | boolean | null>;
  structure: ScreenStructure | null; next_earnings: string | null; flags: string[]; reasons: string[]; forward?: Record<string, number | null>;
  signal?: RunSignal;
};
export type ScreenRegime = {
  state: "risk_on" | "risk_off" | "mixed" | "unknown"; text: string; benchmark: string; benchmark_above_200: boolean | null;
  benchmark_ret_3m: number | null; benchmark_from_high: number | null; breadth_above_200: number | null; breadth_above_50: number | null;
  near_highs: number; near_lows: number; measured: number;
};
export type ScreenOutcome = { sessions: number; picks: number; universe: number; picks_mean: number; picks_median: number; universe_median: number; universe_mean: number; picks_positive: number; picks_beating_median: number };
export type ScreenResult = {
  universe: string; universe_label: string; horizon: string; horizon_label: string; holding: string; as_of: string; past: boolean;
  screened: number; members: number; top: number; weights: Record<string, number>; component_labels: Record<string, string>;
  regime: ScreenRegime; candidates: ScreenCandidate[]; validation: Record<string, ScreenOutcome> | null; notes: string[];
};
export type ScreenPick = { ticker: string; verdict: "Research now" | "Watchlist" | "Pass"; conviction: number; thesis: string; catalysts: string; risks: string; plan: string };
export type ScreenResearch = { markdown: string; picks: ScreenPick[] | null; symbols: string[]; model?: string; provider?: string; completed_at?: string; usage?: { llm_calls: number; tokens_in: number; tokens_out: number; api_equivalent_usd: number } };
export type ResearchModel = { llm_provider: string; deep_think_llm: string; quick_think_llm?: string | null; output_language?: string; google_thinking_level?: string | null; openai_reasoning_effort?: string | null; anthropic_effort?: string | null; count: number };
export type ScreenSummary = {
  id: string; universe: string; universe_label: string; horizon: "swing" | "invest";
  params: { tickers?: string[]; top?: number; as_of?: string | null; research?: ResearchModel | null };
  status: "queued" | "running" | "completed" | "failed"; progress: { stage: string; done: number; total: number } | null;
  research_status: "queued" | "running" | "completed" | "failed" | null; error_message: string | null; research_error: string | null;
  created_at: string; completed_at: string | null; as_of: string | null; screened: number | null; regime: ScreenRegime["state"] | null; leaders: string[];
};
export type ScreenAnalysis = { run_id: string; trade_date: string; status: string; rating: string | null };
export type ScreenDetail = ScreenSummary & { result: ScreenResult | null; research: ScreenResearch | null; analyses: Record<string, ScreenAnalysis> };
export type ScreenPayload = { universe: string; horizon: string; tickers: string[]; top: number; as_of: string | null; research: ResearchModel | null };

// --- portfolio reviews: the saved book measured against benchmarks, then advice on every holding ---
export type ReviewRiskProfile = { id: "conservative" | "balanced" | "growth" | "aggressive"; label: string; description: string; max_position: number; max_cluster: number; max_vol_ratio: number };
export type ReviewBenchmark = { symbol: string; label: string; currency: string; note: string };
export type ReviewCatalog = { risk_profiles: ReviewRiskProfile[]; strategies: { id: Strategy; label: string; holding: string }[]; benchmarks: ReviewBenchmark[]; book_currency: string | null; positions: number };
export type ReviewWindow = "1M" | "3M" | "6M" | "YTD" | "1Y";
export type ReviewHolding = {
  ticker: string; symbol: string; kind: "stock" | "etf" | "fund" | "crypto"; market: string; name: string; sector: string | null; industry: string | null;
  currency: string; accounts: string[]; quantity: number; price: number; price_date: string; rate: number | null;
  average_price: number | null; cost_currency: string | null; value: number; value_base: number; weight: number; weight_invested: number;
  cost_base: number | null; pnl_base: number | null; pnl_pct: number | null; returns: Record<ReviewWindow, number | null>;
  relative: Record<"3M" | "1Y", number | null>; benchmark: string | null; beta: number | null; correlation: number | null; risk_share: number | null;
  volatility: number | null; drawdown: number | null; atr_pct: number | null; pct_from_high: number | null; pct_vs_50: number | null;
  above_200: boolean | null; checks_passed: number | null; checks_total: number | null; structure: ScreenStructure | null;
  fundamentals: Record<string, number | null>; next_earnings: string | null; flags: string[]; cluster: number | null;
  limit: number; over_limit: boolean; below_invalidation: boolean; dividend_yield: number | null; expense_ratio: number | null;
};
export type ReviewBreakdown = { key: string; label: string; value: number; pct: number | null };
export type ReviewFlag = { severity: "high" | "medium" | "info"; text: string; tickers: string[] };
export type ReviewAnalytics = {
  as_of: string; generated: string; currency: string; strategy: Strategy | null; risk_profile: ReviewRiskProfile["id"];
  limits: { label: string; max_position: number; max_cluster: number; max_vol_ratio: number; fund_multiple: number; cash_band: [number, number] };
  totals: { value: number; invested: number; gross: number; cash: number; cash_pct: number; day_change: number | null; day_change_pct: number | null; positions: number; priced: number; cost: number | null; pnl: number | null; pnl_pct?: number | null };
  holdings: ReviewHolding[]; unpriced: { ticker: string; error: string }[];
  allocation: Record<"kind" | "market" | "currency" | "sector", ReviewBreakdown[]>;
  concentration: { top_holding: string; top_weight: number; top5_weight: number; largest_single_name: string | null; largest_single_weight: number | null; hhi: number | null; effective_positions: number | null; largest_cluster_weight: number };
  clusters: { members: string[]; weight: number; correlation: number | null }[];
  correlation: { average: number | null; pairs: { a: string; b: string; correlation: number }[] };
  risk: Partial<Record<"volatility" | "drawdown" | "return_1y" | "beta" | "correlation" | "benchmark_volatility" | "benchmark_drawdown" | "benchmark_return_1y" | "tracking_error" | "excess_1y" | "information_ratio" | "down_capture" | "up_capture" | "beta_spy" | "return_per_risk" | "var_95_day" | "var_95_day_pct" | "diversification_ratio", number | null>>;
  regime: { market: string; benchmark: string; label: string; state: "uptrend" | "downtrend" | "mixed"; text: string; ret_3m: number | null; from_high: number | null }[];
  volatility_index: { level: number | null; percentile: number | null } | null;
  performance: { windows: { key: ReviewWindow; portfolio: number | null; blended: number | null; benchmarks: Record<string, number | null> }[]; blend: { market: string; label: string; benchmark: string; weight: number }[]; chart: { dates: string[]; series: Record<string, (number | null)[] | null> }; benchmarks: ReviewBenchmark[] };
  health: { score: number; grade: "A" | "B" | "C" | "D" | "E"; components: { key: string; label: string; weight: number; score: number; detail: string }[]; flags: ReviewFlag[] };
  notes: string[];
};
export type PositionAction = "Add" | "Hold" | "Trim" | "Sell";
export type PositionAdvice = {
  ticker: string; action: PositionAction | null; markdown: string; timing?: "Now" | "At a level" | "On a trigger" | "No trade"; conviction?: number;
  thesis_status?: "Strengthening" | "Intact" | "Weakening" | "Broken"; target_weight?: number; assessment?: string; plan?: string;
  stop?: number | null; take_profit?: number | null; catalysts?: string; risks?: string;
};
export type ReviewOrder = {
  ticker: string; action: "Buy" | PositionAction; target_weight: number; priority: number; timing: string; reason: string; held: boolean;
  current_weight: number; trade_value: number | null; trade_units: number | null; price: number | null; currency: string | null; name: string | null;
};
export type ReviewOpportunity = { idea: string; ticker: string | null; why: string; size: string; next_step: string };
export type ReviewAdvice = {
  positions: PositionAdvice[]; markdown: string; plan_text: string | null; reviewed: number; skipped: string[]; errors: string[];
  plan: { summary: string; health: string; performance: string; risks: string; orders: unknown[]; cash_plan: string; opportunities: ReviewOpportunity[]; watch: string } | null;
  sizing: { orders: ReviewOrder[]; cash_after: number; cash_after_pct: number | null; turnover: number; warnings: string[] } | null;
  model?: string; position_model?: string; provider?: string; completed_at?: string; usage?: { llm_calls: number; tokens_in: number; tokens_out: number; api_equivalent_usd: number };
};
export type ReviewModelPayload = { llm_provider: string; deep_think_llm: string; quick_think_llm?: string | null; output_language?: string; google_thinking_level?: string | null; openai_reasoning_effort?: string | null; anthropic_effort?: string | null; position_tier: "deep" | "quick" };
export type ReviewPayload = { currency: string | null; strategy: Strategy | null; risk_profile: ReviewRiskProfile["id"]; allow_short: boolean; notes: string | null; advice: ReviewModelPayload | null };
export type ReviewStatus = "queued" | "running" | "completed" | "failed";
export type ReviewSummary = {
  id: string; params: Partial<ReviewPayload>; status: ReviewStatus; progress: { stage: string; done: number; total: number } | null;
  advice_status: ReviewStatus | null; error_message: string | null; advice_error: string | null; created_at: string; completed_at: string | null;
  as_of: string | null; currency: string | null; value: number | null; score: number | null; grade: string | null; return_1y: number | null; benchmark_1y: number | null;
  positions: number | null; actions: Record<string, number>;
};
export type ReviewAnalysis = { run_id: string; trade_date: string; rating: string | null; action_now: string | null; signal: number | null; zone: string | null; conviction: string | null; move: string | null; strategy: string | null };
export type ReviewDetail = ReviewSummary & { book_snapshot: Portfolio; analytics: ReviewAnalytics | null; advice: ReviewAdvice | null; analyses: Record<string, ReviewAnalysis> };

// --- data sources: what each one answered for a ticker, and the optional keys ---
export type DataSourceStatus = "ok" | "empty" | "withheld" | "unavailable" | "error" | "not_configured" | "not_applicable";
export type DataSourceRow = { id: string; group: string; label: string; status: DataSourceStatus; seconds: number; chars: number; detail: string };
export type DataKey = { env: string[]; name: string; unlocks: string; how: string; configured: boolean };
export type DataCheck = { ticker: string; kind: string; as_of: string; working: number; applicable: number; sources: DataSourceRow[]; keys: DataKey[] };
export type WatchlistItem = { ticker: string; notes: string; added_at: string };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }));
    // FastAPI validation errors arrive as a list of {loc, msg}; show their messages.
    const detail = Array.isArray(body.detail) ? body.detail.map((item: { msg?: string }) => item.msg?.replace(/^Value error, /, "")).filter(Boolean).join("; ") : body.detail;
    throw new Error(detail || "Request failed");
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  providers: (fresh = false) => request<ProviderResponse>(`/api/config/providers${fresh ? "?fresh=true" : ""}`),
  vendors: () => request<{ vendors: Record<string, string> }>("/api/config/vendors"),
  costs: () => request<{ prices: Record<string, { input: number; output: number }>; plan_billed_providers: string[] }>("/api/config/costs"),
  subscription: (provider: string) => request<Subscription>(`/api/config/subscriptions/${provider}?fresh=true`),
  // Claude Code's own login, run by the backend for a browser elsewhere (a container has none).
  startClaudeSignIn: () => request<{ url: string; expires_in: number }>("/api/config/subscriptions/claude/sign-in", { method: "POST" }),
  finishClaudeSignIn: (code: string) => request<Subscription>("/api/config/subscriptions/claude/sign-in/code", { method: "POST", body: JSON.stringify({ code }) }),
  cancelClaudeSignIn: () => request<void>("/api/config/subscriptions/claude/sign-in", { method: "DELETE" }),
  runtime: () => request<{ data_directory: string; localhost_only: boolean }>("/api/config/runtime"),
  preferences: () => request<Preferences>("/api/config/preferences"),
  savePreferences: (value: Preferences) => request<Preferences>("/api/config/preferences", { method: "PUT", body: JSON.stringify(value) }),
  secrets: () => request<SecretMask[]>("/api/config/secrets"),
  saveSecret: (name: string, value: string) => request<SecretMask>(`/api/config/secrets/${name}`, { method: "PUT", body: JSON.stringify({ name, value }) }),
  deleteSecret: (name: string) => request<void>(`/api/config/secrets/${name}`, { method: "DELETE" }),
  runs: (query = "") => request<RunSummary[]>(`/api/runs${query ? `?${query}` : ""}`),
  run: (id: string) => request<RunDetail>(`/api/runs/${id}`),
  chart: (id: string) => request<RunChart>(`/api/runs/${id}/chart`),
  searchSymbols: (q: string) => request<SymbolMatch[]>(`/api/symbols/search?q=${encodeURIComponent(q)}`),
  resolveSymbol: (symbol: string, assetType?: "stock" | "crypto") => request<SymbolCheck>(`/api/symbols/resolve?symbol=${encodeURIComponent(symbol)}${assetType ? `&asset_type=${assetType}` : ""}`),
  trackRecord: (includeBacktests = false) => request<TrackRecordData>(`/api/track-record${includeBacktests ? "?include_backtests=true" : ""}`),
  createRun: (payload: RunPayload) => request<{ run_id: string; status: string; estimated_cost_usd: number }>("/api/runs", { method: "POST", body: JSON.stringify(payload) }),
  deleteRun: (id: string) => request<void>(`/api/runs/${id}`, { method: "DELETE" }),
  star: (id: string, starred: boolean) => request<RunSummary>(`/api/runs/${id}`, { method: "PATCH", body: JSON.stringify({ starred }) }),
  resume: (id: string) => request<{ run_id: string }>(`/api/runs/${id}/resume`, { method: "POST" }),
  stopRun: (id: string) => request<RunSummary>(`/api/runs/${id}/stop`, { method: "POST" }),
  note: (id: string, note_text: string, tags: string[]) => request<RunNote>(`/api/runs/${id}/notes`, { method: "POST", body: JSON.stringify({ note_text, tags, starred: false }) }),
  portfolio: () => request<SavedPortfolio>("/api/portfolio"),
  savePortfolio: (value: Portfolio) => request<SavedPortfolio>("/api/portfolio", { method: "PUT", body: JSON.stringify(value) }),
  clearPortfolio: () => request<void>("/api/portfolio", { method: "DELETE" }),
  portfolioPreview: (ticker: string) => request<PortfolioPreview>(`/api/portfolio/preview?ticker=${encodeURIComponent(ticker)}`),
  portfolioQuotes: () => request<Quote[]>("/api/portfolio/quotes"),
  portfolioOverview: (fresh = false) => request<HoldingsOverview>(`/api/portfolio/overview${fresh ? "?fresh=true" : ""}`),
  importIbkr: () => request<IbkrBook>("/api/portfolio/ibkr", { method: "POST" }),
  backtests: () => request<BacktestSummary[]>("/api/backtests"),
  backtest: (id: string) => request<BacktestDetail>(`/api/backtests/${id}`),
  backtestGrid: (start: string, end: string, every: number, tickers: number) => request<{ dates: string[]; cells: number; max_cells: number }>(`/api/backtests/grid?start_date=${start}&end_date=${end}&every_n_days=${every}&tickers=${Math.max(1, tickers)}`),
  createBacktest: (payload: BacktestPayload) => request<{ backtest_id: string; cells: number; estimated_cost_usd: number }>("/api/backtests", { method: "POST", body: JSON.stringify(payload) }),
  stopBacktest: (id: string) => request<BacktestSummary>(`/api/backtests/${id}/stop`, { method: "POST" }),
  resumeBacktest: (id: string) => request<BacktestSummary>(`/api/backtests/${id}/resume`, { method: "POST" }),
  settleBacktest: (id: string) => request<BacktestSummary>(`/api/backtests/${id}/settle`, { method: "POST" }),
  deleteBacktest: (id: string) => request<void>(`/api/backtests/${id}`, { method: "DELETE" }),
  screenCatalog: () => request<ScreenCatalog>("/api/screens/catalog"),
  screens: () => request<ScreenSummary[]>("/api/screens"),
  screen: (id: string) => request<ScreenDetail>(`/api/screens/${id}`),
  createScreen: (payload: ScreenPayload) => request<{ screen_id: string; status: string }>("/api/screens", { method: "POST", body: JSON.stringify(payload) }),
  researchScreen: (id: string, model: ResearchModel) => request<{ screen_id: string }>(`/api/screens/${id}/research`, { method: "POST", body: JSON.stringify(model) }),
  deleteScreen: (id: string) => request<void>(`/api/screens/${id}`, { method: "DELETE" }),
  reviewCatalog: () => request<ReviewCatalog>("/api/reviews/catalog"),
  reviews: () => request<ReviewSummary[]>("/api/reviews"),
  review: (id: string) => request<ReviewDetail>(`/api/reviews/${id}`),
  createReview: (payload: ReviewPayload) => request<{ review_id: string; status: string }>("/api/reviews", { method: "POST", body: JSON.stringify(payload) }),
  adviseReview: (id: string, model: ReviewModelPayload) => request<{ review_id: string }>(`/api/reviews/${id}/advice`, { method: "POST", body: JSON.stringify(model) }),
  deleteReview: (id: string) => request<void>(`/api/reviews/${id}`, { method: "DELETE" }),
  dataSources: () => request<{ keys: DataKey[] }>("/api/config/data-sources"),
  checkData: (ticker: string, asOf?: string) => request<DataCheck>(`/api/config/data-sources/check?ticker=${encodeURIComponent(ticker)}${asOf ? `&as_of=${asOf}` : ""}`),
  watchlist: () => request<WatchlistItem[]>("/api/watchlist"),
  watch: (ticker: string, notes = "") => request<WatchlistItem>("/api/watchlist", { method: "POST", body: JSON.stringify({ ticker, notes }) }),
  unwatch: (ticker: string) => request<void>(`/api/watchlist/${encodeURIComponent(ticker)}`, { method: "DELETE" }),
};

export function streamUrl(runId: string) {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${location.host}/api/runs/${runId}/stream`;
}
