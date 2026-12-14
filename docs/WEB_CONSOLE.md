# Signal Desk web research console

Signal Desk is a single-user, local-first web layer over TradingAgents. It is a
research notebook, not an execution engine: it starts analyses and backtests,
preserves each agent section as it arrives, records the exact model
configuration, and makes past calls easier to annotate, compare and score.

## Local setup

The web console has its own dependencies so the upstream package remains
untouched. TradingAgents needs Python 3.11 or later; `make venv` refuses an
older `.venv` and says how to recreate it.

```bash
make install web-install
make web-dev
```

The single `make web-dev` process starts and supervises both the backend and
frontend. Press Ctrl+C once to stop both. Open `http://127.0.0.1:5174`. The API listens only on
`http://127.0.0.1:8765` by default. API keys can be supplied through the
existing environment variables or saved from Settings; saved values are
encrypted in the console data directory and only their final four characters
are returned.

For backend-only development, run `make web-backend`. When the Docker console
already holds the default ports, move the development pair:
`TRADING_CONSOLE_PORT=8766 TRADING_CONSOLE_FRONTEND_PORT=5175 make web-dev`
(the frontend's `/api` proxy follows the backend port).

For a containerized local deployment:

```bash
docker compose up --build web-backend web-frontend
```

Open `http://127.0.0.1:4173`.

## Running on a Claude or ChatGPT plan

Settings → Subscriptions shows whether each plan is ready, and the provider
picker lists them as "Claude plan" and "ChatGPT plan". A plan-billed run shows
"Billed to plan" instead of a dollar estimate; for the Claude plan the run also
records what its tokens would have cost at API list prices.

- **Claude Pro or Max.** Every model call runs through the Claude Code installed
  on the backend's machine (headless, with its tools, MCP servers, plugins,
  hooks and settings off); the console never reads the Claude credential.
  Sign in once in a terminal on that machine with `tradingagents login claude`
  (or `make login-claude`), then press "Check again". `TRADINGAGENTS_CLAUDE_CLI`
  names the executable when it is not on PATH; editors' bundled copies and the
  Agent SDK's (`make install-claude`) are found automatically. Install the SDK
  only through that target: on its own, `pip install ".[claude]"` lets its `mcp`
  dependency upgrade Starlette past what the console's pinned FastAPI supports.
- **In Docker.** Build with `WITH_CLAUDE_CODE=1 docker compose up --build -d
  web-backend web-frontend` to add Claude Code to the image. Then, in Settings →
  Subscriptions, press **Sign in with Claude**, approve on claude.com, and paste
  the code claude.com shows. This is Claude Code's own login running in the
  container: it keeps and refreshes the sign-in in the data volume
  (`CLAUDE_CONFIG_DIR`), so it lasts across restarts and rebuilds, and the console
  only passes on the one-time code. Press **Make Claude the default provider** to
  start every new analysis and backtest on it. Alternatively, save a `claude
  setup-token` token as `CLAUDE_CODE_OAUTH_TOKEN` in Settings → Provider
  credentials or `.env`.
- **ChatGPT Plus or Pro.** Sign in with `tradingagents login chatgpt` on the
  backend's machine.

Plan access is for your own use: Anthropic does not allow Claude plan access to
be shared or resold, so do not expose a plan-backed console to other people.

## Holdings

The Holdings page keeps one book: positions (signed quantities, negative for a
short, with an optional average price, the currency it is in and the account
that holds it), free cash per account, and the book currency. A position's currency is filled in from its ticker's
exchange (NVDA in USD, NXT.AX in AUD) and can be changed; the agents read it
("average price 180.00 USD", plus a note when it differs from the cash
currency). The page shows each holding's latest close and unrealized P/L in that
currency, and exactly what the decision agents will read for any ticker.

**Several accounts.** Name each row's account (IBKR, Betashares, CommSec…);
the same ticker may appear once per account. Cash is entered per account in its
own currency, and the book's cash is their total in the **book currency**,
converted at the day's Yahoo exchange rate when the book is saved (the page
shows the rate used; a rate Yahoo cannot give stops the save and says so). The
agents read the total, each account's part ("Cash by account: IBKR 170.00 USD
(about 245.51 AUD); Betashares 100,000.00 AUD") and where each holding of the
analysed ticker sits ("held at IBKR"). A book without accounts is stored and
fingerprinted as before, so earlier runs resume.

The book is saved in the console's database and kept for every later session.
With **Use by default** on (the default for a new book), New analysis and New
backtest start on "Decide against my book"; each launch can still switch to no
portfolio context. Each console keeps its own database (the Docker console in
its data volume, `make web-dev` in `backend/data/`), so **Export** downloads the
book as a JSON file and **Import** loads one into the editor (press Save to keep
it). The same file works with the CLI's `--portfolio`.

