"""The run's signal gauge, the move it means for the book, the strategy block and the track record."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace as NS

import pytest

from backend.adapters import tradingagents_adapter as adapter
from backend.app.services import signals, track_record
from tradingagents.agents.signaldesk_strategy import render_strategy, strategy_sessions
from tradingagents.screener.research import build_prompt, holdings_block

PM = """**Rating**: Underweight

**Action Now**: Wait for pullback

**Executive Summary**: Stay out at 594.

**Time Horizon**: 3-6 months

**Position Plan**:

| Tranche | Side | Price | Size | Trigger |
| --- | --- | --- | --- | --- |
| 1 | Buy | 480 | 2% of available cash | weekly buy zone |
| 2 | Sell | 650 | 50% of position | first resistance |
"""
SECTIONS = [
    NS(section_key="portfolio_manager", content_md=PM),
    NS(section_key="research_manager", content_md="**Recommendation**: Underweight\n\n**Rationale**: close call."),
    NS(section_key="trader", content_md="**Action**: Hold\n\n**Reasoning**: no position."),
    NS(section_key="sentiment_report", content_md="**Overall Sentiment:** **Mildly Bearish** (Score: 3.5/10)\n"),
]


def test_the_views_add_up_to_one_score_in_the_rating_zone():
    signal = signals.run_signal(NS(rating="Underweight"), SECTIONS, {"cash": 10000, "currency": "USD", "units": 0})
    readings = {f["key"]: f["reading"] for f in signal["factors"]}
    assert readings == {"rating": "Underweight", "research": "Underweight", "trader": "Hold",
                        "sentiment": "Mildly Bearish 3.5/10", "timing": "Wait for pullback"}
    assert signal["zone"] == "Underweight" and -60 < signal["score"] < -20
    assert signal["horizon"] == "3-6 months"
    # Mildly Bearish is read as itself, not as Bearish.
    assert next(f for f in signal["factors"] if f["key"] == "sentiment")["value"] == -30


def test_a_bearish_call_on_a_name_not_held_means_do_not_buy():
    move = signals.run_signal(NS(rating="Underweight"), SECTIONS, {"cash": 10000, "currency": "USD", "units": 0})["move"]
    assert move["headline"] == "Avoid: don't open a position" and "480" in move["detail"]
    short = signals.run_signal(NS(rating="Underweight"), SECTIONS, {"cash": 0, "units": 0}, {"allow_short": True})
    assert short["move"]["headline"].startswith("Short candidate")


def test_a_bearish_call_on_a_held_name_trims_whole_units():
    move = signals.your_move("Underweight", "Take profit", [{"side": "sell", "price": 650.0, "size_pct": 33.0,
                                                           "trigger": "resistance"}], {"units": 85, "cash": 0})
    assert move["headline"] == "Trim about 28 of your 85 units" and "650" in move["detail"]


def test_a_bullish_call_sizes_the_first_buy_from_cash():
    move = signals.your_move("Overweight", "Buy now", [{"side": "buy", "price": 120.0, "size_pct": 4.0, "trigger": ""}],
                             {"units": 0, "cash": 50000, "currency": "USD"})
    assert move["headline"] == "Open a position" and "about 2,000 USD" in move["detail"]
    assert signals.your_move("Overweight", "Wait for pullback", [], {"units": 10, "cash": 0})["headline"].startswith(
        "Hold your 10 units")
    assert signals.your_move("Hold", None, [], None)["headline"].startswith("Hold if you own it")


def test_no_final_rating_no_signal():
    assert signals.run_signal(None, []) is None
    assert signals.run_signal(NS(rating=None), SECTIONS) is None     # a failed run's partial views
    trim = signals.your_move("Underweight", None, [{"side": "sell", "price": 1.0, "size_pct": 8.3, "trigger": ""}],
                             {"units": 12.0035, "cash": 0})
    assert trim["headline"] == "Trim about 1 of your 12 units"


def test_zones_cover_the_scale():
    assert [signals.zone_for(v)[0] for v in (-100, -40, 0, 40, 100)] == [
        "Strong sell", "Underweight", "Neutral", "Overweight", "Strong buy"]


def test_a_screen_candidate_is_read_on_the_same_gauge():
    candidate = {"score": 90, "structure": {"stance": "buy_zone", "label": "In the weekly buy zone"},
                 "metrics": {"checks_passed": 7, "checks_total": 8}}
    up = signals.screen_signal(candidate, "swing", "risk_on")
    assert up["zone"] == "Overweight" and up["score"] == 59 and up["conviction"] == "High"   # numbers alone
    backed = signals.screen_signal(candidate, "swing", "risk_on", {"verdict": "Research now", "conviction": 5})
    assert backed["zone"] == "Strong buy"
    passed = signals.screen_signal(candidate, "swing", "risk_off", {"verdict": "Pass", "conviction": 5})
    assert passed["score"] < up["score"] and any(f["key"] == "triage" for f in passed["factors"])
    decorated = signals.with_screen_signals({"horizon": "swing", "regime": {"state": "mixed"},
                                             "candidates": [{"symbol": "X", **candidate}]}, None)
    assert decorated["candidates"][0]["signal"]["factors"]


def test_the_strategy_block_names_the_horizon_and_the_long_only_rule():
    text = render_strategy("swing")
    assert "2 to 8 weeks" in text and "long only" in text and "do not buy" in text
    assert "sell short" in render_strategy("position", allow_short=True)
    assert render_strategy(None) == "" and strategy_sessions("position") == 60


def test_a_trading_strategy_carries_the_decision_discipline():
    # Routine macro dates size a trade rather than delay it, and a Buy leaves an order for today.
    for strategy in ("swing", "position"):
        text = render_strategy(strategy)
        assert "reason to size a position, not to delay it" in text and "place today" in text
    assert "Decision discipline" not in render_strategy("long_term")


def test_the_book_block_states_what_the_caller_can_do():
    book = adapter.ConsolePortfolio.model_validate({"cash": 100000, "currency": "USD", "positions": [
        {"ticker": "NVDA", "quantity": 60, "average_price": 160, "currency": "USD"},
        {"ticker": "GOOGL", "quantity": 10, "average_price": 300, "currency": "USD"}]})
    fingerprint = book.fingerprint()
    held = book.for_run(120.0, "swing", False).render("NVDA")
    assert "worth about 7,200 USD, -25.0% against its average price" in held
    assert "about 7% of the book" in held and "add, hold, trim or sell the 60 units" in held
    assert "Strategy: Swing trade" in held
    flat = book.for_run(None, None, False).render("MU")
    assert "Underweight and Sell both mean do not buy" in flat
    # A run's extras are not part of the book: a resumed run still matches its checkpoint.
    assert book.fingerprint() == fingerprint
    # Without for_run the block is the one older runs read.
    plain = adapter.ConsolePortfolio.model_validate(book.model_dump()).render("NVDA")
    assert "Executable now" not in plain


def test_the_strategy_note_joins_the_instrument_context(monkeypatch):
    monkeypatch.setattr(adapter.TradingAgentsGraph, "resolve_instrument_context",
                        lambda self, ticker, asset_type="stock", trade_date=None: "The instrument is NVDA.")
    graph = adapter.ConsoleTradingAgentsGraph.__new__(adapter.ConsoleTradingAgentsGraph)
    graph.strategy_note = render_strategy("position")
    assert graph.resolve_instrument_context("NVDA").startswith("The instrument is NVDA. The caller's strategy")


def test_a_sweep_is_scored_over_its_strategy_horizon(tmp_path):
    assert adapter._build_config({"strategy": "swing"}, tmp_path, tmp_path / "log.md")["holding_period_days"] == 20
    assert adapter._build_config({"strategy": "swing"}, tmp_path)["holding_period_days"] == 5   # the live log


def test_the_triage_is_told_what_is_already_held():
    block = holdings_block([{"ticker": "nvda", "quantity": 60}, {"ticker": "CSL.AX", "quantity": 5}], ["NVDA", "MU"])
    assert "Already held: NVDA (60 units)" in block and "Also held: CSL.AX" in block
    result = {"horizon": "swing", "regime": {"benchmark": "SPY", "text": "Mixed."}, "screened": 2,
              "universe_label": "US", "as_of": "2026-11-20", "near_highs": 0, "near_lows": 0}
    _system, human = build_prompt(result, ["pack"], block)
    assert human[1].endswith(block)
    assert holdings_block(None, ["NVDA"]) == ""


def _closes(start: float, step: float, days: int = 50):
    out = []
    day = date(2026, 9, 1).toordinal()
    for i in range(days):
        out.append((date.fromordinal(day + i).isoformat(), start + step * i))
    return out


def test_the_track_record_scores_calls_against_their_index(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app.database import SessionLocal
    from backend.app.main import app
    from backend.app.models import Decision, Run

    monkeypatch.setattr(track_record, "_cache", {})
    prices = {"UPCO": _closes(100, 1), "DOWNCO": _closes(100, -0.5), "SPY": _closes(100, 0.1)}
    monkeypatch.setattr(track_record, "daily_closes", lambda symbol: prices[symbol])   # others: no prices
    monkeypatch.setattr(track_record, "benchmark_for", lambda ticker: "SPY")
    base = {"asset_type": "stock", "selected_analysts": ["market"], "llm_provider": "ollama", "deep_think_llm": "m",
            "quick_think_llm": "m", "max_debate_rounds": 1, "max_risk_discuss_rounds": 1, "checkpoint_enabled": False,
            "output_language": "English", "config_snapshot": {"strategy": "swing"}, "estimated_cost_usd": 0,
            "status": "completed"}
    client = TestClient(app).__enter__()     # start-up creates the tables
    with SessionLocal.begin() as session:
        for ident, ticker, rating, book in (("tr-up", "UPCO", "Overweight", None),
                                            ("tr-down", "DOWNCO", "Underweight", {"cash": 1, "positions": []}),
                                            ("tr-wrong", "UPCO", "Sell", None)):
            session.add(Run(id=ident, ticker=ticker, trade_date=date(2026, 9, 2), portfolio_snapshot=book, **base))
            session.add(Decision(run_id=ident, rating=rating))
    try:
        record = client.get("/api/track-record").json()
        five = record["horizons"][0]
        calls = {c["run_id"]: c for c in record["calls"] if c["run_id"].startswith("tr-")}
        assert calls["tr-up"]["outcomes"]["5"]["alpha"] > 0 and calls["tr-down"]["outcomes"]["5"]["alpha"] < 0
        assert five["scored"] >= 3 and five["hits"] >= 2
        assert calls["tr-down"]["move"] == "Avoid: don't open a position" and calls["tr-down"]["held"] == 0
        assert calls["tr-up"]["outcomes"]["20"] is not None and calls["tr-up"]["outcomes"]["60"] is None
        assert record["bearish_on_unheld"] >= 1
    finally:
        with SessionLocal.begin() as session:
            for ident in ("tr-up", "tr-down", "tr-wrong"):
                session.query(Decision).filter_by(run_id=ident).delete()
                session.query(Run).filter_by(id=ident).delete()
        client.__exit__(None, None, None)


@pytest.mark.parametrize("text,stance", [("**Action Now**: Buy now", "Buy now"), ("Action Now: Exit", "Exit")])
def test_timing_is_read_from_the_action_now_line(text, stance):
    signal = signals.run_signal(NS(rating="Hold"), [NS(section_key="portfolio_manager", content_md=text)])
    assert next(f for f in signal["factors"] if f["key"] == "timing")["reading"] == stance


# --- symbols: a ticker is checked before it is analysed or priced ------------------------------

BTC_FUND = {"symbol": "BTC", "name": "Grayscale Bitcoin Mini Trust ETF", "kind": "etf", "kind_label": "ETF",
            "asset_type": "stock", "currency": "USD", "last_close": 25.78, "as_of": "2026-11-20",
            "alternative": {"symbol": "BTC-USD", "name": "Bitcoin USD", "kind": "crypto", "kind_label": "Crypto",
                            "asset_type": "crypto", "currency": "USD", "last_close": 60926.0,
                            "as_of": "2026-11-23"}}


def test_a_coin_held_under_its_bare_code_is_flagged():
    from backend.app.services import portfolio as portfolio_service

    original = portfolio_service.resolve_symbol
    portfolio_service.resolve_symbol = lambda ticker, asset_type=None: BTC_FUND
    try:
        quote = portfolio_service._quote("BTC", {"ticker": "BTC", "average_price": 102984.37, "account": "Kraken"})
        assert quote["last_close"] == 25.78 and quote["name"].startswith("Grayscale")
        assert quote["suggestion"]["symbol"] == "BTC-USD" and quote["suggestion"]["likely"] is True
        assert "Kraken" in quote["suggestion"]["reason"]
        # Without the account, the average price decides: 100k is Bitcoin's, not the fund's 25.
        by_price = portfolio_service._quote("BTC", {"ticker": "BTC", "average_price": 102984.37, "account": "IBKR"})
        assert by_price["suggestion"]["likely"] is True
        fund_holder = portfolio_service._quote("BTC", {"ticker": "BTC", "average_price": 31.0, "account": "IBKR"})
        assert fund_holder["suggestion"]["likely"] is False          # a note only: they may hold the fund
    finally:
        portfolio_service.resolve_symbol = original


def test_a_launch_is_refused_for_a_ticker_with_no_prices(monkeypatch):
    from fastapi.testclient import TestClient

    from backend.app.api import runs as runs_api
    from backend.app.main import app
    from backend.app.services import orchestrator as orchestrator_module, symbols

    monkeypatch.setattr(runs_api, "checked_instrument", symbols.checked_instrument)
    monkeypatch.setattr(orchestrator_module.orchestrator, "start", lambda run_id: None)
    monkeypatch.setattr(symbols, "resolve_symbol", lambda ticker, asset_type=None: (
        None if ticker == "ZZQQX" else {**BTC_FUND["alternative"]} if asset_type == "crypto" else BTC_FUND))
    run = {"trade_date": "2026-11-20", "selected_analysts": ["market"], "llm_provider": "ollama",
           "deep_think_llm": "qwen3:latest", "quick_think_llm": "qwen3:latest"}
    with TestClient(app) as client:
        refused = client.post("/api/runs", json={**run, "ticker": "ZZQQX"})
        assert refused.status_code == 400 and "no prices for ZZQQX" in refused.json()["detail"]
        launched = client.post("/api/runs", json={**run, "ticker": "BTC", "asset_type": "crypto"})
        assert launched.status_code == 202, launched.text
        detail = client.get(f"/api/runs/{launched.json()['run_id']}").json()
        assert detail["ticker"] == "BTC-USD" and detail["asset_type"] == "crypto"   # the coin, not the fund
        client.delete(f"/api/runs/{launched.json()['run_id']}")


def test_an_unreachable_lookup_lets_the_launch_through(monkeypatch):
    from backend.app.services import symbols

    def down(ticker, asset_type=None):
        raise symbols.SymbolLookupUnavailable("offline")

    monkeypatch.setattr(symbols, "resolve_symbol", down)
    assert symbols.checked_instrument("NVDA", "stock") == ("NVDA", "stock")
