# Testing reference

## Last known results (2026-11-16, uncommitted on `feat/swing-zones-coverage-ibkr`: data reliability + screener)

- Core suite: 1643 passed, 1 skipped. Console suite: 165 passed. Lint, `tsc -b`, `vite build`: clean.
- Live sources (no LLM), `tradingagents sources` / `health.check_sources`: NVDA 18 of 19
  applicable working (only anonymous Reddit refused), NXT.AX 15 of 16, NDQ.AX 10 of 11,
  BTC-USD 12 of 13. Before the change: Reddit 403 after a 60 s wait on every run,
  StockTwits 404 on every ASX ticker, ETF and crypto fundamentals empty, Yahoo's news
  feed dead on yfinance 1.7.0.
- Live runs on the isolated console, Gemini 3.5 Flash-Lite (free tier):
  NVDA dated 2026-11-13 (three days back), news + fundamentals: completed, 20 calls,
  88K tokens in; every tool `ok`, nothing withheld (profile, insiders, consensus,
  prediction markets, SEC filings incl. the 12 Nov officer-departure 8-K).
  NDQ.AX dated today, sentiment + fundamentals: the analysts finished (the
  fundamentals analyst called only `get_fund_profile`; social sources tallied), then
  the deep model (Gemini 3.8 Flash) answered 503 "high demand" and the run was stopped.
- Screener live: ASX 200 swing in ~8 s (187 of 198 screened), ASX 200 long-term ~16 s
  cold, US ETFs, crypto top 50 (29 of 50 have Yahoo prices), custom mixed list, and
  US large caps as of 2026-07-31: top-20 median +6.8% over 63 sessions against a
  universe median of +2.4% (one sample). Triage of 6 ASX candidates: one call, 6.5K
  tokens in; it passed on RWC.AX for its takeover scheme.
- UI checked headless at 1500 px and 390 px: Screener form and history, a screen with
  regime, shortlist and row detail, the past-dated outcome table, Settings → Data
  sources with a check of NXT.AX, the check under the ticker on the analysis form.
- Docker console rebuilt (project `tradingagents`, `WITH_CLAUDE_CODE=1`, no 8765
  publish, `TZ=Australia/Sydney` now in `.env`): health, 31 runs kept, Claude Pro
  ready, the source check 15 of 16 for NXT.AX from inside the container. One ASX 200
  swing screen with the triage on the Claude plan (Haiku 5.5, low effort, 4
  candidates): one call, 7.9K tokens in, typed picks returned. Its write-up noticed
  that every "next earnings" date was in the past, which was Yahoo's last-report
  date shown as the next one: fixed in `engine._earnings_date`.
- Not run: the Reddit Data API and Finnhub paths against the live services (no keys),
  and a four-analyst run on the Claude plan with the new tools.

## Earlier results (2026-11-09, uncommitted on `main`: weekly/monthly zones, analyst coverage, IBKR Flex)

- Core suite: 1532 passed, 1 skipped. Console suite: 128 passed. Lint, `tsc -b`, `vite build`: clean.
- Live Yahoo (no LLM): `get_price_structure` on PLTR, NXT.AX, BTC-USD, SPY and
  `get_analyst_coverage` on PLTR (today and 2026-08-04), NXT.AX, SPY/BTC-USD (no
  coverage) read as expected. UI checked headless at 1440 and 390 px on seeded
  runs (weekly/monthly/daily zones, stance banner, key thresholds, IBKR error
  path).
- Live on the Claude Pro plan (Docker console, rebuilt): RKLB backtest 3 Aug /
  1 Sep / 30 Sep 2026, Opus deep + Sonnet quick, all analysts, 1+1 rounds:
  15-16 calls and ~210K tokens in per cell (≈ $1.16 at API prices). Every cell
  served get_price_structure, get_analyst_coverage, statements and news; past
  dates withheld the profile/insiders/odds. Decisions Hold (wait for
  pullback), Underweight (take profit), Hold, into a −15…−25% slide; the
  Underweight's sells replayed at −2.5% vs −15.1% holding. It exposed the
  settle crash and the stance/replay fixes in commit 8e2c942. Not yet run: a
  real IBKR Flex statement (no token saved).

## Earlier results (2026-11-03, `main`: v0.7.1 merge + data-reliability work)

- Core suite (`tests/`): 1489 passed, 1 skipped (macOS included, nothing deselected).
- Console suite (`backend/tests/`): 98 passed (1 opt-in integration test deselected).
- `ruff check .`: clean. Frontend `tsc -b` and `vite build`: clean.
- Live on the Claude Pro plan: FCX dated 2026-07-30, news + social analysts only,
  haiku quick / sonnet deep, effort low: 11 calls, ~96K in / 28K out (≈ $0.11 at
  API prices). News came from Google News (Q2 beat, soft Q3 guide, Grasberg,
  Indonesia export rules) where the same date had returned only placeholders;
  data coverage recorded and rendered.

## Earlier results (2026-10-23, `main` at `f40eebd` + skill/docs)

- Core suite: 1394 passed, 1 skipped (3 macOS-only `test_cache_writes` failures).
- Console suite: 58 passed.
- Live on a Claude Pro plan: one full analysis (11 calls) and a 2-cell backtest
  through the UI (24 calls, ~202K input / 54K output tokens, ≈ $0.18 at API
  prices), both scored and decided against a saved book.
- Docker: both images built with `WITH_CLAUDE_CODE=1`; the console started, found
  the bundled Claude Code 2.1.308, and accepted `CLAUDE_CODE_OAUTH_TOKEN` from
  Settings (no live call made in the container).

Run `scripts/check_all.sh` (or with `PYTHON=...`) to reproduce the first four.

## The suites

