"""Check an instrument exists before a run spends a token on it."""

from __future__ import annotations

import logging

from backend.adapters.tradingagents_adapter import SymbolLookupUnavailable, resolve_symbol

logger = logging.getLogger(__name__)


class UnknownInstrument(ValueError):
    def __init__(self, ticker: str) -> None:
        super().__init__(
            f"Yahoo Finance has no prices for {ticker}, so the analysts would have no data. Pick the "
            "instrument from the suggestions under the Ticker field (a coin is written like BTC-USD, an "
            "ASX listing like NXT.AX)."
        )


def checked_instrument(ticker: str, asset_type: str | None) -> tuple[str, str]:
    """The symbol and asset type a run should use for ``ticker``; raises UnknownInstrument.

    When Yahoo cannot be reached the ticker is let through as typed: the run's
    own data tools will retry, and a lookup outage is not proof it is wrong.
    """
    try:
        found = resolve_symbol(ticker, asset_type)
    except SymbolLookupUnavailable as exc:
        logger.warning("Could not check %s before launch (%s); launching as typed.", ticker, exc)
        return ticker, asset_type or "stock"
    if found is None:
        raise UnknownInstrument(ticker)
    return found["symbol"], found["asset_type"]
