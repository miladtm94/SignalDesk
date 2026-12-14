# TradingAgents upstream upgrade procedure

The web adapter is verified against **TradingAgents v0.7.1**. The backend image
installs the package from this repository so the core and console cannot drift
to different versions.

## Data reliability and the screener (2026-11-16)

No upstream release was merged; these are fork changes to keep in mind at the
next one.

- **yfinance 1.8.0 is required.** Yahoo retired the news endpoint 1.7.0 reads,
  which then raised "Yahoo Finance is currently down" for every symbol, so the
  Yahoo news vendor was dead. `pyproject.toml` asks for `>=1.8.0`.
- **`live_data_grace_days`** (config, default 0): `date_window.is_historical`
  treats a run dated inside it as live. Upstream's strict behaviour is the
  default; the console sets 4 for an analysis launched by hand and 0 for a
  backtest cell. A new config key changes the checkpoint signature, so runs
  stopped before this change restart instead of resuming.
- The sentiment analyst imports its fetchers from `dataflows/social.py`, which
  keeps upstream's names and signatures. If upstream changes those signatures,
  change the wrappers to match.
- `vendors/reddit_api.py` calls upstream's private `reddit._fetch_subreddit_rss`
  for the anonymous feed and treats an ImportError as "unavailable".
- `vendors/sec_filings.py` uses `sec_edgar.cik_for` and `sec_edgar._user_agent`.

## v0.7.1 migration (2026-11-03)

- Merged v0.7.1 without conflicts; the adapter needed no change (`settle_pending`,
  `iter_grid`, `summarize` and the run lifecycle kept their interfaces).
- `PortfolioContext.render` now writes one line per holding of the analyzed
  instrument (broker spellings such as `BTCUSDT` match `BTC-USD`), so
  `ConsolePortfolio.render` adds each line's currency line by line.
- SEC EDGAR statements are one row per period; upstream's macOS test fixes make
  the whole core suite pass on macOS (`check_all.sh` no longer deselects tests).
- `/api/health` reads the version from the code (`adapter.core_version()`): an
  editable install keeps the metadata of the version it was installed at.
- Fork fixes to upstream files made with this merge (see the table): Google News
  search as the first news vendor, the analyst report kept when a model writes it
  beside its last tool call, and the indicator label for a session not yet closed.

## v0.7.0 migration (2026-10-23)

- Merged v0.5.2, v0.6.0 and v0.7.0. Upstream now needs Python 3.11+ and pandas 3;
  `make venv` refuses an older `.venv`, and the backend image runs Python 3.13.
- Imports moved: `load_ohlcv` to `dataflows.vendors.yahoo.ohlcv`,
  `normalize_symbol` to `dataflows.symbols`.
- Streaming moved to `stream_run()`: analysts now run in parallel subgraphs and
  each analyst's report arrives on its own, so chunks are merged as the CLI does.
- The debate states no longer carry `judge_decision`. The Research Manager
  section now reads `investment_plan` and the Portfolio Manager section
  `final_trade_decision`; without this both sections silently disappeared.
- `process_signal()` was removed; the rating comes from `run_rating()` and
  `record_decision()` writes the state log itself.
- `_get_provider_kwargs()` was removed; the console's request timeout is applied
  by wrapping the tier-client factory (`create_tier_client`).
- The console's JSON state logs went to `reports/<TICKER>/` because
  `results_dir` was derived from the report directory; they now go to the data
  directory's `results/` as documented.
- `pydantic` is pinned to 2.12.5, which upstream's `google-genai` requires.
- New console features: the `claude` (Claude plan) provider, holdings, run
  stop/resume, and backtests. `backend/tests/test_adapter_graph.py` runs the real
  graph through the adapter offline and catches state-name regressions like the
  one above.

## Upstream files this fork changes

Expect merge conflicts here; keep both sides.

