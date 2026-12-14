"""Portfolio reviews: measure the saved book, then advise on every holding and on the whole.

Measuring calls no model: the book is priced, converted into one currency,
checked for concentration, correlation, risk and trend, and set against
benchmarks in seconds. The advice is one model call per holding and one for the
plan; it can be asked for with the review or afterwards. Each review keeps the
book as it was, so a later edit of Holdings leaves old reviews as they were.
"""

from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.adapters.tradingagents_adapter import advise_portfolio, book_position, review_portfolio

from ..database import SessionLocal
from ..models import PortfolioReview, Run, Screen
from ..schemas import ReviewCreate, ReviewModel
from .charts import decision_stance
from .portfolio import load_book
from .signals import run_signal

logger = logging.getLogger(__name__)

ACTIVE = {"queued", "running"}
_MODEL_KEYS = ("llm_provider", "deep_think_llm", "quick_think_llm", "temperature", "output_language",
               "google_thinking_level", "openai_reasoning_effort", "anthropic_effort")
# The desk's analysis of a holding counts as current for this long; a screen's shortlist for less.
ANALYSIS_DAYS = 45
SCREEN_DAYS = 14


def desk_analyses(tickers: list[str], days: int = ANALYSIS_DAYS) -> dict[str, dict[str, Any]]:
    """The latest completed full analysis of each ticker in the last ``days``: rating, timing and signal."""
    if not tickers:
        return {}
    since = date.today() - timedelta(days=days)
    with SessionLocal() as session:
        runs = session.scalars(
            select(Run).options(selectinload(Run.decision), selectinload(Run.sections))
            .where(Run.ticker.in_(tickers), Run.backtest_id.is_(None), Run.status == "completed",
                   Run.trade_date >= since)
            .order_by(Run.trade_date.desc(), Run.created_at.desc())
        ).unique().all()
        latest: dict[str, dict[str, Any]] = {}
        for run in runs:
            if run.ticker in latest:
                continue
            signal = run_signal(run.decision, run.sections, book_position(run.portfolio_snapshot, run.ticker),
                                run.config_snapshot)
            latest[run.ticker] = {
                "run_id": run.id, "trade_date": run.trade_date.isoformat(),
                "rating": run.decision.rating if run.decision else None,
                "action_now": decision_stance(run.sections),
                "signal": signal and signal["score"], "zone": signal and signal["zone"],
                "conviction": signal and signal["conviction"],
                "move": signal and signal["move"] and signal["move"]["headline"],
                "strategy": (run.config_snapshot or {}).get("strategy"),
            }
    return latest


def latest_screen(days: int = SCREEN_DAYS) -> dict[str, Any] | None:
    """The newest finished screen of today's market from the last ``days``, with its triage when there is one."""
    since = datetime.now(UTC) - timedelta(days=days)
    with SessionLocal() as session:
        rows = session.scalars(select(Screen).where(Screen.status == "completed")
                               .order_by(Screen.created_at.desc()).limit(10)).all()
    for screen in rows:
        result = screen.result or {}
        created = screen.created_at if screen.created_at.tzinfo else screen.created_at.replace(tzinfo=UTC)
        if created < since or result.get("past") or not result.get("candidates"):
            continue
        return {"id": screen.id, "universe_label": result.get("universe_label"), "horizon": result.get("horizon"),
                "horizon_label": result.get("horizon_label") or result.get("horizon"), "as_of": result.get("as_of"),
                "candidates": result["candidates"][:15],
                "picks": (screen.research or {}).get("picks") if screen.research_status == "completed" else None}
    return None


