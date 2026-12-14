# Known issues, open questions and next improvements (as of 2026-11-16)

Verify an item still applies before acting on it; strike it here when fixed.

## Known issues and limits

1. **Structured decision fields are mostly empty.** Upstream renders the Trader's
   and Research Manager's typed outputs to markdown before they reach state, so
   `decisions.action/entry_price/stop_loss/price_target/time_horizon/confidence`
   stay null (the dashboard's "Trader action" shows "—"). Only the PM rating is
   typed (`final_rating`). The chart's levels come from explicit labels in the
   markdown (`services/charts.py`, display only), named for the rating's side and
   dropped when on the wrong side of the entry. Proper fix: an upstream change
   that keeps `*_structured` state values; the adapter already reads them.
2. **Plan-limit wording is unverified.** `claude_code._LIMIT` was written from
   known Claude Code messages; no real limit has been hit yet. When one happens,
   confirm the run fails as `ClaudeUsageLimit` and a backtest stops with
   "Resume once it resets".
3. **`claude auth status` does not validate `CLAUDE_CODE_OAUTH_TOKEN`.** In Docker
   a dummy token reported "signed in"; a bad token only shows at the first call
   (as a sign-in error). Fine, but the Settings badge can be optimistic.
4. **FastAPI is pinned at 0.115.6**, so Starlette must stay < 0.42. Anything that
   wants Starlette 1.x (the Agent SDK's newest `mcp` does) must be resolved in
   the same pip run. Upgrading FastAPI/uvicorn (and re-running the console suite)
   would remove the trap.
5. **The user's Docker console runs pre-v0.7 code** until rebuilt
   (`docker compose up --build web-backend web-frontend`; add
   `WITH_CLAUDE_CODE=1` and a `CLAUDE_CODE_OAUTH_TOKEN` for the Claude plan).
6. **Backtests run one cell at a time**, and each cell is a full run (2–5 min).
   Capped at 60 cells. No export, no comparison between sweeps.
7. **Holdings is a single book per console** (Docker and `make web-dev` keep
   separate databases; Export/Import moves it). Each position has a currency;
   P/L is per instrument in that currency (no FX conversion, no totals); quotes
   are fetched one ticker at a time (12 holdings take ~20 s).
8. **Usage cost is a midpoint estimate** across quick/deep models (callbacks do
   not say which tier made a call).
9. **The ChatGPT plan's models** are "Custom model ID" only in the console; the
   CLI lists them live with `chatgpt_auth.list_models()`.
10. Cosmetic: no favicon (a 404 on every page load); `pytest-asyncio` warns
    about the unset fixture loop scope in `backend/tests`.
11. Untested: the Claude provider on Windows (code paths exist: `claude.exe`,
    process groups); an in-container `tradingagents login claude` (the token
    route is the documented one).
12. ~~Three macOS-only failures in `tests/test_cache_writes.py`~~ — fixed in v0.7.1.
13. yfinance 1.7.0 still uses pandas `inplace=True`; the `Pandas4Warning`s are hidden by
    `yahoo/common.hide_yfinance_inplace_deprecations()`. Remove it after a yfinance
    release that stops using `inplace` (check `pip index versions yfinance`).

14. ~~News is headlines only~~ — since 2026-11-16 `article_summaries` adds what
    the window's articles say (Yahoo's feed; Finnhub with a key). Still no full
    article text. Alpha Vantage `NEWS_SENTIMENT` is a premium endpoint on the
    user's key (checked 2026-11-16), so it is not used.
15. **Social data for a past date is Bluesky only.** StockTwits, Reddit and
    ApeWisdom serve recent items; Bluesky search takes `since`/`until`, so
    historical runs and backtest cells get its posts and nothing else social.
16. **Run-to-run variation on a plan.** Claude Code takes no temperature, so the
    same date can still rate differently; data inputs are now stable (cached past
    news, fixed snapshot). Data coverage counts the tool calls only: the
    sentiment analyst fetches its three sources directly and is not counted.
17. **Statements lag the earnings release.** EDGAR serves a quarter once its
    10-Q is filed (~2 weeks after the 8-K press release), and 10-K years have no
    Q4 column (Q4 = FY − 9M is not derived). Between release and filing only the
    news headlines carry the new quarter.

18. **IBKR is holdings only.** The Flex Web Service gives statements (positions,
    cash), not market data; prices still come from Yahoo. IBKR quotes and bars
    would need TWS or IB Gateway running with the API on (`ib_async`), which this
    Mac did not have on 2026-11-09. The Flex sync is tested against IBKR's
    documented XML only: confirm it on the user's real query (it must include
    Open Positions; Cash Report and Account Information are optional).
