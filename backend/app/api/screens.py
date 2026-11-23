from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ...adapters.tradingagents_adapter import screen_catalog
from ..database import SessionLocal
from ..models import Run, Screen
from ..schemas import ResearchModel, ScreenCreate, ScreenDetail, ScreenSummary
from ..services.providers import get_provider_configuration
from ..services.screens import screens
from ..services.signals import with_screen_signals
from .runs import _launch_allowed

router = APIRouter(prefix="/api/screens", tags=["screens"])


def _labels() -> dict[str, str]:
    return {item["id"]: item["label"] for item in screen_catalog()["universes"]}


def _summary(screen: Screen, labels: dict[str, str]) -> dict[str, Any]:
    result = screen.result or {}
    return {
        "id": screen.id, "universe": screen.universe, "universe_label": labels.get(screen.universe, screen.universe),
        "horizon": screen.horizon, "params": screen.params or {}, "status": screen.status,
        "progress": screen.progress, "research_status": screen.research_status,
        "error_message": screen.error_message, "research_error": screen.research_error,
        "created_at": screen.created_at, "completed_at": screen.completed_at,
        "as_of": result.get("as_of"), "screened": result.get("screened"),
        "regime": (result.get("regime") or {}).get("state"),
        "leaders": [candidate["symbol"] for candidate in (result.get("candidates") or [])[:5]],
    }


def _analyses(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """The latest full analysis of each candidate, so the shortlist shows what was already researched."""
    if not symbols:
        return {}
    with SessionLocal() as session:
        runs = session.scalars(
            select(Run).options(selectinload(Run.decision))
            .where(Run.ticker.in_(symbols), Run.backtest_id.is_(None)).order_by(Run.created_at.desc())
        ).all()
        latest: dict[str, dict[str, Any]] = {}
        for run in runs:
            if run.ticker not in latest:
                latest[run.ticker] = {"run_id": run.id, "trade_date": run.trade_date.isoformat(),
                                      "status": run.status, "rating": run.decision.rating if run.decision else None}
    return latest


def _require_model(model: ResearchModel) -> None:
    configured = {item["id"] for item in get_provider_configuration()["providers"] if item["configured"]}
    if model.llm_provider not in configured:
        raise HTTPException(status_code=400, detail="The selected provider is not configured on the server.")
    if model.deep_think_llm == "custom":
        raise HTTPException(status_code=400, detail="Enter the exact custom model ID before launch.")


@router.get("/catalog")
def catalog() -> dict:
    return screen_catalog()


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_screen(payload: ScreenCreate, request: Request) -> dict:
    client = request.client.host if request.client else "local"
    if not _launch_allowed(client):
        raise HTTPException(status_code=429, detail="Launch limit reached; try again in a minute.")
    if payload.universe not in _labels():
        raise HTTPException(status_code=400, detail="Unknown universe.")
    if payload.universe == "custom" and not payload.tickers:
        raise HTTPException(status_code=400, detail="Name at least one ticker for your own list.")
    if payload.research:
        _require_model(payload.research)
    return {"screen_id": screens.create(payload), "status": "queued"}


@router.get("", response_model=list[ScreenSummary])
def list_screens() -> list[dict]:
    labels = _labels()
    with SessionLocal() as session:
        rows = session.scalars(select(Screen).order_by(Screen.created_at.desc()).limit(60)).all()
    return [_summary(screen, labels) for screen in rows]


@router.get("/{screen_id}", response_model=ScreenDetail)
def get_screen(screen_id: str) -> dict:
    with SessionLocal() as session:
        screen = session.get(Screen, screen_id)
    if screen is None:
        raise HTTPException(status_code=404, detail="Screen not found")
    symbols = [candidate["symbol"] for candidate in (screen.result or {}).get("candidates") or []]
    return {**_summary(screen, _labels()), "result": with_screen_signals(screen.result, screen.research),
            "research": screen.research,
            "analyses": _analyses(symbols)}


@router.post("/{screen_id}/research", status_code=status.HTTP_202_ACCEPTED)
def research_screen_shortlist(screen_id: str, payload: ResearchModel) -> dict:
    _require_model(payload)
    try:
        screens.request_research(screen_id, payload)
    except KeyError:
        raise HTTPException(status_code=404, detail="Screen not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"screen_id": screen_id, "research_status": "queued"}


@router.delete("/{screen_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_screen(screen_id: str) -> Response:
    try:
        found = screens.delete(screen_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not found:
        raise HTTPException(status_code=404, detail="Screen not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
