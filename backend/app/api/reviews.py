from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from ...adapters.tradingagents_adapter import review_catalog, review_markdown
from ..database import SessionLocal
from ..models import PortfolioReview
from ..schemas import ReviewCreate, ReviewDetail, ReviewModel, ReviewSummary
from ..services.portfolio import load_book
from ..services.providers import get_provider_configuration
from ..services.reviews import desk_analyses, reviews
from .runs import _launch_allowed

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


def _summary(review: PortfolioReview) -> dict[str, Any]:
    analytics = review.analytics or {}
    health = analytics.get("health") or {}
    risk = analytics.get("risk") or {}
    actions: dict[str, int] = {}
    for order in ((review.advice or {}).get("sizing") or {}).get("orders") or []:
        actions[order["action"]] = actions.get(order["action"], 0) + 1
    return {
        "id": review.id, "params": review.params or {}, "status": review.status, "progress": review.progress,
        "advice_status": review.advice_status, "error_message": review.error_message,
        "advice_error": review.advice_error, "created_at": review.created_at, "completed_at": review.completed_at,
        "as_of": analytics.get("as_of"), "currency": analytics.get("currency"),
        "value": (analytics.get("totals") or {}).get("value"), "score": health.get("score"), "grade": health.get("grade"),
        "return_1y": risk.get("return_1y"), "benchmark_1y": risk.get("benchmark_return_1y"),
        "positions": (analytics.get("totals") or {}).get("priced"), "actions": actions,
    }


def _require_model(model: ReviewModel) -> None:
    configured = {item["id"] for item in get_provider_configuration()["providers"] if item["configured"]}
    if model.llm_provider not in configured:
        raise HTTPException(status_code=400, detail="The selected provider is not configured on the server.")
    if "custom" in (model.deep_think_llm, model.quick_think_llm):
        raise HTTPException(status_code=400, detail="Enter the exact custom model ID before launch.")


def _get(review_id: str) -> PortfolioReview:
    with SessionLocal() as session:
        review = session.get(PortfolioReview, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    return review


@router.get("/catalog")
def catalog() -> dict:
    book, _saved = load_book()
    return {**review_catalog(), "book_currency": (book or {}).get("currency"),
            "positions": len((book or {}).get("positions") or [])}


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def create_review(payload: ReviewCreate, request: Request) -> dict:
    client = request.client.host if request.client else "local"
    if not _launch_allowed(client):
        raise HTTPException(status_code=429, detail="Launch limit reached; try again in a minute.")
    if payload.advice:
        _require_model(payload.advice)
    try:
        review_id = reviews.create(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"review_id": review_id, "status": "queued"}


@router.get("", response_model=list[ReviewSummary])
def list_reviews() -> list[dict]:
    with SessionLocal() as session:
        rows = session.scalars(select(PortfolioReview).order_by(PortfolioReview.created_at.desc()).limit(60)).all()
    return [_summary(review) for review in rows]


@router.get("/{review_id}", response_model=ReviewDetail)
def get_review(review_id: str) -> dict:
    review = _get(review_id)
    tickers = [h["ticker"] for h in (review.analytics or {}).get("holdings") or []]
    return {**_summary(review), "book_snapshot": review.book_snapshot, "analytics": review.analytics,
            "advice": review.advice, "analyses": desk_analyses(tickers, days=3650)}


@router.get("/{review_id}/report.md")
def review_report(review_id: str) -> Response:
    review = _get(review_id)
    if not review.analytics:
        raise HTTPException(status_code=409, detail="The book has not been measured yet.")
    body = review_markdown(review.analytics, review.advice)
    name = f"portfolio-review-{review.analytics.get('as_of') or review.id[:8]}.md"
    return Response(content=body, media_type="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/{review_id}/advice", status_code=status.HTTP_202_ACCEPTED)
def advise_review(review_id: str, payload: ReviewModel) -> dict:
    _require_model(payload)
    try:
        reviews.request_advice(review_id, payload)
    except KeyError:
        raise HTTPException(status_code=404, detail="Review not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"review_id": review_id, "advice_status": "queued"}


@router.delete("/{review_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_review(review_id: str) -> Response:
    try:
        found = reviews.delete(review_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not found:
        raise HTTPException(status_code=404, detail="Review not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
