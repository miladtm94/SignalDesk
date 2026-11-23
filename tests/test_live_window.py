"""The live window: a run dated a few days back still reads today's snapshots.

Someone in Sydney analysing Friday's US close on Monday picks a date three days
old. Withholding the profile, statements, insider trades and consensus from
that run, as a backtest must, left it with prices alone. ``live_data_grace_days``
opens a window for such runs; it is 0 by default, so nothing changes for a
backtest or for upstream's behaviour.
"""
from __future__ import annotations

import pytest

from tradingagents.agents.context import build_instrument_context
from tradingagents.dataflows import date_window
from tradingagents.dataflows.config import run_config
from tradingagents.default_config import DEFAULT_CONFIG, news_vendor_chain

TODAY = "2026-11-16"


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(date_window, "get_current_date", lambda: TODAY)


@pytest.mark.unit
def test_the_default_keeps_every_past_date_point_in_time():
    assert DEFAULT_CONFIG["live_data_grace_days"] == 0
    assert date_window.is_historical("2026-11-15")
    assert not date_window.is_historical(TODAY)
    assert not date_window.in_live_window("2026-11-15")
    assert date_window.live_window_note("2026-11-15") == ""


@pytest.mark.unit
@pytest.mark.parametrize("day,historical", [("2026-11-16", False), ("2026-11-15", False), ("2026-11-12", False),
                                            ("2026-11-11", True), ("2026-08-01", True), ("2026-11-17", False)])
def test_a_run_inside_the_window_is_not_historical(day, historical):
    with run_config({"live_data_grace_days": 4}):
        assert date_window.is_historical(day) is historical


@pytest.mark.unit
def test_snapshots_are_served_inside_the_window_and_withheld_outside_it():
    with run_config({"live_data_grace_days": 4}):
        assert date_window.withhold_live_profile("2026-11-13", "NVDA") is None
        assert date_window.withhold_undisclosed_trades("2026-11-13", "NVDA") is None
        assert date_window.withhold_undated_statements("2026-11-13", "NXT.AX", "Balance Sheet") is None
        assert "withheld for this date" in date_window.withhold_live_profile("2026-10-01", "NVDA")
    assert "withheld for this date" in date_window.withhold_live_profile("2026-11-13", "NVDA")


@pytest.mark.unit
def test_the_agents_are_told_which_figures_are_todays():
    with run_config({"live_data_grace_days": 4}):
        context = build_instrument_context("NVDA", "stock", {"company_name": "NVIDIA", "sector": "Technology"},
                                           "2026-11-13")
        assert "inside the live window" in context and TODAY in context
        # Inside the window the identity is today's, as for a run dated today.
        assert "Sector: Technology" in context
        assert "live window" not in build_instrument_context("NVDA", "stock", {}, TODAY)
        assert "live window" not in build_instrument_context("NVDA", "stock", {}, "2026-08-01")


@pytest.mark.unit
def test_a_bad_setting_falls_back_to_strict():
    with run_config({"live_data_grace_days": "soon"}):
        assert date_window.live_grace_days() == 0
        assert date_window.is_historical("2026-11-15")


@pytest.mark.unit
def test_a_fund_is_described_as_a_fund():
    context = build_instrument_context("VAS.AX", "stock", {"company_name": "Vanguard Australian Shares",
                                                           "quote_type": "ETF"}, TODAY)
    assert "not a company" in context and "no financial statements" in context
    assert "not a company" not in build_instrument_context("NVDA", "stock", {"quote_type": "EQUITY"}, TODAY)


@pytest.mark.unit
def test_finnhub_joins_the_news_chain_only_with_a_key(monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert news_vendor_chain() == "google_news,yfinance"
    monkeypatch.setenv("FINNHUB_API_KEY", "k")
    assert news_vendor_chain() == "google_news,finnhub,yfinance"
