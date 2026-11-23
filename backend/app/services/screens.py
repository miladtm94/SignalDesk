"""Screens: rank a universe for a horizon, then triage the shortlist with a model.

A screen calls no model, so it runs in seconds on a worker thread and is polled
for progress. The triage is one model call over evidence gathered for the top
candidates; it can be asked for with the screen or afterwards.
"""

from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from backend.adapters.tradingagents_adapter import research_screen, run_market_screen

from ..database import SessionLocal
from ..models import Screen
from ..schemas import ResearchModel, ScreenCreate
from .portfolio import load_book

logger = logging.getLogger(__name__)

ACTIVE = {"queued", "running"}
_RESEARCH_KEYS = ("llm_provider", "deep_think_llm", "quick_think_llm", "temperature", "output_language",
                  "google_thinking_level", "openai_reasoning_effort", "anthropic_effort")


class ScreenService:
    def __init__(self) -> None:
        # Two at a time: a screen is a burst of downloads from one vendor.
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="screen")
        self._lock = threading.Lock()

    # --- lifecycle ---------------------------------------------------------------------

    def create(self, payload: ScreenCreate) -> str:
        screen_id = str(uuid.uuid4())
        params: dict[str, Any] = {"tickers": payload.tickers, "top": payload.top,
                                  "as_of": payload.as_of.isoformat() if payload.as_of else None}
        if payload.research:
            params["research"] = payload.research.model_dump(mode="json")
        with SessionLocal.begin() as session:
            session.add(Screen(id=screen_id, universe=payload.universe, horizon=payload.horizon, params=params,
                               status="queued", research_status="queued" if payload.research else None,
                               progress={"stage": "Queued", "done": 0, "total": 0}))
        self._pool.submit(self._run, screen_id)
        return screen_id

    def request_research(self, screen_id: str, model: ResearchModel) -> None:
        """Triage a finished screen's shortlist, replacing any earlier triage."""
        with SessionLocal.begin() as session:
            screen = session.get(Screen, screen_id)
            if screen is None:
                raise KeyError(screen_id)
            if screen.status != "completed" or not screen.result:
                raise ValueError("The screen has not finished ranking yet.")
            if screen.research_status in ACTIVE:
                raise ValueError("This shortlist is already being researched.")
            screen.params = {**(screen.params or {}), "research": model.model_dump(mode="json")}
            screen.research_status, screen.research_error = "queued", None
        self._pool.submit(self._research, screen_id)

    def recover_interrupted(self) -> None:
        """A backend restart ends its worker threads; say so instead of spinning forever."""
        with SessionLocal.begin() as session:
            for screen in session.scalars(select(Screen)).all():
                if screen.status in ACTIVE:
                    screen.status, screen.error_message = "failed", "The backend restarted while this screen was running."
                if screen.research_status in ACTIVE:
                    screen.research_status = "failed"
                    screen.research_error = "The backend restarted while the shortlist was being researched."

    def delete(self, screen_id: str) -> bool:
        with SessionLocal.begin() as session:
            screen = session.get(Screen, screen_id)
            if screen is None:
                return False
            if screen.status in ACTIVE or screen.research_status in ACTIVE:
                raise ValueError("Wait for the screen to finish before removing it.")
            session.delete(screen)
        return True

    # --- work --------------------------------------------------------------------------

    def _update(self, screen_id: str, **fields: Any) -> None:
        with self._lock, SessionLocal.begin() as session:
            screen = session.get(Screen, screen_id)
            if screen is not None:
                for key, value in fields.items():
                    setattr(screen, key, value)

    def _progress(self, screen_id: str):
        def report(stage: str, done: int = 0, total: int = 0) -> None:
            self._update(screen_id, progress={"stage": stage, "done": done, "total": total})

        return report

    def _run(self, screen_id: str) -> None:
        with SessionLocal() as session:
            screen = session.get(Screen, screen_id)
        if screen is None:
            return
        params = screen.params or {}
        self._update(screen_id, status="running")
        try:
            result = run_market_screen(
                universe=screen.universe, horizon=screen.horizon, tickers=params.get("tickers") or None,
                top=int(params.get("top") or 25), as_of=params.get("as_of"), progress=self._progress(screen_id))
        except Exception as exc:  # noqa: BLE001 - a vendor outage or a bad list is reported, not raised
            logger.warning("Screen %s failed: %s", screen_id, exc)
            self._update(screen_id, status="failed", error_message=str(exc)[:600], progress=None,
                         research_status=None, completed_at=datetime.now(UTC))
            return
        self._update(screen_id, status="completed", result=result, progress=None, completed_at=datetime.now(UTC))
        if params.get("research"):
            self._research(screen_id)

    def _research(self, screen_id: str) -> None:
        with SessionLocal() as session:
            screen = session.get(Screen, screen_id)
        if screen is None or not screen.result:
            return
        request = (screen.params or {}).get("research") or {}
        overrides = {key: request.get(key) for key in _RESEARCH_KEYS}
        overrides["quick_think_llm"] = overrides.get("quick_think_llm") or overrides.get("deep_think_llm")
        self._update(screen_id, research_status="running", research_error=None)
        try:
            book, _saved = load_book()
            # A past-dated screen is judged without today's book, which it could not have known.
            holdings = None if book is None or screen.result.get("past") else book.get("positions") or []
            answer = research_screen(result=screen.result, config_overrides=overrides,
                                     count=int(request.get("count") or 10), progress=self._progress(screen_id),
                                     holdings=holdings)
        except Exception as exc:  # noqa: BLE001 - a provider error leaves the ranking usable
            logger.warning("Research for screen %s failed: %s", screen_id, exc)
            self._update(screen_id, research_status="failed", research_error=str(exc)[:600], progress=None)
            return
        self._update(screen_id, research={**answer, "completed_at": datetime.now(UTC).isoformat()},
                     research_status="completed", progress=None)


screens = ScreenService()
