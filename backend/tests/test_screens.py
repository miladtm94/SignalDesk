"""Screens in the console: ranked on a worker thread, triaged by a model on request."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from backend.adapters import tradingagents_adapter as adapter
from backend.app.database import SessionLocal
from backend.app.main import app
from backend.app.models import Decision, Run, Screen
from backend.app.services import screens as service

RESULT = {
    "universe": "asx_200", "universe_label": "ASX 200", "horizon": "swing", "horizon_label": "Swing trade",
    "holding": "weeks to a few months", "as_of": "2026-11-16", "past": False, "screened": 187, "members": 198,
    "top": 5, "weights": {"strength": 0.35}, "component_labels": {"strength": "Relative strength"},
    "regime": {"state": "risk_on", "text": "Trending.", "benchmark": "^AXJO"},
    "candidates": [{"rank": 1, "symbol": "ANN.AX", "name": "Ansell", "score": 94.6},
                   {"rank": 2, "symbol": "CSL.AX", "name": "CSL", "score": 89.0}],
    "validation": None, "notes": [],
}
MODEL = {"llm_provider": "ollama", "deep_think_llm": "qwen3:latest", "count": 5}


@pytest.fixture
def ranked(monkeypatch):
    """A screen engine that answers at once, and records what it was asked."""
    asked = []

    def run(**kwargs):
        asked.append({key: value for key, value in kwargs.items() if key != "progress"})
        kwargs["progress"]("Downloading prices", 10, 198)
        return {**RESULT, "universe": kwargs["universe"]}

    monkeypatch.setattr(service, "run_market_screen", run)
    return asked


def _wait(client, screen_id, field="status", until=("completed", "failed")):
    for _ in range(200):
        body = client.get(f"/api/screens/{screen_id}").json()
        if body[field] in until:
            return body
        time.sleep(0.02)
    raise AssertionError(f"screen never reached {until}: {body}")


def test_the_catalog_lists_universes_and_horizons():
    with TestClient(app) as client:
        catalog = client.get("/api/screens/catalog").json()
    assert {"asx_200", "us_large", "crypto_top", "us_etfs", "asx_etfs", "custom"} <= {u["id"] for u in catalog["universes"]}
    assert [h["id"] for h in catalog["horizons"]] == ["swing", "invest"]
    assert abs(sum(catalog["horizons"][0]["weights"].values()) - 1) < 1e-9


def test_a_screen_is_ranked_and_stored_with_its_shortlist(ranked):
    with TestClient(app) as client:
        created = client.post("/api/screens", json={"universe": "asx_200", "horizon": "swing", "top": 5})
        assert created.status_code == 202
        body = _wait(client, created.json()["screen_id"])
        listed = client.get("/api/screens").json()[0]
    assert ranked == [{"universe": "asx_200", "horizon": "swing", "tickers": None, "top": 5, "as_of": None}]
    assert body["status"] == "completed" and body["progress"] is None and body["research_status"] is None
    assert body["result"]["candidates"][0]["symbol"] == "ANN.AX" and body["universe_label"] == "ASX 200"
    assert listed["leaders"] == ["ANN.AX", "CSL.AX"] and listed["regime"] == "risk_on" and listed["screened"] == 187


def test_a_custom_list_needs_tickers_and_is_cleaned(ranked):
    with TestClient(app) as client:
        assert client.post("/api/screens", json={"universe": "custom"}).status_code == 400
        assert client.post("/api/screens", json={"universe": "nasdaq"}).status_code == 400
        created = client.post("/api/screens", json={"universe": "custom", "horizon": "invest",
                                                    "tickers": [" nvda ", "NVDA", "nxt.ax"], "as_of": "2026-07-31"})
        _wait(client, created.json()["screen_id"])
    assert ranked[-1]["tickers"] == ["NVDA", "NXT.AX"] and ranked[-1]["as_of"] == "2026-07-31"
    assert ranked[-1]["horizon"] == "invest"


def test_a_failed_screen_says_why(monkeypatch):
    def down(**kwargs):
        raise RuntimeError("Yahoo Finance price download failed: Timeout")

    monkeypatch.setattr(service, "run_market_screen", down)
    with TestClient(app) as client:
        created = client.post("/api/screens", json={"universe": "us_large"})
        body = _wait(client, created.json()["screen_id"])
    assert body["status"] == "failed" and "price download failed" in body["error_message"]


def test_research_runs_with_the_screen_and_can_be_asked_again(ranked, monkeypatch):
    monkeypatch.setattr("backend.app.api.screens.get_provider_configuration",
                        lambda: {"providers": [{"id": "ollama", "configured": True}]})
    calls = []

    def research(**kwargs):
        calls.append({key: value for key, value in kwargs.items() if key not in ("progress", "result")})
        return {"markdown": "## Market view\nFine.", "picks": [{"ticker": "ANN.AX", "verdict": "Research now"}],
                "symbols": ["ANN.AX", "CSL.AX"], "usage": {"llm_calls": 1}}

    monkeypatch.setattr(service, "research_screen", research)
    with TestClient(app) as client:
        created = client.post("/api/screens", json={"universe": "asx_200", "research": MODEL})
        screen_id = created.json()["screen_id"]
        body = _wait(client, screen_id, field="research_status")
        assert body["research"]["picks"][0]["ticker"] == "ANN.AX" and body["research_status"] == "completed"
        again = client.post(f"/api/screens/{screen_id}/research", json={**MODEL, "count": 3})
        assert again.status_code == 202
        for _ in range(200):
            if len(calls) == 2:
                break
            time.sleep(0.02)
        _wait(client, screen_id, field="research_status")
    assert calls[0]["count"] == 5 and calls[1]["count"] == 3
    # The triage runs on one model: the deep one stands in for the quick tier.
    assert calls[0]["config_overrides"]["deep_think_llm"] == "qwen3:latest"
    assert calls[0]["config_overrides"]["quick_think_llm"] == "qwen3:latest"


def test_a_research_failure_keeps_the_ranking(ranked, monkeypatch):
    monkeypatch.setattr("backend.app.api.screens.get_provider_configuration",
                        lambda: {"providers": [{"id": "ollama", "configured": True}]})

    def refuse(**kwargs):
        raise RuntimeError("Claude plan usage limit reached")

    monkeypatch.setattr(service, "research_screen", refuse)
    with TestClient(app) as client:
        created = client.post("/api/screens", json={"universe": "asx_200", "research": MODEL})
        body = _wait(client, created.json()["screen_id"], field="research_status")
    assert body["status"] == "completed" and body["result"]["candidates"]
    assert body["research_status"] == "failed" and "usage limit" in body["research_error"]


def test_research_needs_a_configured_provider_and_a_finished_screen(ranked, monkeypatch):
    monkeypatch.setattr("backend.app.api.screens.get_provider_configuration", lambda: {"providers": []})
    with TestClient(app) as client:
        refused = client.post("/api/screens", json={"universe": "asx_200", "research": MODEL})
        assert refused.status_code == 400 and "not configured" in refused.json()["detail"]
        monkeypatch.setattr("backend.app.api.screens.get_provider_configuration",
                            lambda: {"providers": [{"id": "ollama", "configured": True}]})
        assert client.post("/api/screens/missing/research", json=MODEL).status_code == 404
        with SessionLocal.begin() as session:
            session.add(Screen(id="still-running", universe="asx_200", horizon="swing", params={}, status="running"))
        assert client.post("/api/screens/still-running/research", json=MODEL).status_code == 409
        assert client.delete("/api/screens/still-running").status_code == 409


def test_a_candidate_shows_its_latest_full_analysis(ranked):
    from datetime import date

    with SessionLocal.begin() as session:
        session.add(Run(id="run-ann", ticker="ANN.AX", trade_date=date(2026, 11, 14), selected_analysts=["market"],
                        llm_provider="ollama", deep_think_llm="m", quick_think_llm="m", status="completed"))
        session.add(Decision(run_id="run-ann", rating="Overweight"))
    with TestClient(app) as client:
        created = client.post("/api/screens", json={"universe": "asx_200"})
        body = _wait(client, created.json()["screen_id"])
        assert client.delete(f"/api/screens/{body['id']}").status_code == 204
        assert client.get(f"/api/screens/{body['id']}").status_code == 404
    assert body["analyses"] == {"ANN.AX": {"run_id": "run-ann", "trade_date": "2026-11-14", "status": "completed",
                                           "rating": "Overweight"}}


def test_a_restart_fails_what_was_in_flight():
    with SessionLocal.begin() as session:
        session.add(Screen(id="mid-screen", universe="asx_200", horizon="swing", params={}, status="running"))
        session.add(Screen(id="mid-research", universe="asx_200", horizon="swing", params={}, status="completed",
                           result=RESULT, research_status="running"))
    service.screens.recover_interrupted()
    with SessionLocal() as session:
        assert session.get(Screen, "mid-screen").status == "failed"
        triage = session.get(Screen, "mid-research")
        assert triage.status == "completed" and triage.research_status == "failed"


def test_results_are_stored_as_plain_json():
    import numpy as np

    tree = adapter._jsonable_tree({"score": np.float64(81.5), "count": np.int64(3), "missing": float("nan"),
                                   "ok": np.bool_(True), "levels": (1.5, None), 7: "seven"})
    assert tree == {"score": 81.5, "count": 3, "missing": None, "ok": True, "levels": [1.5, None], "7": "seven"}
