from __future__ import annotations

from fastapi import APIRouter, Query

from ..services.track_record import track_record

router = APIRouter(prefix="/api/track-record", tags=["track-record"])


@router.get("")
def get_track_record(include_backtests: bool = Query(default=False)) -> dict:
    """Every completed run against what its price did next, with hit rates per horizon."""
    return track_record(include_backtests)
