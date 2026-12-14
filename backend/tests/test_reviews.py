"""Portfolio reviews in the console: the saved book measured on a worker thread, advised on by a model."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from backend.app import database
from backend.app.database import SessionLocal
from backend.app.main import app
from backend.app.models import Decision, PortfolioReview, Run, RunSection, Screen
from backend.app.services import reviews as service

BOOK = {"cash": 10000, "currency": "AUD", "positions": [
    {"ticker": "NVDA", "quantity": 10, "average_price": 120.0, "currency": "USD"},
    {"ticker": "NXT.AX", "quantity": 100, "average_price": 14.0, "currency": "AUD"}]}
ANALYTICS = {
    "as_of": "2026-11-26", "generated": "2026-11-27", "currency": "AUD", "strategy": "position",
    "risk_profile": "balanced", "limits": {"max_position": 12.0, "max_cluster": 50.0, "max_vol_ratio": 1.15,
                                           "label": "Balanced", "fund_multiple": 3.0, "cash_band": [5.0, 25.0]},
    "totals": {"value": 14000.0, "invested": 4000.0, "cash": 10000.0, "cash_pct": 71.4, "priced": 2, "positions": 2,
               "pnl": 300.0, "pnl_pct": 8.0},
    "holdings": [{"ticker": "NVDA", "weight": 20.0}, {"ticker": "NXT.AX", "weight": 8.6}],
    "health": {"score": 61, "grade": "C", "components": [], "flags": []},
    "risk": {"return_1y": 12.5, "benchmark_return_1y": 9.0},
    "performance": {"windows": [], "blend": [], "benchmarks": [], "chart": {"dates": [], "series": {}}},
    "allocation": {"kind": [], "market": [], "currency": [], "sector": []}, "concentration": {"top_holding": "NVDA",
    "top_weight": 20.0, "top5_weight": 28.6}, "clusters": [], "regime": [], "notes": [],
}
MODEL = {"llm_provider": "ollama", "deep_think_llm": "qwen3:latest"}


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        test_client.delete("/api/portfolio")
        yield test_client
        test_client.delete("/api/portfolio")


@pytest.fixture
def measured(monkeypatch):
    """A review engine that answers at once, and records what it was asked."""
    asked = []

    def review(**kwargs):
        asked.append({key: value for key, value in kwargs.items() if key != "progress"})
        kwargs["progress"]("Downloading two years of prices", 3, 9)
        return ANALYTICS

    monkeypatch.setattr(service, "review_portfolio", review)
    return asked


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr("backend.app.api.reviews.get_provider_configuration",
                        lambda: {"providers": [{"id": "ollama", "configured": True}]})


def _wait(client, review_id, field="status", until=("completed", "failed")):
    for _ in range(200):
        body = client.get(f"/api/reviews/{review_id}").json()
        if body[field] in until:
            return body
        time.sleep(0.02)
    raise AssertionError(f"review never reached {until}: {body}")


def test_a_review_needs_a_book_with_positions(client, measured):
    assert client.post("/api/reviews", json={}).status_code == 400
    client.put("/api/portfolio", json={"cash": 500, "currency": "AUD", "positions": []})
    flat = client.post("/api/reviews", json={})
    assert flat.status_code == 400 and "flat" in flat.json()["detail"]
    assert measured == []


def test_the_book_is_measured_and_kept_as_it_was(client, measured):
    client.put("/api/portfolio", json=BOOK)
    catalog = client.get("/api/reviews/catalog").json()
    assert catalog["book_currency"] == "AUD" and catalog["positions"] == 2
    assert [p["id"] for p in catalog["risk_profiles"]] == ["conservative", "balanced", "growth", "aggressive"]
    created = client.post("/api/reviews", json={"risk_profile": "growth", "strategy": "swing", "notes": "Retire 2040"})
    assert created.status_code == 202
    body = _wait(client, created.json()["review_id"])
    assert measured[0]["risk_profile"] == "growth" and measured[0]["strategy"] == "swing"
    # The book's currency is used when none is named.
    assert measured[0]["currency"] == "AUD" and body["params"]["currency"] == "AUD"
    assert body["advice_status"] is None and body["analytics"]["health"]["grade"] == "C"
    # A later edit of Holdings leaves the review's book as it was.
    client.put("/api/portfolio", json={**BOOK, "positions": BOOK["positions"][:1]})
    again = client.get(f"/api/reviews/{body['id']}").json()
    assert len(again["book_snapshot"]["positions"]) == 2
    listed = next(item for item in client.get("/api/reviews").json() if item["id"] == body["id"])
    assert listed["score"] == 61 and listed["value"] == 14000 and listed["return_1y"] == 12.5
    report = client.get(f"/api/reviews/{body['id']}/report.md")
    assert report.status_code == 200 and report.headers["content-type"].startswith("text/markdown")
    assert "# Portfolio review — 2026-11-26" in report.text
    assert client.delete(f"/api/reviews/{body['id']}").status_code == 204
    assert client.get(f"/api/reviews/{body['id']}").status_code == 404


def test_a_failed_measurement_says_why(client, monkeypatch):
    client.put("/api/portfolio", json=BOOK)

    def down(**kwargs):
        raise ValueError("Prices could not be read: Yahoo Finance price download failed")

    monkeypatch.setattr(service, "review_portfolio", down)
    created = client.post("/api/reviews", json={"advice": None})
    body = _wait(client, created.json()["review_id"])
    assert body["status"] == "failed" and "price download failed" in body["error_message"]


def test_advice_runs_with_the_review_and_can_be_asked_again(client, measured, configured, monkeypatch):
    client.put("/api/portfolio", json=BOOK)
    calls = []

    def advise(**kwargs):
        calls.append({key: value for key, value in kwargs.items() if key not in ("progress", "analytics")})
        return {"markdown": "# Portfolio review\n\n## Summary\n\nTrim NVDA.", "positions": [],
                "plan": {"summary": "Trim NVDA."},
                "sizing": {"orders": [{"ticker": "NVDA", "action": "Trim"}, {"ticker": "NXT.AX", "action": "Hold"}],
                           "warnings": []}, "usage": {"llm_calls": 3}}

    monkeypatch.setattr(service, "advise_portfolio", advise)
    assert client.post("/api/reviews", json={"advice": {**MODEL, "llm_provider": "nope"}}).status_code == 400
    created = client.post("/api/reviews", json={"allow_short": True, "notes": "No more tech",
                                                "advice": {**MODEL, "position_tier": "quick"}})
    review_id = created.json()["review_id"]
    body = _wait(client, review_id, field="advice_status")
    assert body["advice_status"] == "completed" and body["advice"]["plan"]["summary"] == "Trim NVDA."
    assert body["actions"] == {"Trim": 1, "Hold": 1}
    assert calls[0]["allow_short"] is True and calls[0]["notes"] == "No more tech"
    assert calls[0]["position_tier"] == "quick"
    # One model can do both tiers: the deep one stands in for the quick.
    assert calls[0]["config_overrides"]["quick_think_llm"] == "qwen3:latest"
    assert "## Summary" in client.get(f"/api/reviews/{review_id}/report.md").text
    again = client.post(f"/api/reviews/{review_id}/advice", json={**MODEL, "deep_think_llm": "llama3"})
    assert again.status_code == 202
    for _ in range(200):
        if len(calls) == 2:
            break
        time.sleep(0.02)
    _wait(client, review_id, field="advice_status")
    assert calls[1]["config_overrides"]["deep_think_llm"] == "llama3"


def test_the_desk_s_last_analysis_and_the_latest_screen_reach_the_advice():
    base = {"asset_type": "stock", "selected_analysts": ["market"], "llm_provider": "ollama", "deep_think_llm": "m",
            "quick_think_llm": "m", "max_debate_rounds": 1, "max_risk_discuss_rounds": 1, "checkpoint_enabled": False,
            "output_language": "English", "config_snapshot": {"strategy": "position"}, "estimated_cost_usd": 0,
            "status": "completed"}
    recent, old = date.today() - timedelta(days=3), date.today() - timedelta(days=200)
    with TestClient(app):
        with SessionLocal.begin() as session:
            session.add(Run(id="rv-new", ticker="NVDA", trade_date=recent, **base))
            session.add(Decision(run_id="rv-new", rating="Overweight"))
            session.add(RunSection(run_id="rv-new", section_key="portfolio_manager",
                                   content_md="**Rating**: Overweight\n\n**Action Now**: Wait for pullback"))
            session.add(Run(id="rv-old", ticker="NXT.AX", trade_date=old, **base))
            session.add(Decision(run_id="rv-old", rating="Sell"))
            session.add(Screen(id="rv-screen", universe="asx_200", horizon="invest", status="completed", params={},
                               result={"universe_label": "ASX 200", "horizon": "invest", "horizon_label": "Long-term",
                                       "as_of": recent.isoformat(), "past": False,
                                       "candidates": [{"symbol": "CSL.AX", "price": 200.0}]},
                               research={"picks": [{"ticker": "CSL.AX", "verdict": "Research now"}]},
                               research_status="completed"))
        try:
            found = service.desk_analyses(["NVDA", "NXT.AX", "MSFT"])
            assert set(found) == {"NVDA"}     # NXT.AX's analysis is too old to count
            assert found["NVDA"]["rating"] == "Overweight" and found["NVDA"]["action_now"] == "Wait for pullback"
            assert found["NVDA"]["strategy"] == "position" and found["NVDA"]["signal"] is not None
            assert set(service.desk_analyses(["NVDA", "NXT.AX"], days=3650)) == {"NVDA", "NXT.AX"}
            screen = service.latest_screen()
            assert screen["universe_label"] == "ASX 200" and screen["picks"][0]["verdict"] == "Research now"
        finally:
            with SessionLocal.begin() as session:
                session.query(RunSection).filter(RunSection.run_id.in_(["rv-new", "rv-old"])).delete()
                session.query(Decision).filter(Decision.run_id.in_(["rv-new", "rv-old"])).delete()
                session.query(Run).filter(Run.id.in_(["rv-new", "rv-old"])).delete()
                session.query(Screen).filter_by(id="rv-screen").delete()


def test_a_restart_marks_unfinished_reviews_failed(client):
    with SessionLocal.begin() as session:
        session.add(PortfolioReview(id="rv-stuck", params={}, book_snapshot=BOOK, status="running",
                                    advice_status="queued"))
    service.reviews.recover_interrupted()
    body = client.get("/api/reviews/rv-stuck").json()
    assert body["status"] == "failed" and body["advice_status"] == "failed"
    assert "restarted" in body["error_message"]
    client.delete("/api/reviews/rv-stuck")


def test_the_reviews_table_is_created_in_an_older_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.sqlite3'}")
    tables = [table for name, table in database.Base.metadata.tables.items() if name != "portfolio_reviews"]
    database.Base.metadata.create_all(engine, tables=tables)
    assert "portfolio_reviews" not in inspect(engine).get_table_names()
    database.Base.metadata.create_all(engine)
    assert "portfolio_reviews" in inspect(engine).get_table_names()


def test_the_holdings_overview_prices_the_saved_book(client, monkeypatch):
    assert client.get("/api/portfolio/overview").status_code == 404
    client.put("/api/portfolio", json=BOOK)
    asked = []

    def overview(book, currency=None, fresh=False):
        asked.append((len(book["positions"]), currency, fresh))
        return {"currency": currency or "AUD", "consolidated": {"value": 1.0}, "accounts": [], "positions": []}

    monkeypatch.setattr("backend.app.api.portfolio.holdings_overview", overview)
    assert client.get("/api/portfolio/overview").json()["currency"] == "AUD"
    assert client.get("/api/portfolio/overview?currency=USD").json()["currency"] == "USD"
    assert client.get("/api/portfolio/overview?currency=usd").status_code == 422
    assert client.get("/api/portfolio/overview?fresh=true").status_code == 200
    assert asked == [(2, None, False), (2, "USD", False), (2, None, True)]
