# Web console architecture

## Boundaries

`backend/adapters/tradingagents_adapter.py` is the only console module allowed
to import `tradingagents`. It owns construction of `TradingAgentsGraph`, the
streaming path (`stream_run`, which reports each parallel analyst as it files),
checkpoint setup, section mapping, report saving, the book (`PortfolioContext`),
backtest dates, outcomes and scores, plan sign-in status, and compatibility
fallback. The console itself changes no upstream behaviour: its timeout is
applied by wrapping upstream's tier-client factory, and everything else goes
through upstream's public lifecycle helpers.

The fork does extend the core package in one place, deliberately: the `claude`
provider (`tradingagents/llm_clients/claude_code.py` and `claude_client.py`),
registered beside upstream's `chatgpt` provider so the CLI, Python API and
console share it. `docs/UPSTREAM_UPGRADE.md` lists every upstream file the fork
touches.

The FastAPI process runs blocking agent work in `asyncio.to_thread()`. Each
completed or expanded section is upserted in SQLite, and every progress event
is appended to `run_events` before it is broadcast to WebSocket subscribers.
A reconnecting client first receives the persisted event sequence, so live UI
state is reconstructible after refresh. A Stop request is a flag the adapter
polls between graph steps; the run then ends as `stopped`, keeping its
checkpoint.

SQLite is accessed through SQLAlchemy. Indexes reflect the query paths used by
history (`ticker + created_at`, `status + created_at`, section lookup, event
sequence, notes, backtest cells). `init_database()` adds columns a newer release
introduced to an existing database (they must be nullable). A future
PostgreSQL move is therefore an engine and migration change rather than an
application rewrite.

## The Claude plan provider

Anthropic keeps Claude plan credentials inside Claude Code and claude.ai, so the
provider never authenticates to Anthropic itself. Each LangChain call becomes one
headless Claude Code process:

- `claude -p --output-format json` with the agent's system prompt in a file,
  `--tools ""`, `--strict-mcp-config`, `--setting-sources ""`,
  `--disable-slash-commands`, `--no-session-persistence`, and an empty private
  working directory: no tool, MCP server, plugin, hook, project setting or
  CLAUDE.md of the person's coding setup reaches the prompt, and no session is
  saved.
- The environment loses every `ANTHROPIC_*` variable (an API key would bill the
  API instead of the plan) and the variables a parent Claude Code session sets
  for its children; `CLAUDE_CODE_OAUTH_TOKEN` is kept for containers.
- A conversation with tool results is written out as a transcript. Tool calls
  come back through `--json-schema` in a checked envelope (`tool_calls` +
  `content`); the tools themselves still run in the graph's tool nodes, exactly
  as for every other provider. `with_structured_output` asks for the Pydantic
  schema directly and validates the answer into it.
- Claude Code attaches the machine's environment, today's date included, to
  every call. A session note tells the model that context describes the machine,
  not the task, so a historical or backtest run keeps its own date as "now"
  rather than reading its data as weeks stale.
- Errors are classified into a reached plan limit (no retry; a checkpointed run
  resumes after the reset), a refused sign-in, an unknown model, and transient
  failures, which are retried with backoff.

## Decision data

The adapter persists structured JSON when upstream state exposes a Pydantic
object or `*_structured` companion value. It never regexes decision markdown.
Since v0.5.2 each decision has one name in the state: the Research Manager's is
`investment_plan`, the Portfolio Manager's `final_trade_decision`, and its rating
`final_rating` (read with `run_rating`). Other denormalized fields remain
nullable while upstream keeps only rendered markdown. See
`KNOWN_UPSTREAM_ISSUES.md`.

## The book

The saved book is one validated `PortfolioContext` document. A run launched
against it stores a snapshot (`runs.portfolio_snapshot`), passes it to
`create_run_state`, `begin_checkpoint` and `clear_checkpoint_on_success`
(the book's fingerprint is part of upstream's checkpoint signature), and shows
the rendered context the decision agents read. `None` (no context) and a flat
book stay distinct end to end.

## Backtests

A backtest is a grid of cells; each cell is an ordinary `runs` row with
`backtest_id` set, executed by the run orchestrator one at a time from an async
sweep task. Cells use the backtest's own `results_dir` and memory log under
`results/backtests/<id>/`, mirroring upstream's `run_backtest`, and run without
checkpoints (a stopped or failed cell is re-run whole). After the cells, the
sweep settles each ticker with `settle_pending`; outcomes are read back from the
memory log (`load_entries`) and scored with upstream's `summarize`. A Stop sets a
flag for the sweep and stops the running cell between steps; a backend restart
leaves the backtest `stopped` and resumable.

## Data sources

The fork's own sources are fork-owned modules under `tradingagents/dataflows/`,
so an upstream release that reworks its vendors does not collide with them:

