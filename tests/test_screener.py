"""The screener: rank a universe for a horizon, check a past screen, triage the shortlist.

Prices are synthetic series with a known shape (a steady leader, a laggard, a
range), so the ranking each factor should produce is known in advance.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from tradingagents.screener import engine, research, universe


def bars(drift: float, sessions: int = 420, start: float = 50.0, noise: float = 0.01, seed: int = 0,
         volume: float = 2e6, end: str = "2026-11-13") -> pd.DataFrame:
    """Daily bars drifting ``drift`` a session, with up days on heavier volume when the drift is up."""
    random = np.random.default_rng(seed)
    steps = drift + random.normal(0, noise, sessions)
    close = start * np.exp(np.cumsum(steps))
    dates = pd.bdate_range(end=end, periods=sessions)
    heavier = np.where(steps > 0, 1.5 if drift > 0 else 0.7, 1.0)
    return pd.DataFrame({"Date": dates, "Open": close * 0.995, "High": close * 1.01, "Low": close * 0.985,
                         "Close": close, "Volume": volume * heavier})


def pinned(price: float = 5.80, sessions: int = 420) -> pd.DataFrame:
    """A stock under a cash takeover offer: it rose to the bid and has sat a cent either side since."""
    dates = pd.bdate_range(end="2026-11-13", periods=sessions)
    close = np.concatenate([np.linspace(3.0, price, sessions - 80), np.full(80, price)])
    return pd.DataFrame({"Date": dates, "Open": close, "High": close + 0.01, "Low": close - 0.01, "Close": close,
                         "Volume": np.full(sessions, 3e6)})


FRAMES = {
    "LEAD": bars(0.0030, seed=1), "GOOD": bars(0.0015, seed=2), "FLAT": bars(0.0, seed=3),
    "WEAK": bars(-0.0020, seed=4), "THIN": bars(0.0030, seed=5, volume=10.0), "NEW": bars(0.003, sessions=60, seed=6),
    "SPY": bars(0.0008, seed=7),
}
ROWS = [{"symbol": s, "kind": "stock", "market": "us", "name": f"{s} Corp", "market_cap": 5e10, "currency": "USD"}
        for s in ("LEAD", "GOOD", "FLAT", "WEAK", "THIN", "NEW", "GONE")]
PROFILES = {
    "LEAD": {"longName": "Leader Inc", "sector": "Technology", "returnOnEquity": 0.40, "returnOnAssets": 0.2,
             "grossMargins": 0.7, "operatingMargins": 0.35, "debtToEquity": 20.0, "revenueGrowth": 0.30,
             "earningsGrowth": 0.4, "forwardPE": 30.0, "trailingEps": 2.0, "forwardEps": 2.6, "freeCashflow": 1.5e9,
             "marketCap": 5e10, "currency": "USD", "financialCurrency": "USD", "targetMeanPrice": 250.0,
             "numberOfAnalystOpinions": 30, "recommendationMean": 1.8},
    "GOOD": {"returnOnEquity": 0.18, "grossMargins": 0.4, "operatingMargins": 0.15, "debtToEquity": 60.0,
             "revenueGrowth": 0.08, "forwardPE": 12.0, "freeCashflow": 4e9, "marketCap": 5e10, "currency": "USD",
             "financialCurrency": "USD"},
    "FLAT": {"returnOnEquity": 0.05, "grossMargins": 0.2, "operatingMargins": 0.05, "debtToEquity": 150.0,
             "revenueGrowth": -0.02, "forwardPE": 25.0, "freeCashflow": 1e8, "marketCap": 5e10, "currency": "AUD",
             "financialCurrency": "USD"},
    "WEAK": {"returnOnEquity": -0.10, "grossMargins": 0.1, "operatingMargins": -0.05, "debtToEquity": 300.0,
             "revenueGrowth": -0.20},
}


@pytest.fixture
def market(monkeypatch):
    monkeypatch.setattr(engine.universes, "members", lambda name, tickers=None: [dict(row) for row in ROWS])
    monkeypatch.setattr(engine.yahoo_screen, "daily_bars",
                        lambda symbols, years=2: {s: FRAMES[s] for s in symbols if s in FRAMES})
    monkeypatch.setattr(engine.yahoo_screen, "profiles",
                        lambda symbols, progress=None, **kw: {s: PROFILES[s] for s in symbols if s in PROFILES})


@pytest.mark.unit
def test_price_factors_read_trend_strength_and_risk():
    leader, laggard = engine.price_factors(FRAMES["LEAD"]), engine.price_factors(FRAMES["WEAK"])
    assert leader["strength"] > 0.3 > 0 > laggard["strength"]
    assert leader["checks_passed"] == 7 and laggard["checks_passed"] <= 1
    assert leader["above_200"] is True and laggard["above_200"] is False
    assert leader["up_down_volume"] > 1.2 > laggard["up_down_volume"]
    assert -1 < leader["pct_from_high"] <= 0 and laggard["pct_from_high"] < -30
    assert math.isclose(leader["dollar_volume"], float((FRAMES["LEAD"]["Close"] * FRAMES["LEAD"]["Volume"]).iloc[-50:].mean()))
    assert engine.price_factors(FRAMES["NEW"]) is None                    # 60 sessions is no trend


@pytest.mark.unit
def test_percentile_ranks_skip_missing_values_and_share_ties():
    ranks = engine.percentile_ranks({"a": 1.0, "b": 3.0, "c": None, "d": 3.0, "e": 5.0})
    assert ranks == {"a": 0.0, "b": 50.0, "c": None, "d": 50.0, "e": 100.0}
    assert engine.percentile_ranks({"a": 1.0, "b": 2.0}, higher_is_better=False) == {"a": 100.0, "b": 0.0}
    assert engine.percentile_ranks({"only": 4.0}) == {"only": 50.0}


@pytest.mark.unit
def test_a_missing_part_shares_its_weight_instead_of_counting_as_zero():
    assert engine._weighted({"a": 80.0, "b": None}, {"a": 0.5, "b": 0.5}) == 80.0
    assert engine._weighted({"a": None}, {"a": 1.0}) is None


@pytest.mark.unit
def test_a_swing_screen_ranks_the_leader_first_and_filters_the_unusable(market):
    stages = []
    result = engine.run_screen("us_large", "swing", top=10, progress=lambda stage, done, total: stages.append(stage))
    symbols = [c["symbol"] for c in result["candidates"]]
    assert symbols[0] == "LEAD" and symbols[-1] == "WEAK"
    assert "THIN" not in symbols and "NEW" not in symbols and "GONE" not in symbols
    assert result["screened"] == 4 and result["members"] == 7
    assert result["notes"] == ["Left out: 1 had no prices on Yahoo Finance; 1 had under 130 sessions of history; "
                               "1 trade too little."]
    leader = result["candidates"][0]
    assert set(leader["components"]) == {"strength", "trend", "setup", "accumulation"}
    assert leader["components"]["strength"] == 100.0 and leader["components"]["trend"] == 100.0
    assert leader["structure"]["stance"] in engine.STANCE_SCORE and leader["name"] == "Leader Inc"
    assert leader["metrics"]["analyst_upside"] is not None and any("trend checks" in r for r in leader["reasons"])
    assert "Below the 200-day average" in result["candidates"][-1]["flags"]
    assert stages[0] == "Building the universe" and "Downloading prices" in stages
    assert result["validation"] is None and result["past"] is False


@pytest.mark.unit
def test_a_price_held_in_place_is_not_a_swing_setup(market, monkeypatch):
    rows = [*ROWS, {"symbol": "BID", "kind": "stock", "market": "us", "name": "Bid Target", "currency": "USD"}]
    monkeypatch.setattr(engine.universes, "members", lambda name, tickers=None: [dict(row) for row in rows])
    monkeypatch.setattr(engine.yahoo_screen, "daily_bars", lambda symbols, years=2: {
        s: (pinned() if s == "BID" else FRAMES[s]) for s in symbols if s == "BID" or s in FRAMES})
    swing = engine.run_screen("us_large", "swing", top=10)
    assert "BID" not in [c["symbol"] for c in swing["candidates"]]
    assert "1 barely move (a takeover offer or a cash-like fund)" in swing["notes"][0]
    # A long-term holder may still own it, so it stays in that screen, flagged.
    invest = engine.run_screen("us_large", "invest", top=10)
    bid = next(c for c in invest["candidates"] if c["symbol"] == "BID")
    assert any(flag.startswith("Barely moves") for flag in bid["flags"])


@pytest.mark.unit
def test_an_investment_screen_weighs_the_business_not_only_the_chart(market):
    result = engine.run_screen("us_large", "invest", top=10)
    by_symbol = {c["symbol"]: c for c in result["candidates"]}
    assert [c["symbol"] for c in result["candidates"]][0] == "LEAD"
    assert set(by_symbol["LEAD"]["components"]) == {"quality", "growth", "value", "momentum", "stability"}
    assert by_symbol["LEAD"]["components"]["quality"] > by_symbol["GOOD"]["components"]["quality"] > \
        by_symbol["WEAK"]["components"]["quality"]
    # The cheaper, cash-generative business wins on value though it grows slower.
    assert by_symbol["GOOD"]["components"]["value"] > by_symbol["LEAD"]["components"]["value"]
    # FLAT is quoted in AUD and reports in USD: its cash-flow yield would mix currencies.
    assert by_symbol["FLAT"]["metrics"]["fcf_yield"] is None and by_symbol["GOOD"]["metrics"]["fcf_yield"] == 0.08


@pytest.mark.unit
def test_a_past_screen_uses_only_the_bars_it_had_and_reports_the_outcome(market, monkeypatch):
    monkeypatch.setattr(engine.yahoo_screen, "profiles", lambda *a, **k: pytest.fail("profiles are today's"))
    result = engine.run_screen("us_large", "swing", top=2, as_of="2026-07-31")
    assert result["past"] is True and result["as_of"] == "2026-07-31"
    leader = result["candidates"][0]
    frame = FRAMES[leader["symbol"]]
    at = frame.index[frame["Date"] == "2026-07-31"][0]
    assert math.isclose(leader["price"], frame["Close"].iloc[at])
    assert math.isclose(leader["forward"]["d21"], (frame["Close"].iloc[at + 21] / frame["Close"].iloc[at] - 1) * 100)
    assert leader["next_earnings"] is None
    assert any("survivorship" in note for note in result["notes"])
    # Four names is too few to call a universe median; the figures appear with five or more.
    assert result["validation"] is None


@pytest.mark.unit
def test_a_report_date_already_past_is_not_the_next_earnings():
    from datetime import UTC, datetime

    def stamp(day: str) -> float:
        return datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()

    today = "2026-11-16"
    # Yahoo keeps August's report in the field until February's is scheduled.
    assert engine._earnings_date({"earningsTimestampStart": stamp("2026-08-24")}, {}, today) is None
    assert engine._earnings_date({"earningsTimestampStart": stamp("2026-11-17")}, {}, today) == "2026-11-17"
    assert engine._earnings_date({"earningsTimestampStart": stamp("2026-08-24"),
                                  "earningsTimestamp": stamp("2027-02-25")}, {}, today) == "2027-02-25"
    assert engine._earnings_date({}, {"earnings_timestamp": stamp("2026-11-20")}, today) == "2026-11-20"
    assert engine._earnings_date({}, {}, today) is None


@pytest.mark.unit
def test_validation_compares_the_picks_with_the_universe():
    ranked = [{"forward": {"d21": value, "d63": None}} for value in (10.0, 6.0, 2.0, -1.0, -4.0, -8.0)]
    stats = engine._validation(ranked, top=2)
    assert set(stats) == {"d21"}
    assert stats["d21"]["picks_mean"] == 8.0 and stats["d21"]["universe_median"] == 0.5
    assert stats["d21"]["picks_positive"] == 100.0 and stats["d21"]["picks_beating_median"] == 100.0


@pytest.mark.unit
def test_a_custom_list_is_ranked_against_its_market(monkeypatch):
    def members(name, tickers=None):
        if name == "custom":
            return [{"symbol": "WEAK", "kind": "stock", "market": "us"}, {"symbol": "THIN", "kind": "stock", "market": "us"}]
        assert name == "us_large"
        return [dict(row) for row in ROWS]

    monkeypatch.setattr(engine.universes, "members", members)
    monkeypatch.setattr(engine.yahoo_screen, "daily_bars",
                        lambda symbols, years=2: {s: FRAMES[s] for s in symbols if s in FRAMES})
    monkeypatch.setattr(engine.yahoo_screen, "profiles", lambda symbols, progress=None, **kw: {})
    result = engine.run_screen("custom", "swing", tickers=["WEAK", "THIN"], top=5)
    by_symbol = {c["symbol"]: c for c in result["candidates"]}
    assert set(by_symbol) == {"WEAK", "THIN"}                 # the reference names are not shown,
    assert by_symbol["WEAK"]["components"]["strength"] == 0.0  # but they set the percentiles,
    assert by_symbol["THIN"]["rank"] == 1                      # and a name you listed is never filtered out
    assert result["regime"]["measured"] == 5 and "measured against US large caps" in result["notes"][0]


@pytest.mark.unit
def test_the_regime_reads_the_benchmark_and_breadth():
    strong = {s: engine.price_factors(bars(0.002, seed=i)) for i, s in enumerate("ABCDE")}
    weak = {s: engine.price_factors(bars(-0.002, seed=i)) for i, s in enumerate("ABCDE")}
    assert engine.market_regime("SPY", bars(0.001, seed=9), strong)["state"] == "risk_on"
    assert engine.market_regime("SPY", bars(-0.001, seed=9), weak)["state"] == "risk_off"
    assert engine.market_regime("SPY", bars(0.001, seed=9), weak)["state"] == "mixed"
    assert engine.market_regime("SPY", None, strong)["state"] == "unknown"


@pytest.mark.unit
def test_unknown_inputs_are_refused(market):
    with pytest.raises(ValueError, match="Unknown universe"):
        engine.run_screen("nasdaq", "swing")
    with pytest.raises(ValueError, match="Unknown horizon"):
        engine.run_screen("us_large", "scalp")


@pytest.mark.unit
def test_universes_tell_kinds_and_markets_apart(monkeypatch):
    assert universe.kind_of("BTC-USD") == "crypto" and universe.market_of("BTC-USD") == "crypto"
    assert universe.kind_of("VAS.AX") == "etf" and universe.market_of("VAS.AX") == "au"
    assert universe.kind_of("NVDA") == "stock" and universe.market_of("NVDA") == "us"
    assert [row["symbol"] for row in universe.members("custom", [" nvda ", "NVDA", "bhp.ax", ""])] == ["NVDA", "BHP.AX"]
    monkeypatch.setattr(universe.crypto_market, "top_coins", lambda count: [
        {"symbol": "btc", "name": "Bitcoin", "market_cap": 1e12, "current_price": 60000.0},
        {"symbol": "usdt", "name": "Tether"}, {"symbol": "steth", "name": "Lido Staked Ether"},
        {"symbol": "sol", "name": "Solana", "market_cap": 5e10, "current_price": 70.0}])
    assert [row["symbol"] for row in universe.members("crypto_top")] == ["BTC-USD", "SOL-USD"]
    monkeypatch.setattr(universe.yahoo_screen, "equity_universe", lambda *a, **k: [
        {"symbol": "BHP.AX", "name": "BHP Group Limited"}, {"symbol": "VEU.AX", "name": "Vanguard All-World ex-US Shares Index ETF"}])
    assert [row["symbol"] for row in universe.members("asx_200")] == ["BHP.AX"]


class _Model:
    """A chat model that answers the structured call, or only in prose."""

    def __init__(self, answer=None, prose="## Market view\nprose only"):
        self.answer, self.prose, self.prompts = answer, prose, []

    def with_structured_output(self, schema):
        if self.answer is None:
            raise NotImplementedError("no structured output")
        outer = self

        class Bound:
            def with_config(self, config):
                return self

            def invoke(self, prompt):
                outer.prompts.append(prompt)
                return outer.answer

        return Bound()

    def invoke(self, prompt, config=None):
        self.prompts.append(prompt)
        return type("Message", (), {"content": self.prose})()


@pytest.fixture
def screened(market, monkeypatch):
    monkeypatch.setattr(research.google_news, "get_news_google",
                        lambda ticker, start, end: f"## {ticker} News\n- 2026-11-12 · Reuters · {ticker} raises guidance")
    return engine.run_screen("us_large", "swing", top=3)


@pytest.mark.unit
def test_the_evidence_pack_carries_the_numbers_the_setup_and_the_news(screened):
    pack = research.evidence_pack(screened["candidates"][0], "swing", screened["as_of"], live=True)
    assert pack.startswith("### LEAD — Leader Inc")
    assert "Screen: rank 1" in pack and "Weekly setup:" in pack and "invalidation" in pack
    assert "Fundamentals: P/E" in pack and "Sell side: 30 analysts" in pack
    assert "LEAD raises guidance" in pack


@pytest.mark.unit
def test_research_returns_typed_picks_and_ignores_tickers_it_was_not_given(screened):
    pick = {"conviction": 4, "thesis": "t", "catalysts": "c", "risks": "r", "plan": "p"}
    answer = research.ScreenResearch(market_view="Narrow leadership.", summary="Start with LEAD.", picks=[
        research.Pick(ticker="LEAD", verdict="Research now", **pick),
        research.Pick(ticker="TSLA", verdict="Research now", **pick),         # never in the evidence
        research.Pick(ticker="FLAT", verdict="Pass", **pick)])
    model = _Model(answer)
    out = research.research_shortlist(screened, model, count=3)
    assert [p["ticker"] for p in out["picks"]] == ["LEAD", "FLAT"]
    assert "### 1. LEAD — Research now (conviction 4/5)" in out["markdown"] and "## Summary" in out["markdown"]
    system, human = model.prompts[0]
    assert "Use only the evidence provided" in system[1] and "swing trade" in system[1]
    assert "## Market regime (SPY)" in human[1] and human[1].count("### ") == 3
    assert out["symbols"] == [c["symbol"] for c in screened["candidates"]]


@pytest.mark.unit
def test_research_falls_back_to_prose_when_the_provider_has_no_structured_output(screened):
    out = research.research_shortlist(screened, _Model(None), count=2)
    assert out["picks"] is None and out["markdown"].startswith("## Market view")


@pytest.mark.unit
def test_a_past_screen_is_researched_on_its_numbers_alone(market, monkeypatch):
    monkeypatch.setattr(research.google_news, "get_news_google", lambda *a: pytest.fail("today's news is not its news"))
    result = engine.run_screen("us_large", "swing", top=2, as_of="2026-07-31")
    pack = research.evidence_pack(result["candidates"][0], "swing", result["as_of"], live=not result["past"])
    assert "News" not in pack and "Screen: rank 1" in pack


def test_the_swing_score_leans_on_strength_and_trend_not_the_setup():
    # Walk-forward, the weekly setup ranked slightly against what followed: it breaks ties only.
    weights = engine.HORIZONS["swing"]["weights"]
    assert sum(weights.values()) == pytest.approx(1.0)
    assert weights["setup"] < weights["accumulation"] < weights["trend"] < weights["strength"]
