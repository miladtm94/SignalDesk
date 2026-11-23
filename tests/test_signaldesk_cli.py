"""The CLI's `screen` and `sources` commands print what the engine and the check return."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

import cli.main as m
from cli import signaldesk_commands as commands

RESULT = {
    "universe_label": "ASX 200", "horizon_label": "Swing trade", "holding": "weeks to a few months",
    "as_of": "2026-11-16", "screened": 187, "members": 198,
    "regime": {"state": "risk_on", "text": "Trending."},
    "candidates": [{"rank": 1, "symbol": "ANN.AX", "name": "Ansell Limited", "score": 94.6,
                    "metrics": {"ret_3m": 0.33, "ret_12m": 0.35}, "structure": {"label": "In the buy zone"},
                    "reasons": ["Relative strength 98 of 99", "7 of 7 trend checks"], "flags": []}],
    "validation": {"d21": {"sessions": 21, "picks": 20, "picks_mean": 3.0, "picks_median": 2.0,
                           "universe_median": 1.9, "picks_positive": 65.0, "picks_beating_median": 50.0}},
    "notes": ["Left out: 7 trade too little."],
}


@pytest.fixture
def runner():
    return CliRunner()


@pytest.mark.unit
def test_screen_prints_the_regime_the_shortlist_and_the_outcome(runner, monkeypatch):
    asked = {}

    def screen(universe, horizon, **kwargs):
        asked.update(universe=universe, horizon=horizon, **{k: v for k, v in kwargs.items() if k != "progress"})
        return RESULT

    monkeypatch.setattr(commands, "run_screen", screen)
    result = runner.invoke(m.app, ["screen", "ASX_200", "--horizon", "swing", "--top", "5", "--as-of", "2026-07-31"])
    assert result.exit_code == 0, result.output
    assert asked == {"universe": "asx_200", "horizon": "swing", "top": 5, "as_of": "2026-07-31", "tickers": None}
    # The table wraps to the test terminal's 80 columns, so only single cells are looked for.
    assert "risk-on" in result.output and "ANN.AX" in result.output and "+33%" in result.output
    assert "After 21 sessions" in result.output and "Left out: 7 trade too little." in result.output


@pytest.mark.unit
def test_screen_reports_a_setup_failure_in_one_line(runner, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError("Unknown universe 'nasdaq'")

    monkeypatch.setattr(commands, "run_screen", refuse)
    result = runner.invoke(m.app, ["screen", "nasdaq"])
    assert result.exit_code == 1 and "Unknown universe" in result.output and "Traceback" not in result.output


@pytest.mark.unit
def test_sources_lists_each_source_and_the_keys_still_to_add(runner, monkeypatch):
    monkeypatch.setattr(commands, "check_sources", lambda ticker, date, config: {
        "ticker": "NXT.AX", "kind": "stock", "as_of": "2026-11-16", "working": 1, "applicable": 2,
        "sources": [
            {"group": "Market", "label": "Daily prices", "status": "ok", "seconds": 0.3, "chars": 1692, "detail": "x"},
            {"group": "Social", "label": "Reddit posts", "status": "unavailable", "seconds": 0.1, "chars": 0,
             "detail": "Reddit refuses anonymous search"}],
        "keys": [{"name": "Finnhub", "env": ["FINNHUB_API_KEY"], "unlocks": "News summaries", "how": "finnhub.io",
                  "configured": False}]})
    result = runner.invoke(m.app, ["sources", "nxt.ax"])
    assert result.exit_code == 0, result.output
    assert "1 of 2 applicable sources returned data" in result.output
    assert "working" in result.output and "unavailable" in result.output and "FINNHUB_API_KEY" in result.output


@pytest.mark.unit
def test_help_lists_the_signaldesk_commands(runner):
    output = runner.invoke(m.app, ["--help"]).output
    assert "screen" in output and "sources" in output and "backtest" in output