- `date_window.is_historical` honours `live_data_grace_days` (0 in the core,
  4 for an analysis launched from the console, 0 for a backtest cell).
- `social.py` keeps upstream's `fetch_stocktwits_messages`, `fetch_reddit_posts`
  and `subreddits_for` names, so the sentiment analyst only changes its import;
  behind them are `vendors/bluesky.py`, `vendors/reddit_api.py` and
  `vendors/apewisdom.py`. Each source reports its outcome to `coverage.py`, a
  context-bound recorder the adapter's stats handler listens to, because those
  fetches happen outside any tool call.
- `vendors/yahoo/lookup.py` searches Yahoo by symbol or name and resolves a
  ticker to the instrument it prices (kind, exchange, last close; a bare coin
  code's coin as `alternative`). `/api/symbols/{search,resolve}` serve the
  Ticker field; run and backtest launches refuse a ticker with no prices
  (`services/symbols.checked_instrument`), and Holdings quotes flag coins
  filed under a fund's code.
- `agents/signaldesk_strategy.py` holds the strategies (horizon, guidance,
  sessions) and renders the strategy block; the adapter's
  `ConsoleTradingAgentsGraph.resolve_instrument_context` appends it, and
  `ConsolePortfolio.for_run` adds the analysis-date close, P/L, weight and the
  executable actions to the book block (private attributes, so the fingerprint
  is unchanged). The run records that block as a `book_context` event.
- `backend/app/services/signals.py` reads a run's views from its rendered
  sections into one -100..100 signal and a book-aware move (display only, like
  `charts.py`), and gives screen candidates the same gauge.
  `services/track_record.py` scores completed runs against daily closes at
  5/20/60 sessions (`/api/track-record`).
- `agents/signaldesk_tools.py` adds `get_company_filings`
  (`vendors/sec_filings.py`), `get_fund_profile` (`vendors/yahoo/funds.py`) and
  `get_crypto_profile` (`vendors/crypto_market.py`) to the fundamentals analyst.
- `vendors/finnhub.py` is registered in the router; it joins the `news_data`
  chain only when `FINNHUB_API_KEY` is set (`default_config.news_vendor_chain`).
- `health.py` asks every source for one ticker and classifies each answer. The
  console serves it at `/api/config/data-sources/check`.

Sites are read only where their own rules admit it: ASX's website terms forbid
automated access, so its announcements are not read; Seeking Alpha is not read;
StockAnalysis only as a robots.txt-following fallback. Requests carry a generic
client name, never the person's identity, and a key travels in a header, never
in a URL.

## Screener

`tradingagents/screener/` ranks a universe without a model: `universe.py` names
the instruments (Yahoo's screener for stocks, curated lists for ETFs, CoinGecko
for crypto), `engine.py` measures each one from its daily bars, ranks them as
percentiles for the chosen horizon and reads the market's regime, and
`research.py` builds one evidence pack per top candidate and asks the deep model
for a typed triage in a single call. Bulk Yahoo reads live in
`dataflows/vendors/yahoo/screen.py`, since only the data layer imports yfinance.

In the console a screen is a row in `screens` (parameters, progress, the result
and the triage as JSON). `ScreenService` runs it on a worker thread and the page
polls; the triage can be asked for with the screen or later. Nothing a screen
produces feeds a run: **Analyze** only prefills the analysis form.

## Portfolio review

`tradingagents/portfolio_review/` reviews a book. `analytics.py` calls no model:
it prices the holdings, the benchmarks and the exchange rates in one batched
Yahoo download (`yahoo/screen.daily_bars`), converts everything into the review
currency, and measures health, concentration, the groups that move together
(weekly returns, Sydney-type closes moved back a session), risk, performance
against benchmarks and a blend of the book's markets, and each holding's trend,
weekly setup and fundamentals (reusing the screener's `price_factors`,
`_structure` and `fundamentals`). `advisor.py` builds an evidence pack per
holding, asks a model for a typed `PositionReview` of each (a few side by side,
each in a copy of the run's config context), then one `PortfolioPlan` call over
all of them; `size_orders` turns target weights into units and cash, so no
arithmetic is asked of the model.

In the console a review is a row in `portfolio_reviews` (parameters, the book
snapshot, progress, analytics and advice as JSON). `ReviewService` runs both
steps on worker threads and the page polls; the advice can be asked for with
the review or later. It reads the desk's latest analysis of each holding and the
latest screen from their tables and passes them to the adapter as plain dicts.

## Deployment decision

The console is intentionally local-only, matching the engineering brief. The
frontend and backend have separate containers, both bound to loopback by the
provided Compose file. Redis, Celery, hosted auth, and multi-user ownership are
deferred until the operating model genuinely changes.