19. **Research sites.** StockAnalysis is a fallback vendor only (its terms admit
    robots.txt-following crawlers; robots.txt allows /stocks/ and /quote/). Its
    markup can change: `page_tables` reads h1–h3 + table rows, so a redesign
    shows up as NoMarketDataError, not wrong numbers. Seeking Alpha (Alpha
    Picks) is not read: its terms forbid automated access. A paid API (FMP,
    Finnhub) could add point-in-time estimates for past runs.
20. **The stance rules are a cross-check, not a model.** `price_structure._plan`
    is deterministic and explainable. Checked once against outcomes: the RKLB
    backtest of 2026-11-09 (3 Aug, 1 Sep, 30 Sep 2026; Opus/Sonnet, all
    analysts) — the agents rated Hold/Underweight/Hold into a −15…−25% slide, the
    old rules said "in the buy zone" each time; the momentum filter and the 3%
    cap fixed that without changing PLTR/SPY/NVDA reads. Three cells on one
    stock is anecdote: a stance-hit-rate backtest metric over many tickers is
    the real calibration.
21. **Backtest horizon.** Upstream settles each cell over 5 trading days; the
    swing/investing plans here play out over weeks. A 20/40-session outcome (as
    the evaluation script in the 2026-11-09 session computed) would score them
    on their own horizon.

22. ~~Reddit needs a key~~ — Reddit answered the user's application (2026-11-23):
    it no longer accepts public Data API requests and registers apps only on its
    Developer Platform (Devvit apps run inside Reddit, they do not read it from
    outside). The OAuth route was removed; posts come only when the anonymous
    feed answers (403 from this network), and ApeWisdom's mention counts plus
    Bluesky carry the social read. A licensed Reddit feed would be the only way
    back to post text.
23. **ASX announcements are not read.** ASX's website terms forbid "any spider,
    screen scraper, robot" (terms updated 25 May 2026); its Markit Digital
    endpoints answer without a key and are deliberately unused. An ASX company's
    price-sensitive announcements reach a run only through news. A licensed feed
    (ASX ComNews, Morningstar, EODHD) would be the way in.
24. **Crypto beyond the majors.** Yahoo spells many coins with a numeric suffix
    (`SUI20947-USD`), so `<SYM>-USD` finds no prices for about a third of the top
    50; the screener leaves those out and says so, and drops a symbol whose
    Yahoo price is far from CoinGecko's (another coin with the same ticker).
    Upstream's `_CRYPTO_BASES` also lists only 11 coins for symbol clean-up.
25. **The screener's limits.** The universe is today's listings (survivorship in
    past-dated checks); fundamentals have no history, so a past long-term screen
    is price-only; percentiles are across the whole universe, not within a
    sector, so one hot sector (gold miners on the ASX in Nov 2026) can fill a
    long-term list; listed investment companies rank as companies; the ETF lists
    are curated by hand in `universe.py`. One past date is one sample: nothing
    yet runs the validation over many dates.
26. **Gemini's free tier** allows 15 requests a minute per model; four analysts
    in parallel exceed it and the run fails with RESOURCE_EXHAUSTED. Not a data
    problem. The console's default of one retry makes it fatal; a per-provider
    request pacer would fix it.
27. **Docker's clock is UTC.** Before late morning in Australia a run dated
    "today" is refused as in the future unless `.env` sets `TZ`. Documented;
    the compose file does not set it.

28. **Calibration (2026-11-23).** The first track record over the Docker console's
    50 runs (26 Aug–23 Nov 2026, mostly Opus, one falling market): directional
    hit rate 39–45% at 5/10/20/40 sessions with backtest cells included; bullish
    calls averaged −2.8% alpha at 5 sessions; 16 of 23 bearish calls were on
    names not held (now handled by the strategy block and "Your move"); the
    PM never rated Buy; UBER on the same date and book came out Overweight and
    Hold. "High conviction" (views agree) was right 35% at 5 sessions: agreement
    is not accuracy. The signal weights are a display convention, not fitted.
    Fitting them needs a larger sample: run position-strategy backtests over
    many tickers and compare signal buckets with the Track record.

28a. **Why screened leaders became "no action" (2026-12-14).** Over 82 Docker runs the PM
    never rated Buy (33 Underweight, 20 Hold); screened picks came back "Avoid" or
    "Overweight — wait for pullback". Causes found in the reports: gates stacked on every
    plan (wait for FOMC and CPI, read an 8-K, confirm the price), reward measured only to the
    prior high (a leader near its high looks 1:1), the trader's rule to buy only in the buy
    zone, and five-session memory lessons that all said "wait for confirmation". Five of eight
    failed runs were the Claude plan's 5-hour or weekly limit (Opus, four analysts).
    A walk-forward replay of the swing screen (35 half-monthly dates Jun 2025–Oct 2026, US
    large, US mid, ASX 200; scratch scripts, not in the repo): top 5% beat the universe median
    by +1.8% at 21 and +3.0% at 42 sessions, nothing at 5; "wait_pullback" names in the top 25
    did +1.65% at 21 sessions against +0.21% for "buy_zone"; on the top 10, a pullback limit
    filled 35% of the time (+0.56% per signal) against buy now +1.24% and a buy on a close
    above the trigger +1.55%, best or near-best in every market and period. The setup
    component's rank IC was slightly negative, the distance above the 50-day positive (t 2.5).
    Changed: swing weights .45/.30/.10/.15, the trader pairs a pullback Buy with one that
    fills without a dip, the stretched stance names a breakout or starter, the triage no
    longer sends a name to Watchlist for being extended, and swing/position strategy blocks
    carry a decision discipline (`signaldesk_strategy.DISCIPLINE`). Survivorship (today's
    listings) inflates every absolute figure; the comparisons are the point. Not yet checked
    live: whether the deep runs now act more often and better.

