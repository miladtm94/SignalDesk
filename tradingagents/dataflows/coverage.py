"""A record of what each data source answered during a run (fork-owned).

The analysts' tool calls are tallied by the caller's LangChain callbacks, but
the sentiment analyst fetches its sources itself, before the model is called,
so those never reach a callback. A source reports its outcome here instead; a
caller that wants the tally binds a recorder for the length of the run.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar

OUTCOMES = ("ok", "empty", "withheld", "unavailable", "error")

_recorder: ContextVar[Callable[[str, str], None] | None] = ContextVar(
    "signaldesk_data_recorder", default=None
)


def record(source: str, outcome: str) -> None:
    """Report that ``source`` answered with ``outcome`` (one of ``OUTCOMES``)."""
    recorder = _recorder.get()
    if recorder is not None and outcome in OUTCOMES:
        with suppress(Exception):   # a tally must never cost the data
            recorder(source, outcome)


@contextmanager
def recording(recorder: Callable[[str, str], None]) -> Iterator[None]:
    """Send every outcome reported inside the block to ``recorder``.

    LangGraph copies the caller's context into each step, so a graph started
    inside the block reports here too.
    """
    token = _recorder.set(recorder)
    try:
        yield
    finally:
        _recorder.reset(token)
