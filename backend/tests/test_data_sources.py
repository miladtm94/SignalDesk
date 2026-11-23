"""Data sources in the console: the live window, the check, the optional keys and the social tally."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.adapters import tradingagents_adapter as adapter
from backend.app.main import app
from backend.app.services.secrets import allowed_secret_names


def test_an_analysis_launched_by_hand_gets_the_live_window_and_a_backtest_cell_does_not(tmp_path):
    by_hand = adapter._build_config({}, tmp_path)
    cell = adapter._build_config({}, tmp_path, memory_log_path=tmp_path / "log.md")
    assert by_hand["live_data_grace_days"] == adapter.LIVE_DATA_GRACE_DAYS == 4
    assert cell["live_data_grace_days"] == 0


def test_a_finnhub_key_saved_after_start_up_joins_the_news_chain(tmp_path, monkeypatch):
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    assert adapter._build_config({}, tmp_path)["data_vendors"]["news_data"] == "google_news,yfinance"
    monkeypatch.setenv("FINNHUB_API_KEY", "k")
    assert adapter._build_config({}, tmp_path)["data_vendors"]["news_data"] == "google_news,finnhub,yfinance"


def test_sources_an_agent_fetches_itself_are_tallied_beside_the_tools():
    stats = adapter.StatsCallbackHandler()
    with adapter.data_coverage.recording(stats.record_source):
        adapter.data_coverage.record("stocktwits", "ok")
        adapter.data_coverage.record("reddit", "unavailable")
        adapter.data_coverage.record("reddit", "unavailable")
        adapter.data_coverage.record("bluesky", "not-an-outcome")
    data = stats.snapshot()["data"]
    assert data["social:stocktwits"]["ok"] == 1 and data["social:reddit"]["unavailable"] == 2
    assert "social:bluesky" not in data


def test_answers_about_the_wrong_kind_of_instrument_read_as_empty_not_as_data():
    assert adapter.data_outcome("NOT_A_FUND: NVDA is listed as EQUITY, not a fund.") == "empty"
    assert adapter.data_outcome("NOT_CRYPTO: NVDA is not a crypto pair.") == "empty"
    assert adapter.data_outcome("No SEC filings for BHP.AX: it does not file with the US SEC") == "empty"
    assert adapter.data_outcome("# Fund profile for SPY\n# Point-in-time as of: 2026-08-01\n\nFund holdings, costs "
                                "and returns are withheld for this date") == "withheld"
    assert adapter.data_outcome("# Crypto profile for SOL\n# As of: 2026-08-04\n\nWithheld for 2026-08-04: market "
                                "cap") == "withheld"
    assert adapter.data_outcome("# Fund profile for SPY\n# As of: 2026-11-16") == "ok"


def test_the_optional_keys_can_be_saved_and_are_listed_without_values(monkeypatch):
    assert {"FINNHUB_API_KEY", "SEC_EDGAR_USER_AGENT"} <= allowed_secret_names()
    assert "REDDIT_CLIENT_ID" not in allowed_secret_names()
    monkeypatch.setenv("FINNHUB_API_KEY", "super-secret-value")
    with TestClient(app) as client:
        body = client.get("/api/config/data-sources").json()
    finnhub = next(key for key in body["keys"] if key["name"] == "Finnhub")
    assert finnhub["configured"] is True and finnhub["env"] == ["FINNHUB_API_KEY"]
    assert "super-secret-value" not in str(body)


def test_the_check_reports_every_source_for_a_ticker(monkeypatch):
    seen = {}

    def check(ticker, as_of=None):
        seen.update(ticker=ticker, as_of=as_of)
        return {"ticker": ticker, "kind": "stock", "as_of": as_of or "2026-11-16", "working": 1, "applicable": 2,
                "sources": [{"id": "prices", "group": "Market", "label": "Daily prices", "status": "ok",
                             "seconds": 0.3, "chars": 2000, "detail": "Date,Close"}], "keys": []}

    monkeypatch.setattr("backend.app.api.config.check_data_sources", check)
    with TestClient(app) as client:
        ok = client.get("/api/config/data-sources/check", params={"ticker": " nxt.ax ", "as_of": "2026-11-13"})
        assert client.get("/api/config/data-sources/check", params={"ticker": "two words"}).status_code == 400
        assert client.get("/api/config/data-sources/check", params={"ticker": "NVDA", "as_of": "2999-01-01"}).status_code == 400
    assert ok.status_code == 200 and ok.json()["sources"][0]["status"] == "ok"
    assert seen == {"ticker": "NXT.AX", "as_of": "2026-11-13"}