29. **Bare coin codes (fixed 2026-11-23).** `BTC`, `ETH` and `XRP` are funds on
    Yahoo; the Aug–Oct BTC backtest in the Docker console analysed the Grayscale
    Bitcoin Mini Trust ETF (its reports say so). `yahoo/lookup.py` now resolves
    a run's ticker at launch (crypto + bare code → `BTC-USD`; no prices → 400)
    and Holdings flags coin holdings filed under a fund's code. Those old BTC
    cells keep the ETF's data: rerun the sweep on `BTC-USD` to use it.

30. **Phone-width sidebar residue (seen 2026-11-27).** At 390 px, after opening and closing the menu, the
    sidebar's Settings link and a dark sliver of the sidebar show mid-page on every view (Screener,
    Portfolio review). Pre-dates the review page; the two `@media(max-width:650px)` sidebar rules in
    `styles.css` (lines ~31 and ~56) fight.
31. **Portfolio review limits.** Trailing returns are today's holdings carried back (no trade history);
    fund exposure is read from the fund's name; tax lots are unknown, so the plan only says to check
    holding periods; at most 30 holdings are reviewed one by one.

## Ranked ideas

| # | Idea | Why it matters | Sketch |
| --- | --- | --- | --- |
| 0 | **Point-in-time valuation** (the earnings-release half is done: `get_company_filings`) | Past runs have no P/E. | P/E from EDGAR shares × the as-of close and TTM EPS as filed. |
| 0a | **Walk-forward validation of the screen** (done once by hand on 2026-12-14, see 28a; not yet in the app) | One past date says little about whether the ranking has an edge. | Run `run_screen(as_of=…)` over 12–24 month-ends per universe, pool the 21/63-session edge and hit rate, show it on the Screener page; add the weekly stance's hit rate (issue 20). |
| 0b | **Sector-neutral ranks and a sector cap** | One sector can fill a long-term shortlist. | Percentile within sector for quality/value (sector is in the profile), or cap names per sector in the top N. |
| 0c | **Analyse the shortlist in one action** | Each candidate is launched by hand. | Needs the run queue (idea 3): "Analyze the Research-now picks" queues them one at a time. |
| 0d | **Scheduled screens** | A weekly screen is the natural rhythm for a swing trader. | A cron-like setting that runs a saved screen and marks new entrants since the last one. |
| 1 | ~~**Outcomes for live runs**~~ — the Track record (Overview) scores every run at 5/20/60 sessions. Left: a calibration view (hit rate by signal bucket) once there are 100+ calls. | The history shows ratings but never whether they were right. | The live memory log already settles past decisions (alpha vs benchmark). Read it in the adapter (`backtest_outcomes` works on any log), join on ticker+date, show realized alpha/hit in the run table and run view; add a "Settle past decisions" action (`settle_all_pending`). |
| 2 | **Backtest export and comparison** | Results leave the app only as screenshots. | CSV/Markdown export of cells + scores; a compare view of two sweeps (same tickers, different models/depth). |
| 3 | **Run queue with a concurrency limit** | Several runs at once on a Pro plan hit its limits faster and contend for Claude Code slots. | Queue launches in the orchestrator, limit per provider, show queue position. |
| 4 | **Upgrade FastAPI/uvicorn** | Removes the Starlette pin trap (issue 4). | Bump pins, run console suite and a live smoke. |
| 5 | **Parallel backtest cells (opt-in)** | Faster sweeps for API-key providers. | N workers in `_sweep`; keep 1 for plans; cells of one ticker stay ordered (memory lessons). |
| 6 | **Live ChatGPT plan model list** | Parity with the CLI. | Adapter calls `chatgpt_auth.list_models()` with a cache; fall back to custom. |
| 7 | **Multiple named books** | Separate accounts or strategies. | `portfolios` table, picker in forms; snapshot stays per run. |
| 8 | **Notify when a long job ends** | Backtests take many minutes. | Browser Notification API from the polling loop. |
| 9 | **Favicon and small polish** | Clean console. | `frontend/public/favicon.svg` + link in `index.html`. |
