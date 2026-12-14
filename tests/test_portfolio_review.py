"""The portfolio review: a book priced in one currency, its health and benchmarks, and advice sized into trades.

Prices are synthetic: two US shares driven by one common factor (so they move
together), an ASX share, an ASX fund, a coin trading every day, the benchmarks
and an AUD/USD rate, so every figure the review reports can be worked out here.
"""
from __future__ import annotations

import re
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tradingagents.portfolio_review import advisor, analytics

END = "2026-11-26"
COMMON = np.random.default_rng(99).normal(0, 0.02, 900)


def bars(drift: float, seed: int, start: float, noise: float = 0.012, daily: bool = False, common: float = 0.0,
         sessions: int = 520) -> pd.DataFrame:
    random = np.random.default_rng(seed)
    dates = pd.date_range(end=END, periods=int(sessions * 365 / 252)) if daily else pd.bdate_range(end=END, periods=sessions)
    steps = drift + random.normal(0, noise, len(dates)) + COMMON[:len(dates)] * common
    close = start * np.exp(np.cumsum(steps))
    return pd.DataFrame({"Date": dates, "Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                         "Volume": 1e6})


FRAMES = {
    "NVDA": bars(0.002, 1, 100, common=1.0), "MSFT": bars(0.001, 2, 300, common=0.9),
    "NXT.AX": bars(0.0005, 3, 15), "VGS.AX": bars(0.0004, 4, 120, noise=0.007),
    "BTC-USD": bars(0.001, 5, 60000, noise=0.03, daily=True),
    "SPY": bars(0.0006, 6, 500, noise=0.008), "QQQ": bars(0.0008, 7, 450, noise=0.01),
    "STW.AX": bars(0.0003, 8, 70, noise=0.007), "ACWI": bars(0.0005, 9, 100, noise=0.007),
    "AUDUSD=X": bars(0.0, 10, 0.65, noise=0.004), "^VIX": bars(0.0, 11, 16, noise=0.04),
}
PROFILES = {
    "NVDA": {"quoteType": "EQUITY", "currency": "USD", "sector": "Technology", "longName": "NVIDIA Corporation",
             "forwardPE": 30.0, "returnOnEquity": 0.9, "numberOfAnalystOpinions": 50, "recommendationMean": 1.6,
             "targetMeanPrice": 400.0},
    "MSFT": {"quoteType": "EQUITY", "currency": "USD", "sector": "Technology", "longName": "Microsoft"},
    "NXT.AX": {"quoteType": "EQUITY", "currency": "AUD", "sector": "Technology", "longName": "NEXTDC"},
    "VGS.AX": {"quoteType": "ETF", "currency": "AUD", "category": "World Large Blend", "longName": "Vanguard MSCI World"},
    "BTC-USD": {"quoteType": "CRYPTOCURRENCY", "currency": "USD", "longName": "Bitcoin USD"},
}
BOOK = {
    "currency": "AUD", "cash": 13000.0,
    "cash_balances": [{"account": "Bank", "amount": 10000.0, "currency": "AUD"},
                      {"account": "IBKR", "amount": 2000.0, "currency": "USD"}],
    "positions": [
        {"ticker": "NVDA", "quantity": 60, "average_price": 90.0, "currency": "USD", "account": "IBKR"},
        {"ticker": "NVDA", "quantity": 40, "average_price": 90.0, "currency": "USD", "account": "Moomoo"},
        {"ticker": "MSFT", "quantity": 30, "average_price": 250.0, "currency": "USD", "account": "IBKR"},
        {"ticker": "NXT.AX", "quantity": 500, "average_price": 12.0, "currency": "AUD"},
        {"ticker": "VGS.AX", "quantity": 100, "average_price": 100.0, "currency": "AUD", "account": "Betashares"},
        {"ticker": "BTC-USD", "quantity": 0.2, "average_price": 50000.0, "currency": "USD"},
        {"ticker": "GONE", "quantity": 5, "average_price": 1.0, "currency": "USD"},
    ],
}


@pytest.fixture
def prices(monkeypatch):
    asked = []

    def daily_bars(symbols, years=2, fresh=False):
        asked.append(list(symbols))
        return {s: FRAMES[s] for s in symbols if s in FRAMES}

    monkeypatch.setattr(analytics.yahoo_screen, "daily_bars", daily_bars)
    monkeypatch.setattr(analytics.yahoo_screen, "profiles", lambda symbols, **_: {s: PROFILES[s] for s in symbols if s in PROFILES})
    return asked


def last(symbol: str) -> float:
    return float(FRAMES[symbol]["Close"].iloc[-1])


def test_the_book_is_valued_in_one_currency_with_accounts_combined(prices):
    result = analytics.review_book(BOOK, strategy="position")
    usd_aud = 1 / last("AUDUSD=X")
    holdings = {h["ticker"]: h for h in result["holdings"]}
    # NVDA's two accounts are one holding of 100 units, in AUD at today's rate.
    assert holdings["NVDA"]["quantity"] == 100 and holdings["NVDA"]["accounts"] == ["IBKR", "Moomoo"]
    assert holdings["NVDA"]["value_base"] == pytest.approx(100 * last("NVDA") * usd_aud, rel=1e-6)
    assert holdings["NXT.AX"]["value_base"] == pytest.approx(500 * last("NXT.AX"), rel=1e-6)
    assert holdings["BTC-USD"]["kind"] == "crypto" and holdings["VGS.AX"]["kind"] == "etf"
    # USD cash is converted; the book's single cash figure is not counted again.
    assert result["totals"]["cash"] == pytest.approx(10000 + 2000 * usd_aud, rel=1e-6)
    invested = sum(h["value_base"] for h in result["holdings"])
    assert result["totals"]["value"] == pytest.approx(invested + result["totals"]["cash"], rel=1e-6)
    assert sum(h["weight"] for h in result["holdings"]) + result["totals"]["cash_pct"] == pytest.approx(100, abs=0.05)
    # The price paid converts at today's rate, so a USD gain is the price's move.
    assert holdings["NVDA"]["pnl_pct"] == pytest.approx((last("NVDA") / 90 - 1) * 100, abs=0.01)
    assert [row["ticker"] for row in result["unpriced"]] == ["GONE"] and "GONE" in result["notes"][0]
    # One download: holdings, benchmarks, the rate both ways round, and the VIX for a book with US shares.
    assert {"AUDUSD=X", "USDAUD=X", "SPY", "STW.AX", "^VIX"} <= set(prices[0])


def test_holdings_that_move_together_are_one_bet_and_limits_are_checked(prices):
    result = analytics.review_book(BOOK, strategy="position", risk_profile="balanced")
    cluster = result["clusters"][0]
    assert set(cluster["members"]) == {"NVDA", "MSFT"} and cluster["correlation"] >= analytics.CLUSTER_CORRELATION
    holdings = {h["ticker"]: h for h in result["holdings"]}
    assert holdings["NVDA"]["cluster"] == 0 and holdings["NXT.AX"]["cluster"] is None
    # A single name is held to 12% on a balanced profile, a fund to three times that.
    assert holdings["NVDA"]["over_limit"] and holdings["NVDA"]["limit"] == 12
    assert holdings["VGS.AX"]["limit"] == 36 and not holdings["VGS.AX"]["over_limit"]
    texts = " ".join(flag["text"] for flag in result["health"]["flags"])
    assert "NVDA is" in texts and "above the 12% limit" in texts
    # Risk shares add up to the whole book's risk.
    assert sum(h["risk_share"] for h in result["holdings"]) == pytest.approx(100, abs=0.5)
    aggressive = analytics.review_book(BOOK, strategy="position", risk_profile="aggressive")
    assert aggressive["health"]["score"] > result["health"]["score"]


def test_performance_is_set_against_benchmarks_in_the_same_currency(prices):
    result = analytics.review_book(BOOK, strategy="position")
    perf = result["performance"]
    assert [w["key"] for w in perf["windows"]] == ["1M", "3M", "6M", "YTD", "1Y"]
    # The blend holds each market's index in the book's own proportions; a world fund
    # listed in Sydney is international money, measured against the world index.
    assert {b["benchmark"] for b in perf["blend"]} == {"SPY", "STW.AX", "BTC-USD", "ACWI"}
    vgs = next(h for h in result["holdings"] if h["ticker"] == "VGS.AX")
    assert vgs["market"] == "au" and vgs["exposure"] == "other" and vgs["benchmark"] == "ACWI"
    assert sum(b["weight"] for b in perf["blend"]) == pytest.approx(100, abs=0.2)
    # The S&P 500 in AUD is its USD move and the currency's move together.
    spy, rate = FRAMES["SPY"].set_index("Date")["Close"], FRAMES["AUDUSD=X"].set_index("Date")["Close"]
    aud = spy / rate.reindex(spy.index).ffill()
    # Three calendar months back from today, not 63 sessions: the windows are dated.
    start = aud[aud.index <= pd.Timestamp(date.today()) - pd.DateOffset(months=3)].iloc[-1]
    expected = (aud.iloc[-1] / start - 1) * 100
    three_months = next(w for w in perf["windows"] if w["key"] == "3M")
    assert three_months["benchmarks"]["SPY"] == pytest.approx(expected, abs=0.05)
    chart = perf["chart"]
    assert chart["series"]["portfolio"][0] == 100 and len(chart["dates"]) == len(chart["series"]["blended"])
    assert "BTC-USD" in chart["series"]   # shown because the book holds a coin
    for key in ("volatility", "beta", "tracking_error", "var_95_day", "diversification_ratio"):
        assert result["risk"][key] is not None


@pytest.mark.parametrize("symbol,kind,name,expected", [
    ("NDQ.AX", "etf", "Betashares Nasdaq 100 ETF", ("us", "QQQ", "etf")),
    ("IVV.AX", "etf", "iShares S&P 500 ETF", ("us", "SPY", "etf")),
    ("VGS.AX", "etf", "Vanguard MSCI Index International Shares (ex-Australia) ETF", ("other", "ACWI", "etf")),
    ("A200.AX", "etf", "Betashares Australia 200 ETF", ("au", "STW.AX", "etf")),
    ("VAS.AX", "etf", "Vanguard Index Australian Shares Fund", ("au", "STW.AX", "etf")),
    ("USDC.AX", "etf", "Betashares USD Cash Fund", ("au", "STW.AX", "bonds")),   # "USD" is not "US"
    ("AAA.AX", "etf", "Betashares Australian High Interest Cash ETF", ("au", "STW.AX", "bonds")),
    ("GLD", "etf", "SPDR Gold Shares", ("us", "SPY", "commodities")),
    ("BITO", "etf", "ProShares Bitcoin Strategy ETF", ("crypto", "BTC-USD", "etf")),
    ("NXT.AX", "stock", "NEXTDC Limited", ("au", "STW.AX", "stock")),
    ("ETH-USD", "crypto", "Ethereum USD", ("crypto", "BTC-USD", "crypto")),
])
def test_a_fund_is_placed_where_its_money_is(symbol, kind, name, expected):
    assert analytics.exposure(symbol, kind, {"longName": name}) == expected


def test_a_coin_is_measured_on_its_calendar(prices):
    result = analytics.review_book(BOOK)
    btc = next(h for h in result["holdings"] if h["ticker"] == "BTC-USD")
    closes = FRAMES["BTC-USD"].set_index("Date")["Close"]
    # A month for a coin is a calendar month back from today (about 30 daily bars), not 21 sessions.
    start = closes[closes.index <= pd.Timestamp(date.today()) - pd.DateOffset(months=1)].iloc[-1]
    assert btc["returns"]["1M"] == pytest.approx((closes.iloc[-1] / start - 1) * 100, abs=0.01)
    assert btc["benchmark"] is None   # Bitcoin is its own benchmark


def test_a_book_with_nothing_priceable_is_refused(prices):
    with pytest.raises(ValueError, match="no positions"):
        analytics.review_book({"currency": "AUD", "positions": []})
    with pytest.raises(ValueError, match="could be priced"):
        analytics.review_book({"currency": "AUD", "positions": [{"ticker": "GONE", "quantity": 1}]})


class FakeModel:
    """Answers each holding's review and the plan from the prompt, and records the prompts."""

    def __init__(self, plan, schema=None, prompts=None):
        self.plan, self.schema, self.prompts = plan, schema, prompts if prompts is not None else []

    def with_structured_output(self, schema):
        return FakeModel(self.plan, schema, self.prompts)

    def with_config(self, config):
        return self

    def invoke(self, prompt, config=None):
        self.prompts.append(prompt)
        text = prompt[1][1]
        if self.schema is advisor.PositionReview:
            ticker = re.search(r"### (\S+) —", text).group(1)
            action = "Trim" if ticker == "NVDA" else "Hold"
            return advisor.PositionReview(
                ticker=ticker, action=action, timing="Now", conviction=3, thesis_status="Intact", target_weight=12,
                assessment="Strong trend, rich valuation.", plan="Sell a third at market.", stop=200.0,
                take_profit=None, catalysts="Earnings.", risks="Export rules.")
        return self.plan


@pytest.fixture
def quiet_news(monkeypatch):
    monkeypatch.setattr(advisor.street, "get_analyst_coverage", lambda symbol, day: "### Rating changes\n- Upgrade")
    monkeypatch.setattr(advisor.google_news, "get_news_google", lambda symbol, a, b: f"## News\n- {symbol} headline")
    monkeypatch.setattr(advisor.google_news, "article_summaries", lambda symbol, a, b: "")
    monkeypatch.setattr(advisor.google_news, "get_global_news_google", lambda day, back, limit: "## Global\n- Rates")
    monkeypatch.setattr(advisor, "instrument_profile", lambda candidate, day: "")


def _plan(orders):
    return advisor.PortfolioPlan(
        summary="Trim the tech bet.", health="Concentrated.", performance="Ahead of the blend.", risks="One factor.",
        cash_plan="Keep 10%.", watch="NVDA earnings.", orders=orders,
        opportunities=[advisor.Opportunity(idea="ASX healthcare", why="Uncorrelated.", size="4%", next_step="Screen")])


def test_advice_reviews_each_holding_and_sizes_the_plan(prices, quiet_news):
    result = analytics.review_book(BOOK, strategy="position")
    holdings = {h["ticker"]: h for h in result["holdings"]}
    orders = [
        advisor.Order(ticker="NVDA", action="Trim", target_weight=12, priority=1, timing="Now", reason="Over the limit"),
        advisor.Order(ticker="VGS.AX", action="Add", target_weight=20, priority=2, timing="Limit", reason="Ballast"),
        advisor.Order(ticker="BTC-USD", action="Sell", target_weight=5, priority=3, timing="Now", reason="Exit"),
        advisor.Order(ticker="CSL.AX", action="Buy", target_weight=4, priority=4, timing="Limit", reason="New"),
    ]
    model = FakeModel(_plan(orders))
    analyses = {"NVDA": {"trade_date": "2026-11-20", "rating": "Overweight", "action_now": "Wait for pullback",
                         "signal": 32, "zone": "Overweight", "conviction": "High", "strategy": "position"}}
    screen = {"universe_label": "ASX 200", "horizon_label": "Long-term investment", "as_of": END, "picks": None,
              "candidates": [{"symbol": "CSL.AX", "name": "CSL", "kind": "stock", "price": 200.0, "currency": "AUD",
                              "score": 81.0, "reasons": ["ROE 20%"], "flags": []}]}
    answer = advisor.advise_book(result, model, analyses=analyses, screen=screen, notes="Saving for a house in 2028",
                                 workers=2)
    assert answer["reviewed"] == 5 and not answer["errors"]
    position_prompts = [p for p in model.prompts if "## Holding under review" in p[1][1]]
    assert len(position_prompts) == 5
    nvda = next(p for p in position_prompts if "### NVDA —" in p[1][1])
    assert "desk's last full multi-agent analysis: 2026-11-20, rated Overweight" in nvda[1][1]
    assert "moves with MSFT" in nvda[1][1] and "Saving for a house" in nvda[0][1]
    plan_prompt = next(p for p in model.prompts if "## Position reviews" in p[1][1])
    assert "CSL.AX" in plan_prompt[1][1] and "**Trim** to 12.0%" in plan_prompt[1][1]

    sized = {o["ticker"]: o for o in answer["sizing"]["orders"]}
    total = result["totals"]["value"]
    nvda_units = sized["NVDA"]["trade_units"]
    # Whole shares sold, no more than reaches the target.
    assert nvda_units == np.floor((holdings["NVDA"]["weight"] - 12) / 100 * total / (holdings["NVDA"]["price"] * holdings["NVDA"]["rate"])) * -1
    assert sized["BTC-USD"]["trade_units"] == -0.2 and sized["BTC-USD"]["target_weight"] == 0
    assert sized["VGS.AX"]["trade_units"] > 0 and float(sized["VGS.AX"]["trade_units"]).is_integer()
    # A new name priced by the screen is sized in its own units.
    assert sized["CSL.AX"]["trade_units"] == np.floor(0.04 * total / 200.0)
    spent = sum(o["trade_value"] for o in answer["sizing"]["orders"])
    assert answer["sizing"]["cash_after"] == pytest.approx(result["totals"]["cash"] - spent, abs=0.01)
    assert any("MSFT" in w and "Hold" in w for w in answer["sizing"]["warnings"])   # no order: read as Hold
    assert "| 1 | NVDA | Trim |" in answer["markdown"] and "## Position reviews" in answer["markdown"]


def test_a_plan_that_overspends_says_so(prices, quiet_news):
    result = analytics.review_book(BOOK, strategy="position")
    sizing = advisor.size_orders(
        [{"ticker": "NXT.AX", "action": "Add", "target_weight": 60, "priority": 1, "timing": "Now", "reason": "x"}],
        result, None)
    assert any("more than the cash" in w for w in sizing["warnings"])
    trim_up = advisor.size_orders(
        [{"ticker": "NXT.AX", "action": "Trim", "target_weight": 50, "priority": 1, "timing": "Now", "reason": "x"}],
        result, None)
    assert trim_up["orders"][0]["trade_units"] == 0 and any("no units are sold" in w for w in trim_up["warnings"])


def test_a_failed_review_of_one_holding_leaves_the_rest(prices, quiet_news):
    result = analytics.review_book(BOOK, strategy="position")
    model = FakeModel(_plan([]))
    original = advisor.review_position

    def flaky(holding, *args, **kwargs):
        if holding["ticker"] == "MSFT":
            raise RuntimeError("provider timeout")
        return original(holding, *args, **kwargs)

    advisor_review = pytest.MonkeyPatch()
    advisor_review.setattr(advisor, "review_position", flaky)
    try:
        answer = advisor.advise_book(result, model, workers=1)
    finally:
        advisor_review.undo()
    assert answer["reviewed"] == 4 and answer["errors"] == ["MSFT: provider timeout"]
    assert any("Not reviewed — MSFT" in w for w in answer["sizing"]["warnings"])


def test_the_cli_reviews_a_holdings_file(prices, tmp_path):
    import json

    from typer.testing import CliRunner

    import cli.main as m

    path = tmp_path / "book.json"
    path.write_text(json.dumps(BOOK))
    result = CliRunner().invoke(m.app, ["review", "--portfolio", str(path), "--risk", "growth", "--currency", "AUD"],
                                terminal_width=200)
    assert result.exit_code == 0, result.output
    assert "Health" in result.output and "Performance in AUD" in result.output and "NVDA" in result.output
    missing = CliRunner().invoke(m.app, ["review", "--portfolio", str(tmp_path / "nope.json")])
    assert missing.exit_code == 1


def test_the_overview_sums_each_account_and_the_whole_book(prices):
    overview = analytics.book_overview(BOOK)
    accounts = {a["account"]: a for a in overview["accounts"]}
    assert set(accounts) == {"IBKR", "Moomoo", "Bank", "Betashares", analytics.UNASSIGNED}
    usd_aud = 1 / last("AUDUSD=X")
    # One row per account: NVDA at IBKR and at Moomoo stay apart.
    nvda = [r for r in overview["positions"] if r["ticker"] == "NVDA"]
    assert sorted(r["account"] for r in nvda) == ["IBKR", "Moomoo"]
    assert accounts["Moomoo"]["value"] == pytest.approx(40 * last("NVDA") * usd_aud, rel=1e-6)
    assert accounts["IBKR"]["cash"] == pytest.approx(2000 * usd_aud, abs=0.01) and accounts["Bank"]["cash"] == 10000
    whole = overview["consolidated"]
    assert whole["value"] == pytest.approx(sum(a["value"] for a in overview["accounts"]), abs=0.05)
    assert sum(a["weight"] for a in overview["accounts"]) == pytest.approx(100, abs=0.05)
    assert set(whole["returns"]) == {"1W", "1M", "3M", "YTD", "1Y"} and accounts["Bank"]["returns"] == {}
    sectors = {r["ticker"]: r["sector"] for r in overview["positions"]}
    assert sectors["NVDA"] == "Technology" and sectors["BTC-USD"] == "Crypto"
    assert sectors["VGS.AX"] == "Funds · International shares"
    gone = next(r for r in overview["positions"] if r["ticker"] == "GONE")
    assert gone["value_base"] is None and gone["error"] and accounts[analytics.UNASSIGNED]["priced"] == 2


def test_a_bad_fx_tick_is_outvoted_and_a_split_source_is_reported():
    days = pd.bdate_range(end=END, periods=60)
    rate = pd.Series(np.full(60, 1.95), index=days)

    def frame(values):
        return pd.DataFrame({"Date": days, "Open": values, "High": values, "Low": values, "Close": values, "Volume": 0})

    bad = rate.copy()
    bad.iloc[30] = 2.40                       # one wild close on the direct pair
    frames = {"GBPAUD=X": frame(bad.to_numpy()), "AUDGBP=X": frame((1 / rate).to_numpy()),
              "GBPUSD=X": frame(np.full(60, 1.30)), "USDAUD=X": frame(np.full(60, 1.50))}
    fx = analytics._Fx(frames, "AUD")
    series = fx.series("GBP")
    assert series.iloc[30] == pytest.approx(1.95, abs=1e-9)   # dropped as a spike; inverse and cross agree
    assert fx.series("GBp").iloc[-1] == pytest.approx(0.0195)  # pence
    assert fx.on("GBP", days[10]) == pytest.approx(1.95) and fx.now("AUD") == 1.0
    split = dict(frames)
    split["GBPAUD=X"] = frame(np.full(60, 2.00))          # the direct pair 2.6% off the other two, every day
    fx = analytics._Fx(split, "AUD")
    assert fx.now("GBP") == pytest.approx(1.95) and "GBP→AUD sources differ by 2.6%" in fx.notes[0]


def test_today_and_every_return_count_the_currency_move(prices, monkeypatch):
    """An AUD investor's NVDA: worth now at today's rate, worth then at that day's rate."""
    overview = analytics.book_overview({"currency": "AUD", "positions": [
        {"ticker": "NVDA", "quantity": 10, "average_price": 100.0, "currency": "USD", "account": "IBKR"}]})
    row = overview["positions"][0]
    nvda, aud_usd = FRAMES["NVDA"].set_index("Date")["Close"], FRAMES["AUDUSD=X"].set_index("Date")["Close"]
    in_aud = nvda / aud_usd.reindex(nvda.index).ffill()
    assert row["value_base"] == pytest.approx(10 * in_aud.iloc[-1], abs=0.01)
    assert row["day_change_base"] == pytest.approx(10 * (in_aud.iloc[-1] - in_aud.iloc[-2]), abs=0.01)
    assert row["day_change_pct"] == pytest.approx((nvda.iloc[-1] / nvda.iloc[-2] - 1) * 100, abs=0.01)
    start = in_aud[in_aud.index <= pd.Timestamp(date.today()) - pd.DateOffset(years=1)].iloc[-1]
    assert row["returns_base"]["1Y"] == pytest.approx((in_aud.iloc[-1] / start - 1) * 100, abs=0.01)
    whole = overview["consolidated"]
    assert whole["returns"]["1Y"] == pytest.approx(row["returns_base"]["1Y"], abs=0.01)
    assert whole["day_change_pct"] == pytest.approx(row["day_change_pct_base"], abs=0.01)
    assert overview["rates"]["USD"] == pytest.approx(1 / aud_usd.iloc[-1], abs=1e-6)


def test_a_holding_newer_than_the_period_is_left_out_of_it(prices, monkeypatch):
    young = bars(0.01, 12, 10.0, sessions=40)        # listed two months ago, up strongly
    monkeypatch.setitem(FRAMES, "NEWCO", young)
    overview = analytics.book_overview({"currency": "USD", "positions": [
        {"ticker": "NVDA", "quantity": 10, "account": "A"}, {"ticker": "NEWCO", "quantity": 1000, "account": "A"}]})
    rows = {r["ticker"]: r for r in overview["positions"]}
    assert rows["NEWCO"]["returns_base"].get("1Y") is None
    # The account's year is NVDA's alone, not NEWCO held flat at its first price.
    assert overview["accounts"][0]["returns"]["1Y"] == pytest.approx(rows["NVDA"]["returns_base"]["1Y"], abs=0.01)