**Sync from IBKR** reads the book from Interactive Brokers through the Flex Web
Service, with no TWS or gateway running. In IBKR's Client Portal, open
Performance & Reports > Flex Queries, create an Activity Flex Query with the
**Open Positions** section (and **Cash Report** for your cash; **Account
Information** names the base currency), and turn on the Flex Web Service to get
a token. Save the token and the query's ID in Settings as `IBKR_FLEX_TOKEN` and
`IBKR_FLEX_QUERY_ID`. In the query, select all fields of each section, keep
the format XML, and prefer the Date Format yyyyMMdd (a MM/dd or dd/MM date whose
day and month cannot be told apart is left out of the sync message). The sync
loads stocks, ETFs and crypto into the editor
under Yahoo's symbols (NXT on the ASX becomes NXT.AX, BRK B becomes BRK-B, 700
on SEHK becomes 0700.HK), with each position's cost basis per unit in its own
currency and the cash in the base currency; options, futures, bonds and the
like are left out and listed in a note. Everything it reads is marked with the
account IBKR, and a later sync replaces only those rows and IBKR's cash: rows of
other accounts stay. Rows with no account (from a sync before accounts existed)
are replaced when IBKR lists the same ticker, an unmarked cash figure in IBKR's
currency is replaced by IBKR's cash, and any unmarked row IBKR no longer lists is
named in a note so you can remove it or name its account. Nothing is saved
until you press Save holdings. The token is read-only: it fetches statements
and cannot trade.

Choosing "Decide against my book" when launching an analysis or a backtest
gives the book to the trader, the risk analysts and the portfolio manager; the
analysts and researchers stay position-neutral, as upstream designs them. Three
states stay distinct: no book (no portfolio context), a flat book (saved with no
positions) and a book with positions. Each run stores the exact book it was
launched with, and that snapshot is part of its checkpoint signature, so editing
the book later never changes or resumes a past run with different holdings.

### Accounts at a glance and sorting

