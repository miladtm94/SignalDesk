from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from ...adapters.tradingagents_adapter import (
    SymbolLookupUnavailable,
    resolve_symbol,
    search_symbols,
)

router = APIRouter(prefix="/api/symbols", tags=["symbols"])


@router.get("/search")
def search(q: str = Query(min_length=1, max_length=60), limit: int = Query(default=8, ge=1, le=15)) -> list[dict]:
    """Instruments matching a symbol or a name, with what each is and where it lists."""
    try:
        return search_symbols(q, limit)
    except SymbolLookupUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


@router.get("/resolve")
def resolve(symbol: str = Query(min_length=1, max_length=32),
            asset_type: Literal["stock", "crypto"] | None = None) -> dict:
    """The instrument a symbol names and its last close; found is false when Yahoo has no prices for it."""
    try:
        found = resolve_symbol(symbol, asset_type)
    except SymbolLookupUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    if found is None:
        return {"found": False, "symbol": symbol.strip().upper()}
    return {"found": True, **found}