| File | Why |
| --- | --- |
| `tradingagents/llm_clients/claude_code.py`, `claude_client.py` | The `claude` provider (fork-owned files) |
| `tradingagents/llm_clients/factory.py` | Routes `claude`; `EFFORT_PROVIDERS` sends `anthropic_effort` to it |
| `tradingagents/llm_clients/api_key_env.py`, `validators.py`, `model_catalog.py` | Registers `claude` (no key, any model ID, its model list) |
| `cli/prompts.py` | `PLAN_PROVIDERS`, the Claude entry under "Subscription", its pre-run sign-in check; the shared output-language list |
| `cli/main.py` | `login claude` / `logout claude` |
| `cli/selections.py` | The effort question for `claude` |
| `tests/test_chatgpt_provider.py`, `tests/test_cli_commands.py` | The Subscription submenu lists Claude; `claude` is now a valid plan, so the invalid-plan example is `gemini` |
| `tradingagents/output_languages.py` | Shared CLI/console language list (fork-owned file) |
| `tradingagents/dataflows/vendors/yahoo/common.py` | `hide_yfinance_inplace_deprecations()`: silences pandas 3.1's `inplace` deprecation raised inside yfinance 1.7.0; drop it once yfinance stops using `inplace`. `yf.config.network.retries = 2`: yfinance retries a timed-out or dropped request only when told to (default 0), so one stall on a slow link failed it |
| `tradingagents/memory/settlement.py`, `tests/test_memory_log.py` | `is_due()` split out of `fetch_returns`; a pass stops asking for prices once the vendor cannot be reached (`Settlement.outage`, carried across tickers by `settle_all_pending`), so an outage costs one timeout, not one per decision; the log line says the decision stays pending |
| `tests/test_yahoo_rate_limit.py` | A timed-out request is retried twice, then fails |
| `tradingagents/dataflows/vendors/google_news.py` | Google News search vendor for company and market news over any date window (fork-owned file) |
| `tradingagents/dataflows/router.py` | Registers `google_news` for `get_news` and `get_global_news`, and `stockanalysis` for `get_fundamentals` and the three statements |
| `tradingagents/default_config.py` | `news_data` defaults to `google_news,yfinance`: Yahoo's feed holds only recent items, so a past run had no news; `fundamental_data` ends with `stockanalysis` as the last resort |
| `tradingagents/dataflows/vendors/stockanalysis.py`, `tests/test_stockanalysis.py` | Fork-owned: the StockAnalysis fallback (robots.txt checked, 3 s between requests, 6 h cache, today only) |
| `tests/test_dataflows_config.py` | Asserts the new `news_data` and `fundamental_data` defaults (the news chain as the environment gives it) |
| `tradingagents/agents/analysts/sentiment_analyst.py` | The news block's heading no longer names Yahoo (the block names its source) |
| `tradingagents/agents/analysts/turn.py` | `_report`: a report written beside the last tool call is kept when the final reply only points back to it |
| `tradingagents/dataflows/vendors/yahoo/market.py` | A day after the newest bar reads "no closed session yet", not "weekend or holiday" |
| `tradingagents/dataflows/vendors/polymarket.py` | A network that intercepts the host (Australian ISPs answer for Polymarket with `block.acma.gov.au`'s certificate) pauses the vendor for 15 minutes after one failure; its failures start with `DATA_UNAVAILABLE` so data coverage reads them as unavailable |
| `tradingagents/agents/schemas.py` | `Tranche` and `tranches` on `TraderProposal` and `PortfolioDecision` (plus the PM's `stop_loss`), rendered as a fixed **Position Plan** table; `SCALING_GUIDANCE` and `POSITION_PLAN_OUTPUT` prompt text; `ExecutionStance` and the PM's optional `action_now`, rendered as `**Action Now**` after the rating (`STANCE_DESCRIPTION`) |
| `tradingagents/agents/trader/trader.py`, `tradingagents/agents/managers/portfolio_manager.py` | Ask for the scaled plan (Buys as a share of available cash, Sells as a share of the position); the PM finalises the trader's tranches and states the Action Now; the trader places Buys in the weekly/monthly buy zone and, for an extended leader, pairs them with a Buy that fills without a pullback (a close above resistance or a starter) |
| `tradingagents/agents/analysts/market_analyst.py` | Offers `get_price_structure`; closes the report with the daily/weekly/monthly trend regime, the swing pattern and a table of the buy zone, take-profit zones, trigger and invalidation |
| `tradingagents/agents/analysts/fundamentals_analyst.py` | Offers `get_analyst_coverage` and asks for the beat/miss record, estimate revisions and the consensus target's distance |
| `tradingagents/agents/signaldesk_strategy.py` | Fork-owned: the caller's strategy and long-only rule, appended to the instrument context by the console's graph subclass (no upstream prompt changes) |
| `tradingagents/agents/signaldesk_tools.py`, `tradingagents/dataflows/price_structure.py`, `tradingagents/dataflows/vendors/yahoo/street.py` | Fork-owned: the two tools, the weekly/monthly structure engine (also drawn by the console's chart) and Yahoo analyst coverage. They call their modules directly, not through `router.py`, so the router stays upstream's |
| `tests/test_price_structure.py`, `tests/test_analyst_coverage.py` | Fork-owned tests of the above |
| `tests/test_structured_agents.py`, `tests/test_polymarket.py` | The trader names the plan it did not give; the blocked-host pause |
| `tradingagents/dataflows/date_window.py`, `tradingagents/default_config.py` | `live_data_grace_days` and `is_historical`'s live window, `in_live_window`, `live_window_note`; `news_vendor_chain()` adds `finnhub` to `news_data` when its key is set; the `TRADINGAGENTS_LIVE_DATA_GRACE_DAYS` override |
| `tradingagents/agents/context.py` | The instrument context says a fund is a fund (Yahoo's quote type), and tells a run dated inside the live window which figures are today's |
| `tradingagents/agents/analysts/sentiment_analyst.py` | Imports its social fetchers from `dataflows/social.py`; the prompt describes Bluesky posts, Reddit mention counts and the Australian subreddits |
| `tradingagents/agents/analysts/fundamentals_analyst.py` | Offers `get_company_filings`, `get_fund_profile` and `get_crypto_profile`, and asks for the tools that fit the instrument |
| `tradingagents/dataflows/router.py` | Registers `finnhub` for `get_news` and `get_insider_transactions` |
| `tradingagents/dataflows/vendors/google_news.py` | Drops quote pages from the headlines; `article_summaries` adds what the articles say (fork-owned file) |
| `tradingagents/dataflows/{fetch,coverage,social,health}.py`, `vendors/{apewisdom,bluesky,reddit_api,finnhub,crypto_market,sec_filings}.py`, `vendors/yahoo/{funds,screen,lookup}.py` | Fork-owned: shared HTTP and cache helpers, the outcome recorder, the social wrappers, the source check, and the new sources |
| `tradingagents/screener/` | Fork-owned: universes, the ranking engine and the shortlist triage |
| `cli/signaldesk_commands.py`, `cli/main.py` | Fork-owned `screen` and `sources` commands; `main.py` only registers them |
| `tests/test_live_window.py`, `test_social_sources.py`, `test_instrument_profiles.py`, `test_news_summaries.py`, `test_screener.py`, `test_data_health.py` | Fork-owned tests of the above |
| `pyproject.toml` | The `claude` extra (Agent SDK's bundled Claude Code); `yfinance>=1.8.0` |
| `Dockerfile`, `docker-compose.yml` | `WITH_CLAUDE_CODE` build arg, `CLAUDE_CONFIG_DIR`, console services |
| `README.md`, `.env.example`, `Makefile` | Fork documentation and targets |

## Before changing the pin

1. Read the upstream `CHANGELOG.md` between the currently recorded version and
   the target version.
2. Diff `tradingagents/default_config.py`; update exposed configuration keys and
   provider/vendor discovery without adding a frontend provider catalog.
3. Diff `tradingagents/agents/state.py`; update `_SECTION_SOURCES` in the adapter
   for any renamed or newly structured state fields.
4. Diff `tradingagents/agents/schemas.py` and the manager/trader nodes; update
   structured decision persistence without parsing rendered markdown.
5. Inspect `TradingAgentsGraph`, `Propagator`, `stream_run`, the checkpointer,
   `tradingagents/backtest.py`, `tradingagents/portfolio.py` and
   `tradingagents/memory/`. `ConsolePortfolio` (adapter) subclasses upstream's
   `PortfolioContext`/`Position` and edits the `", average price {:,.2f}"` text of
   its `render`; if upstream changes that wording or starts calling more than
   `render`/`fingerprint`, update it (the holdings tests fail when it no longer
   applies). Keep version-sensitive calls inside the adapter and
   prefer the graph's public lifecycle helpers over assembling state manually.
6. Diff the LLM client registry (`factory.py`, `openai_client.py`'s
   `SIGNED_IN_PROVIDERS`) and the CLI provider menu; keep `claude` registered.
7. Run the upstream suite, `backend/tests` (including the offline real-graph
   test), the frontend build, then the opt-in local-model integration test with
   `TRADING_CONSOLE_RUN_INTEGRATION=1`.
8. Run one cheap manual analysis with checkpointing on, stop it after at least
   one section, resume, and verify the event sequence and report tree. Run a
   two-cell backtest and check that it settles and scores.
9. Record the target tag, date, migration notes, and any fallback behavior in
   this document before merging the bump.

If granular streaming breaks, the adapter is required to emit a
`streaming_degraded` event and fall back to blocking `propagate()` rather than
lose the run entirely.