class ReviewService:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="review")
        self._lock = threading.Lock()

    # --- lifecycle ---------------------------------------------------------------------

    def create(self, payload: ReviewCreate) -> str:
        """Review the saved book; raises ValueError when there is no book or it holds nothing."""
        book, _saved = load_book()
        if book is None:
            raise ValueError("No holdings are saved yet: add them on the Holdings page first.")
        if not book.get("positions"):
            raise ValueError("The saved book is flat (no positions), so there is nothing to review.")
        review_id = str(uuid.uuid4())
        params = payload.model_dump(mode="json", exclude={"advice"})
        params["currency"] = params.get("currency") or book.get("currency")
        if payload.advice:
            params["advice"] = payload.advice.model_dump(mode="json")
        with SessionLocal.begin() as session:
            session.add(PortfolioReview(id=review_id, params=params, book_snapshot=book, status="queued",
                                        advice_status="queued" if payload.advice else None,
                                        progress={"stage": "Queued", "done": 0, "total": 0}))
        self._pool.submit(self._run, review_id)
        return review_id

    def request_advice(self, review_id: str, model: ReviewModel) -> None:
        """Advise on a measured review, replacing any earlier advice."""
        with SessionLocal.begin() as session:
            review = session.get(PortfolioReview, review_id)
            if review is None:
                raise KeyError(review_id)
            if review.status != "completed" or not review.analytics:
                raise ValueError("The book has not been measured yet.")
            if review.advice_status in ACTIVE:
                raise ValueError("This review is already being advised on.")
            review.params = {**(review.params or {}), "advice": model.model_dump(mode="json")}
            review.advice_status, review.advice_error = "queued", None
        self._pool.submit(self._advise, review_id)

    def recover_interrupted(self) -> None:
        """A backend restart ends its worker threads; say so instead of spinning forever."""
        with SessionLocal.begin() as session:
            for review in session.scalars(select(PortfolioReview)).all():
                if review.status in ACTIVE:
                    review.status, review.error_message = "failed", "The backend restarted while the book was measured."
                if review.advice_status in ACTIVE:
                    review.advice_status = "failed"
                    review.advice_error = "The backend restarted while the advice was written. Ask for it again."

    def delete(self, review_id: str) -> bool:
        with SessionLocal.begin() as session:
            review = session.get(PortfolioReview, review_id)
            if review is None:
                return False
            if review.status in ACTIVE or review.advice_status in ACTIVE:
                raise ValueError("Wait for the review to finish before removing it.")
            session.delete(review)
        return True

    # --- work --------------------------------------------------------------------------

    def _update(self, review_id: str, **fields: Any) -> None:
        with self._lock, SessionLocal.begin() as session:
            review = session.get(PortfolioReview, review_id)
            if review is not None:
                for key, value in fields.items():
                    setattr(review, key, value)

    def _progress(self, review_id: str):
        def report(stage: str, done: int = 0, total: int = 0) -> None:
            self._update(review_id, progress={"stage": stage, "done": done, "total": total})

        return report

    def _run(self, review_id: str) -> None:
        with SessionLocal() as session:
            review = session.get(PortfolioReview, review_id)
        if review is None:
            return
        params = review.params or {}
        self._update(review_id, status="running")
        try:
            analytics = review_portfolio(book=review.book_snapshot, currency=params.get("currency"),
                                         strategy=params.get("strategy"),
                                         risk_profile=params.get("risk_profile") or "balanced",
                                         progress=self._progress(review_id))
        except Exception as exc:  # noqa: BLE001 - a vendor outage or an unpriceable book is reported, not raised
            logger.warning("Review %s failed: %s", review_id, exc)
            self._update(review_id, status="failed", error_message=str(exc)[:600], progress=None,
                         advice_status=None, completed_at=datetime.now(UTC))
            return
        self._update(review_id, status="completed", analytics=analytics, progress=None, completed_at=datetime.now(UTC))
        if params.get("advice"):
            self._advise(review_id)

    def _advise(self, review_id: str) -> None:
        with SessionLocal() as session:
            review = session.get(PortfolioReview, review_id)
        if review is None or not review.analytics:
            return
        params = review.params or {}
        request = params.get("advice") or {}
        overrides = {key: request.get(key) for key in _MODEL_KEYS}
        overrides["quick_think_llm"] = overrides.get("quick_think_llm") or overrides.get("deep_think_llm")
        self._update(review_id, advice_status="running", advice_error=None)
        try:
            tickers = [h["ticker"] for h in review.analytics["holdings"]]
            answer = advise_portfolio(
                analytics=review.analytics, config_overrides=overrides, analyses=desk_analyses(tickers),
                screen=latest_screen(), allow_short=bool(params.get("allow_short")), notes=params.get("notes"),
                position_tier=request.get("position_tier") or "deep", progress=self._progress(review_id))
        except Exception as exc:  # noqa: BLE001 - a provider error leaves the measured book usable
            logger.warning("Advice for review %s failed: %s", review_id, exc)
            self._update(review_id, advice_status="failed", advice_error=str(exc)[:600], progress=None)
            return
        self._update(review_id, advice={**answer, "completed_at": datetime.now(UTC).isoformat()},
                     advice_status="completed", progress=None)


reviews = ReviewService()