| Command | What it covers |
| --- | --- |
| `.venv/bin/python -m pytest tests` | upstream + fork core: providers (incl. `test_claude_plan_provider.py` with a fake `claude`), CLI, graph end-to-end with scripted models, dataflows |
| `.venv/bin/python -m pytest backend/tests` | console: adapter (mocked graph and `test_adapter_graph.py`, the **real graph offline**), API lifecycle, backtests (faked analysis/settlement), holdings, plans, migration of an old DB, charts, costs, dev launcher |
| `TRADING_CONSOLE_RUN_INTEGRATION=1 ... -m integration` | opt-in live test with a local Ollama model |
| `cd frontend && npx tsc -b && npm run build` | types and bundle |

Isolation rules the suites rely on:
- `tests/conftest.py` blanks `TRADINGAGENTS_*` vars, blocks sockets, puts results
  and caches in temp dirs, and sets dummy API keys (so `ANTHROPIC_API_KEY` is
  present — handy for proving it is stripped).
- `backend/tests/conftest.py` sets `TRADING_CONSOLE_DATA_DIR` and
  `TRADING_CONSOLE_REPORTS_DIR` to temp dirs (otherwise tests write into the
  repo's `reports/`) and resets the launch rate limiter per test.
- The package loads the developer's `.env` on import: pin `max_debate_rounds`,
  provider and the like in any test that counts calls or sections.
- Background work in `TestClient`: poll the API until the job's status changes
  (`_wait` in `test_backtests.py`); don't sleep a fixed time.

## Fakes worth reusing

- **Fake Claude Code** (`tests/test_claude_plan_provider.py::FakeClaude`): a
  Python script with a shebang to the test interpreter, pointed to by
  `TRADINGAGENTS_CLAUDE_CLI`; it logs each call (argv, stdin, system prompt, cwd,
  `ANTHROPIC*`/`CLAUDE*` env) and replays queued JSON results. Helpers:
  `answer()`, `structured()`, `failure(result, status)`.
- **Scripted graph model** (`backend/tests/test_adapter_graph.py::ScriptedModel`
  and the `offline` fixture): every bound tool called once, fixed structured
  outputs, all vendors answered locally — drives the real `TradingAgentsGraph`
  through the adapter in about a second.
- **Faked analysis/settlement** (`backend/tests/test_backtests.py`): writes real
  memory-log entries and outcomes, so the backtest service, scoring and API are
  exercised without a model.

## Live tests on the Claude plan (spend the user's usage deliberately)

From the repo root with the ≥3.11 venv:

```python
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph.trading_graph import TradingAgentsGraph
config = {**DEFAULT_CONFIG, "llm_provider": "claude", "quick_think_llm": "claude-haiku-5-5",
          "deep_think_llm": "claude-sonnet-5-5", "max_debate_rounds": 1, "max_risk_discuss_rounds": 1,
          "anthropic_effort": "low", "checkpoint_enabled": False}
state, rating = TradingAgentsGraph(["market"], config=config).propagate("NVDA", "2026-09-15")
```

Set `TRADINGAGENTS_RESULTS_DIR`, `TRADINGAGENTS_CACHE_DIR` and
`TRADINGAGENTS_MEMORY_LOG_PATH` to a scratch dir first so the user's
`~/.tradingagents` memory log is untouched. Check the reports for date leakage:
`grep -iE "stale|today's date|current date"` should find nothing in a past-dated
run. Probing one model costs a few hundred cached tokens:
`claude_code.complete("Reply with OK.", system="Answer briefly.", model=...)`.

## Driving the UI

`chromium-cli` and Playwright browsers are not installed here; use
`playwright-core` with the installed Chrome:

```bash
mkdir -p <scratch>/pw && cd <scratch>/pw && npm init -y >/dev/null && npm i playwright-core
```

```js
import { chromium } from "playwright-core";
const browser = await chromium.launch({ executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" });
const page = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on("response", (r) => { if (r.status() >= 400) errors.push(`${r.status()} ${r.url()}`); });
await page.goto("http://127.0.0.1:5175");
await page.waitForSelector("text=Your signal archive");
await page.click('nav button:has-text("Backtests")');
await page.screenshot({ path: "shot.png" });          // fullPage: true distorts the fixed sidebar
console.log(errors); await browser.close();
```

Selectors that work: nav buttons by text; form fields as
`label:has-text("Quick model") select`; holdings inputs by `aria-label`
(`Ticker`, `Quantity`, `Average price`); `.heat-cell`, `.cell-detail`,
`.plans-card`. Use `fill`/`selectOption` (React controlled inputs). A console 404
for `/favicon.ico` is expected (no favicon). Read the screenshots, and check the
backend log in `STATE_DIR` for tracebacks.

## Docker checks without touching the user's stack

Build under a test tag and run on a spare port with a throwaway volume:

```bash
docker build -f backend/Dockerfile --build-arg WITH_CLAUDE_CODE=1 -t signaldesk-backend:test .
docker run -d --name sd-test -p 127.0.0.1:8767:8000 -e TRADING_CONSOLE_HOST=0.0.0.0 \
  -e CLAUDE_CONFIG_DIR=/app/backend/data/claude-code -v sd-test-data:/app/backend/data signaldesk-backend:test
curl -s http://127.0.0.1:8767/api/health; curl -s http://127.0.0.1:8767/api/config/subscriptions/claude
docker exec sd-test python -c "from tradingagents.llm_clients import claude_code as c; print(c.find_cli())"
docker rm -f sd-test && docker volume rm sd-test-data && docker rmi signaldesk-backend:test
```

A container that exits at start-up: read `docker logs`. The 2026-10-23 failure
(Starlette 1.x pulled in by the Agent SDK's `mcp`) is the pattern to expect when
dependencies are installed in more than one pip resolution.