The tiles at the top of **Holdings** price the saved book in its currency at
today's exchange rates: **All accounts** (the consolidated book) and one tile per
account (IBKR, Kraken, Betashares, a bank's cash…), each with its value and share
of the book, today's move, unrealised P/L against your average prices, and how
today's holdings did over 1 week, 1 month, 3 months, the year to date and a year.
Every period ends today, so an account holding shares and a coin is measured over
the same span. Rows without an account are grouped under *Unassigned*.

**Refresh prices** reads current prices and exchange rates from Yahoo instead of
the few-minutes cache (Yahoo runs about 15–20 minutes behind an exchange while
it trades). **Auto** repeats it every 1, 5 or 15 minutes while the tab is open
(a hidden tab waits, then catches up when shown); the choice is remembered in
this browser. A failed refresh keeps the last figures and says why.

**How the amounts are worked out.** Every amount in the book's currency is a
price times the exchange rate *of the same day*: worth now is the latest price at
the latest rate; worth at the start of a period is each holding's last close on
that day at that day's rate; *Today* is worth now against each holding's previous
close at that close's rate. So a currency move counts in Today and in 1W–1Y, as it
does in your money. Each rate is the daily median of three readings (the direct
pair, the inverse pair, and the cross through the US dollar), with isolated bad
ticks dropped; when the sources disagree by more than 1% on the latest day the
page says so. An account's period return compares the holdings that had a price
when the period began, so a holding listed since is left out rather than counted
flat. The price you paid has no date, so cost converts at today's rate:
unrealised P/L is the price's gain, not the currency's move since you bought.
**In AUD / Own currency** switches the table's moves (and the sort) between your
money in the book's currency and each price in its own currency, as its chart
shows it. A saved row's P/L is the converted figure; a row you are editing shows
its own P/L only when its average price and its quote share a currency.

**Sort** orders the positions by unrealised P/L %, today's move, 1-week to 1-year
returns, value, ticker, or groups them by **sector** or **account** with each
group's value, share of the book, P/L and today's move. A company is grouped by
its sector, a fund by what it holds (Funds · US shares, Funds · Australian
shares, Funds · International shares, bonds and cash, gold), a coin as Crypto.
The choice is remembered in this browser. Rows you have added or changed sort
last until you save, so a row never jumps while you type.

## Backtests

Backtests → New backtest takes up to 12 tickers, a first and last date and a
step in days. The grid stops at today (as upstream's `iter_grid` does) and is
capped at `TRADING_CONSOLE_BACKTEST_MAX_CELLS` cells (60 by default), because
every cell is a complete multi-agent run.

- Cells run one after another, ticker by ticker and date by date. Each is an
  ordinary console run, without checkpoints, whose live sections, report and
  notes open from the backtest; backtest cells stay out of the analysis history.
- All cells share a memory log of the backtest's own, so the console's live
  memory log is never written to, and a later cell learns only from the sweep's
  earlier decisions whose outcome was known by its date.
- After the last cell, every decision whose holding window has traded is
  settled: entered at the first close after its date, held for
  `holding_period_days` trading days, and scored on alpha against the
  instrument's regional benchmark. A cell too recent to score stays pending;
  "Settle" scores it once the market has traded through its window.
- Stop ends the running cell at its next step; Resume re-runs the stopped,
  failed and unstarted cells and settles again. A backtest interrupted by a
  backend restart becomes resumable.
- Scores come from upstream's `summarize` (decisions, hit rate and mean alpha
  by rating), with the overall and per-ticker figures beside them. They are
  indicative: one sampling per cell, and StockTwits and Reddit serve only
  recent posts, so past cells have no social feed (news comes from Google News
  search, which covers past windows). It is not a portfolio simulation.

## Screener

A full analysis takes minutes and a few hundred thousand tokens per ticker, so
it should go to the names whose numbers already line up. The **Screener** ranks
a whole market first, from prices and fundamentals alone. No model is called, so
a screen is free, takes seconds and gives the same answer every time.

1. **Universe.** US large caps, US mid caps, ASX 200, ASX small and mid caps
   (each asked of Yahoo's screener as it stands today), US ETFs, ASX ETFs, the
   50 largest crypto assets, or **My list** (type tickers, or add your holdings
   or watchlist). A list of your own is ranked against its market's large caps,
   so five tickers still get meaningful percentiles.
2. **Horizon.**
   - *Swing trade* (weeks to months): relative strength 45% (3, 6, 9 and
     12-month returns, the last quarter counted twice), trend quality 30% (price
     above rising 50/150/200-day averages, near the 52-week high), accumulation
     15% (volume on up days against down days) and weekly setup 10% (the same buy
     zone, target and invalidation the chart draws, the reward against the risk,
     volatility tightening). The setup was 25% until December 2026: replayed over
     35 past screens, names in their buy zone did no better than leaders extended
     above it, so it now only breaks ties.
   - *Long-term investment* (a year or more): quality 30% (returns on equity
     and assets, margins, low debt), growth 20%, value 20% (earnings, free cash
     flow and EBITDA yields), momentum 20% (12-month return skipping the last
     month, with the 200-day trend filter) and stability 10%. Funds and crypto
     report no company figures, so theirs is momentum, trend and stability.
3. **Shortlist.** How many candidates to show. Leave **As of** blank to screen
   the latest close.

Every score is a percentile inside the universe screened: 80 means better than
80% of it on that factor, not an absolute grade. A factor a company does not
report is left out of its average, not counted as zero.

**The result** opens with the **market regime**: whether the benchmark is above
its 200-day average and how much of the universe is in an uptrend. The same
setup fails more often in a risk-off market, so read the shortlist with it. Each
row shows the score with its parts as bars, the returns, the weekly setup with
its buy zone, target and stop, and flags: earnings within two weeks, extended
above the 50-day average, below the 200-day, volatile, heavily shorted. Click a
row for everything behind the score. **Analyze** opens the analysis form with
the ticker filled in; **Watch** adds it to your watchlist. A candidate you have
already analysed shows that run's rating.

Left out of a screen, and counted in its note: instruments with under 130
sessions of history, those that trade too little to enter or leave cleanly, and
(for a swing screen) prices held in place, which are usually a stock under a
cash takeover offer.

**Deep research on the shortlist** is the optional second step, with the screen
or afterwards. For each of the top candidates it gathers the numbers, the weekly
setup, fundamentals and consensus, the next earnings date, what a fund holds or
how a coin is positioned, and the last two weeks of news. The deep model reads
all of it in **one call** and returns a triage: *Research now*, *Watchlist* or
*Pass* for each, with a conviction, a thesis, catalysts, risks and a plan that
names the buy zone or trigger and the level that ends the idea. This is where a
strong chart with an officer leaving, a guidance cut or an offering last week
gets caught. It costs about one analyst turn, against the dozen or more calls a
full analysis makes per ticker.

**Checking the method.** Set **As of** to a past date and the screen runs on the
prices known then, then shows what its picks did over the next 21 and 63
sessions against the universe's median. It is a check of the method, not a
signal, and it flatters the method a little: the universe is today's listings,
so anything delisted since is missing. One date is one sample; try several
across different markets. Fundamentals have no history here, so a past-dated
long-term screen ranks on its price factors alone.

From a terminal: `tradingagents screen asx_200 --horizon swing --top 20`, with
`--as-of 2026-07-31` for a past date, `--tickers NVDA,NXT.AX` with the `custom`
universe, and `--research` for the triage.

## Portfolio review

**Portfolio review** works on the book saved on the Holdings page and answers
what a portfolio manager asks of it: how healthy it is, how it has done against
the market, and what to do with every holding. It runs in two steps.

**The numbers** call no model, so they are free and take seconds. Every holding
is priced on Yahoo and converted into one currency (the book's, or the one you
name, e.g. AUD) at the day's rate, with cash in every account converted too.

- **Health**, scored 0–100 and graded A–E from six checks: *concentration*
  (each holding against your limit: a single company or coin, or a fund at three
  times that), *diversification* (the diversification ratio and the largest
  group of holdings that move together), *risk against the market* (volatility
  and worst fall against the blended benchmark), *trend health* (the share of
  the money above its 200-day average), *broken setups* (holdings below their
  weekly invalidation or in an avoid setup) and *cash* (against the band that
  suits your horizon: 10–40% for swing, 5–25% for position, 2–15% for
  long-term). Everything that cost points is listed, serious first, with the
  trend of each market you are in and the VIX.
- **Performance against benchmarks**: the S&P 500, Nasdaq 100, ASX 200, the
  world (ACWI), Bitcoin, and a **blended benchmark** holding each market's index
  in your book's own proportions, over 1, 3 and 6 months, the year to date and a
  year, all in your currency so currency moves count. A chart rebases them to
  100 over the year. Beside it: volatility, worst fall, beta, return per unit of
  risk, tracking error and information ratio, down and up capture, the loss one
  day in twenty exceeds, and the diversification ratio.
- **Where the money is**: by asset class, market, currency and sector, the
  largest holdings, how many equal positions the book behaves like, and the
  **groups that move together** (weekly correlation of 0.7 or more over two
  years). Six tech names and a Nasdaq fund are one bet, not seven.
- **Holdings**: weight against its limit, value, unrealised P/L, 3-month and
  1-year returns against its own benchmark, trend and weekly setup, and each
  holding's share of the book's risk and beta. Click a row for the detail.

A fund is placed where its money is, from its name: NDQ.AX lists in Sydney but
holds the Nasdaq 100, so it counts as US exposure and is measured against QQQ;
VGS is international, AAA is cash. Sydney closes before New York opens, so a
Sydney close mostly prices the New York session before it: correlations, betas
and risk shares are measured on weekly returns with Sydney (and other early
markets) moved back one session.

The trailing returns are **today's holdings carried back** over each window, not
your own record: the console knows positions, not trades. Your cost-basis P/L is
the record of what you paid, converted at today's rate.

**Expert advice** is the second step, with the review or afterwards. For each
holding it gathers the numbers above, the weekly setup, fundamentals and
consensus, analyst rating changes and the earnings record, what a fund holds or
how a coin is positioned, two weeks of news with article summaries, and what the
desk's last full analysis of it said (from the last 45 days). A model reviews
**each holding on its own**: Add, Hold, Trim or Sell, when (now, at a level, on
a trigger), a target weight, conviction, whether the thesis is strengthening or
breaking, a plan with prices, a stop and a take-profit level, catalysts and
risks. Then a **portfolio manager** call reads every review with the book's
health, performance, the markets, the week's news and your latest screen's
shortlist (from the last 14 days), and writes **one plan**: an order for every
holding in priority order, what the cash and the proceeds should do, the
book's main risks, what to watch, and where to look for what the book lacks.
The trade sizes are worked out from the target weights and today's prices, not
by the model: whole shares, coins to four decimals, and a warning when the plan
spends more than the cash and the sales raise.

- **Your horizon** and **risk profile** (Conservative, Balanced, Growth,
  Aggressive) set the limits every check and every adviser works to.
- **Goals and constraints** go to the advisers in your words ("keep 100K AUD for
  a house deposit", "no more than a third in US tech").
- **Careful** reviews each holding with the deep model; **Faster** uses the
  quick model per holding and the deep model for the plan. A book of N holdings
  takes N + 1 calls (at most 30 holdings are reviewed one by one). On a Claude or
  ChatGPT plan two run at a time, otherwise three.
- Tax lots and purchase dates are not known: where the plan sells a gain, it says
  to check the holding period first (12 months for the Australian CGT discount).

Each review keeps the book as it was reviewed, so later edits on Holdings leave
it unchanged; **Markdown** downloads the whole review. **Run a full analysis
against my book** on any holding opens the analysis form with the book selected.

From a terminal: `tradingagents review --portfolio holdings.json` (a file from
Holdings → Export), with `--currency AUD`, `--strategy swing|position|long_term`,
`--risk conservative|balanced|growth|aggressive`, and `--advice` for the model's
reviews and plan.

## Where the data comes from

Prices and indicators come from Yahoo Finance, statements from SEC EDGAR as
filed (US companies, then Yahoo), macro series from FRED. Company and market
news come from **Google News search**, which takes a date range, so an analysis
dated weeks back reads the headlines published in its own week (an earnings
beat, a guidance cut, analyst actions); Yahoo's news feed is the fallback when
Google does not answer. Headlines are kept to the analysis window by their
publication date, and a past window is cached, so re-running the same date reads
the same news. Under the headlines, **what the articles say**: the summaries of
the articles published in the window that name the company, from Yahoo's feed
(and Finnhub with a key). A site's quote page ("... Stock Price, News, Quote &
History") is not counted as news.

**Matched to the instrument.** The fundamentals analyst's tools assumed a
company, so an ETF or a coin came back empty. It now reads:

- for a **US company**, the **SEC filings** of the last 120 days: each 8-K with
  the event it reports (results, an officer leaving, a material agreement, an
  impairment, a restatement), share registrations and offerings, large-holder
  disclosures and the count of insider filings, each dated by its filing. When
  results were released in the last weeks it quotes the **earnings release**,
  which carries the quarter two weeks or more before the statements do;
- for an **ETF** (US or ASX), the **fund profile**: issuer, size, expense ratio,
  yield, price against net asset value, returns, the asset mix, the top holdings
  and how concentrated they are, sector weights and the portfolio's valuation;
- for a **crypto asset**, the **crypto profile**: market cap and rank, supply
  issued against the maximum, the distance from the all-time high, the whole
  market's size and Bitcoin's share, the perpetual swap's funding rate and open
  interest, and the Fear & Greed index (served as of the analysis date).

**Social sources.** Reddit refuses anonymous search and StockTwits lists no ASX
security, so most analyses had no social read at all. The sentiment analyst now
reads **StockTwits** where it lists the symbol (US and crypto), **Bluesky**
posts for the same window (any market, and the one social source that serves a
past date), **Reddit posts** when Reddit's public feed answers (it refuses most
networks; the Australian subreddits for an ASX listing), and **Reddit mention
counts** from ApeWisdom (how often the ticker was mentioned in the last 24 hours
and a day earlier). There is no Reddit key to add: Reddit stopped accepting Data
API applications in 2026 and now registers apps only on its Developer Platform,
whose apps run inside Reddit rather than reading it from outside. A source that cannot serve an instrument says so by name, and it
is never read as "nobody is talking about it".

**Optional keys** (Settings → Data sources; all free for personal use):

| Key | What it adds |
| --- | --- |
| Finnhub | A summary for each news article; insider trades by filing date, so past-dated runs get them |
| FRED | Macro series for the news analyst |
| SEC EDGAR contact | Identifies your requests to the SEC by your own name and email |

**Check data sources.** Settings → Data sources → *Check a ticker* (also under
the ticker on the analysis form, and `tradingagents sources NXT.AX` in a
terminal) asks every source for one instrument, as an analysis would, and shows
what each returned: working, no data, unavailable, needs a key, or not
applicable to that kind of instrument. Use it when a report looks thin, or
before a long run. The run page's **Data coverage** card says the same for the
run itself, social sources included.

The fundamentals analyst also reads **analyst coverage** from Yahoo Finance, the
data research sites show on a stock's forecast and statistics pages: rating
upgrades and downgrades with each firm's price-target change, a consensus target
built from each firm's latest target in the six months to the analysis date,
the earnings record (estimate, reported EPS, surprise) and the next report
date, and for a run dated today the consensus target and rating, the
recommendation trend, EPS and revenue estimates with their 30- and 90-day
revisions, short interest, ownership and EV multiples. The market analyst reads
the **weekly and monthly price structure** (see the chart below): the same zones
the chart draws, so the trader's and portfolio manager's tranches are set
against them.

**StockAnalysis.com is the backup.** When SEC EDGAR and Yahoo both fail for the
company overview or a statement, or Yahoo cannot serve analyst coverage, the
same data is read from StockAnalysis's statistics, financials and forecast pages
(US listings and ASX, LSE, TSX and other exchanges). Its terms allow automated
access only to crawlers that follow its robots.txt, so SignalDesk checks
robots.txt before every request, names itself in the User-Agent, waits three
seconds between requests and caches each page for six hours; cells behind its
paid plan stay dashes. Its pages are today's, so a past-dated run never uses
it. Seeking Alpha (including Alpha Picks) is not read: its terms forbid
automated access, and Alpha Picks is subscription content.

Some data exists only as of today and is withheld from a past date rather than
leaked into it: Yahoo's company profile and valuation, the analyst consensus,
estimates, short interest and ownership, insider trades without a filing date,
fund and crypto profiles, and prediction-market odds. Dated records are served
as of the analysis date: rating changes made by then, quarters reported before
that day's close, SEC filings by their filing date. StockTwits and Reddit serve
only recent posts; Bluesky serves the analysis window whatever its date.

**The live window.** "Past" used to mean any date before today, so an analysis
dated one day back was treated as a backtest and decided without its company
profile, non-US statements, insider trades, consensus and prediction markets.
That is what analysing Friday's US close on a Monday in Sydney looks like. An
analysis launched by hand may now be dated up to **four days back** and still
read today's snapshots; the agents are told which figures are today's. Prices,
news and dated records are still served only up to the analysis date. A
backtest cell never gets the window: it stays strictly point-in-time. Change the
window with `TRADING_CONSOLE_LIVE_DATA_GRACE_DAYS` (0 turns it off); for the CLI
set `TRADINGAGENTS_LIVE_DATA_GRACE_DAYS`, which defaults to 0.

**Time zone in Docker.** A container's clock is UTC. Until late morning in
Australia, UTC is still on the previous day, so today's date reads as "in the
future" and is refused. Set `TZ=Australia/Sydney` (or your own zone) in `.env`
and restart the containers; a console started with `make web-dev` uses the
machine's zone already.

**Scoring past decisions.** Every analysis also scores the console's earlier
decisions, of any ticker, whose five-session holding window has traded since:
it compares each one's return with its benchmark and writes the lesson to the
memory log, so the next Portfolio Manager reads it. That is why an NVDA run's
log can mention RKLB. A request that times out or loses its connection is
retried twice. If Yahoo still cannot be reached, the backend logs "The RKLB
decision of 2026-10-23 could not be scored yet (prices unavailable: ...); it
stays pending for the next run". The rest of that pass's due decisions are not
asked for. Nothing is lost: the next analysis scores them, and the current one
goes on with the lessons already in the log.

## Finding the right symbol

The **Ticker** field on New analysis takes a symbol or a name. As you type it
lists what Yahoo Finance knows by that name, each with its type (Stock, ETF,
Crypto, Fund, Future...) and exchange; pick one with the mouse or the arrow
keys and Enter. Under the field the console checks the instrument it will
analyse: its name, type, exchange and last close. A symbol Yahoo has no prices
for is refused (Launch stays disabled, and the server refuses it too), so a
typo never runs the desk on empty tools. Backtests check each ticker the same
way at launch.

**Coins are written with their quote currency: `BTC-USD`, not `BTC`.** On
Yahoo, `BTC` and `ETH` are Grayscale's Bitcoin and Ethereum Mini Trust ETFs and
`XRP` is Bitwise's XRP ETF. Typing a bare coin code shows the fund it names and
offers the coin; a crypto analysis of a bare code (the asset chip set to
`crypto`) analyses the coin. The **Holdings** page checks every position the
same way: each ticker shows what it is, and a holding whose code is a fund's
but whose account (Kraken, Coinbase, Binance...) or average price points to the
coin is flagged, with *Use BTC-USD* per row or *Fix all*; save afterwards.

## Strategy, signal and track record

**Strategy & horizon** (New analysis step 04, also on backtests). Choose
*Swing* (held 2–8 weeks), *Position* (1–6 months), *Long-term* (a year or
more) or let the desk choose. The choice joins the instrument context every
agent reads, so the analysts weigh the right timeframe and the plan's targets
and stop fit it. *I can sell short* is off by default: the agents are told you
trade long only, so a bearish call on a name you don't hold reads "do not
buy" rather than "reduce". The last choice is remembered in this browser.
"Analyze" on a screen's candidate carries the screen's horizon over.

**Your book, as the decision agents see it.** Besides units, average price and
cash, a run now states the position's value at the analysis-date close, its
profit or loss against the average price, its share of the book (at cost, when
the book is in one currency), the actions open to you (add, hold, trim, sell;
or buy, wait, stay out) and your strategy. The run page's *Your book* card shows
the block exactly as the agents read it.

**Overall signal.** Each run shows a gauge from Strong sell to Strong buy
(the five zones match the five ratings: Sell, Underweight, Hold, Overweight,
Buy). The needle is a weighted read of the desk's views: the portfolio
manager's rating 40%, the research manager 20%, sentiment and timing (Action
Now) 15% each, the trader 10%. Beside it, each view's own reading, how many
views agree (conviction), and **Your move**: the rating turned into one action
for the book the run was decided against, e.g. "Trim about 9 of your 60 units"
or "Avoid: don't open a position". The history table shows a small gauge and
the move per run. Everything is read from the reports when shown; nothing is
stored, so older runs get a gauge too.

In the **Screener**, each candidate gets a gauge from its screen score, weekly
setup, trend checks and the market's regime, plus the model's triage when the
shortlist was researched. Until it was, a candidate stops short of the strong
ends: numbers alone cannot see a guidance cut or an offering. Names you hold
carry a *Held* chip, and the triage is told your holdings (an add, not a new
entry; a diversifier, not more of the same bet).

**Track record** (Overview). Every completed run against what its price did
5, 20 and 60 sessions later, against its index (SPY, ^AXJO, Bitcoin for coins).
A bullish call is right when the stock beat its index, a bearish one when it
lagged; Hold claims no direction. The card shows the hit rate and average
alpha per horizon, the rating mix, same-day re-runs that disagreed, and how
often a high-conviction call was right. Backtest cells can be included. Prices
are fetched when the page opens and kept for half an hour.

A backtest launched with a strategy scores its cells over that strategy's
horizon (20, 60 or 250 sessions) instead of upstream's five; the live memory
log keeps five, since it holds runs of every strategy.

## Reading a report

Each agent's section is shown as formatted text, with the model's wording left
as it is:

- Tables render as tables, and in columns that interpret a figure
  (Interpretation, Signal, Bias…) each cell gets 🟢, 🔴 or 🟡 for bullish,
  bearish, or mixed and cautious wording.
- The decision fields (Rating, Action Now, Action, Entry Price, Stop Loss,
  Price Target, Time Horizon) appear as tiles at the top of the section, and the trader's
  `FINAL TRANSACTION PROPOSAL` appears as a banner at the end.
- Longer fields (Executive Summary, Investment Thesis, Strategic Actions…) are
  labelled blocks, and headings get an emoji for their topic (📈 trend,
  ⚡ momentum, 🏦 balance sheet, 📋 summary table…).
- Debates with more than one round show a header for each turn, such as
  🐂 Bull analyst · Round 2.

The markers and emojis are reading aids picked from the words used, not extra
analysis. The Markdown download is the agents' text unchanged.

The chart above the report shows the price from before the analysis date to
today, with an **Analysis** marker on the date (or the week or month) the run
used. **Daily**, **Weekly** and **Monthly** switch the candles; weekly is the
default, since a swing trade or an investment is held for weeks to months. The
choice is remembered in this browser.

- **What to do now.** A banner above the chart puts the portfolio manager's
  **Action Now** (Buy now, Wait for pullback, Wait for breakout, Hold, Take
  profit, Exit or Avoid) beside the chart's own stance on the weekly (swing) and
  monthly (investor) bars. A Buy rating can still be "Wait for pullback": the
  rating says which way the evidence points, the action whether the price is
  where to act. Under it, what new money and what holders should do.
- **Buy and take-profit zones.** Shaded on every timeframe: the buy zone in
  green, take-profit zones in blue (red "sell into strength" zones in a
  downtrend; dashed when projected from the ATR because no swing high sits above
  the price), other support and resistance faintly, the invalidation level as a
  red dashed line and the breakout (or trend-turn) trigger as a dark one. They
  come from fixed rules: swing highs and lows of the weekly and monthly bars
  clustered into zones at least half a weekly ATR wide, the trend from the
  40-week (or 20-month) average and its slope, and the stance from trend and
  location (support in an uptrend is a buy, resistance in a range a sale, the
  middle of a range no edge, an extended price a wait for the pullback, a
  downtrend no new buying). Below the 40-week line, support is bought only once
  momentum has turned (the 10-week average rising and the close back above it);
  until then the stance waits for that weekly close. "Just above" a zone means
  within half a weekly ATR and at most 3% of the price. Daily and weekly views draw the swing plan, the
  monthly view the investor plan (on a log scale).
- **Key thresholds** under the chart list the buy zone, take-profit zones,
  trigger and invalidation with their distance from the close and what defines
  each, the trend and swing pattern, and where each of the decision's tranches
  falls against them (in the buy zone, below the invalidation level...). Read
  them at the analysis date (what the market analyst was given) or today.

- **Levels read for the decision's side.** The entry, target and stop that the
  portfolio manager, research manager or trader labelled are named for what the
  rating asks: a Buy or Overweight is a long setup (Entry, Take profit, Stop
  loss); an Underweight or Sell is a reduce setup (Sell / trim at, Downside
  target, Reassess above); a Hold names levels by where they sit (Exit below,
  Upside target). A level on the wrong side of the entry, such as a long's target
  below its entry, or far from the price (a misread "2 ATR"), is not drawn, and a
  note under the chart says why.
- **The outcome since the analysis**: the close the analysis saw, the latest
  close and the change, the highest and lowest prices since, and the date each
  level was first reached. This is how to judge a call after the fact.
- **Trend and momentum layers**, switched on and off with the chips above the
  chart (the choice is remembered in this browser): the 10-day EMA, 50-day and
  200-day SMAs (golden and death crosses are marked), Bollinger bands (20, 2),
  support and resistance from swing pivots, and panes for volume with its
  20-day average, RSI 14 with its 70/30 bounds, and MACD 12/26/9. These are the
  indicators the market analyst is offered, computed over enough earlier history
  that the 200-day average is defined from the chart's first day. Hovering shows
  each value on that day.
- **The position plan.** The trader and the portfolio manager plan entries and
  exits in tranches, each with a price, a size and the level behind it: Buys as
  a share of the available cash (the book's cash when the run used it), Sells as
  a share of the position. The tranches are drawn as B1, B2… and S1, S2… lines
  with their sizes, and the table under the chart lists each one with its
  distance from the analysis close and when it was first reached. Beneath it:
  how much cash the Buys commit, the cost-weighted average entry, the loss if
  every Buy fills and the stop is then hit, the gain if every Sell fills,
  reward-to-risk, and what is left to run. The plan is then traded on the
  sessions since the analysis (a tranche fills when a bar trades through it; a
  bar that touched both a tranche and the stop is read as the stop coming last)
  and compared with putting the whole allocation on at the analysis close.
  Figures are percentages of the available cash, or of the position's value at
  the close for a plan that only sells; amounts in your currency appear where
  the run's book gives them (the cash a Buy commits, the units a Sell takes off
  a holding). The final decision's plan is used, else the trader's.
- **A rule-based technical read** at the analysis date and now: trend (the close
  against the 50- and 200-day averages), swing structure (higher highs and lows,
  lower, a narrowing or widening range, or a breakout from it), RSI, MACD, and
  whether volume is heavier on up days or down days, each scored and summed into
  a bias; the nearest support and resistance with how many swings formed them;
  ATR; the 52-week range; and a note on a Bollinger squeeze. The same rules read
  every run from the candles alone, using only bars up to each read's date, so
  it is a consistent cross-check on what the agents concluded, not their view.

The **Data coverage** card beside the report lists what each kind of data
returned during the run: served, partly served, none found, withheld for a past
date, or unavailable. A run that decided without its company news or statements
says so at the top of the card; weigh its call accordingly.

## Stopping and resuming an analysis

A running analysis has a Stop button. It ends at the next agent step; with
checkpointing on, Resume continues from the last completed step instead of
starting over. Runs that failed (a provider error, a reached plan limit, a
backend restart) resume the same way.

## Runtime state

All console-owned state is redirected under `backend/data/` (or
`TRADING_CONSOLE_DATA_DIR`):

- `console.sqlite3` — runs, sections, events, decisions, usage, notes, keys,
  holdings and backtests. Columns added by a newer release are added to an
  existing database at start-up.
- `checkpoints/` — LangGraph per-ticker checkpoint databases
- `memory/` — the live TradingAgents decision memory log
- `results/` — internal JSON state logs; `results/backtests/<id>/` holds each
  backtest's own memory log and state logs
- `claude-code/` — Claude Code's settings in the Docker image (`CLAUDE_CONFIG_DIR`)

Completed markdown report trees are written to the repository-level
`reports/` directory (or `TRADING_CONSOLE_REPORTS_DIR`). Docker bind-mounts
that directory, so reports remain available on the host after containers stop.

The directory is git-ignored. `POST /api/runs` and `POST /api/backtests` are
rate-limited in process to three launches per minute per client. Set
`TRADING_CONSOLE_DAILY_CAP_USD` to a positive value to turn on the optional
estimated daily spend cap; plan-billed runs count as zero toward it.

## Security boundary

This release deliberately has no login and binds to localhost. Do not expose it
to a public network: it can hold paid API credentials, run on your Claude or
ChatGPT plan, and trigger costly model calls. If the scope changes beyond a
private, single-user console, authentication, CSRF protection, a shared rate
limiter, and a real task queue become release requirements.
