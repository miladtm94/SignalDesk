"""Find an instrument by symbol or name, and check that it has prices (fork-owned).

A ticker typed by hand is often not the symbol Yahoo files the instrument
under, and nothing used to check: "BTC" is Grayscale's Bitcoin Mini Trust ETF
on Yahoo, not Bitcoin (``BTC-USD``), so a crypto holding was priced at $25 and
a whole Bitcoin backtest analysed the fund; a misspelt ticker ran every agent
on empty tools and spent the tokens anyway. Two calls fix both:

- ``search`` asks Yahoo's keyless search for a symbol or a name and returns
  what each match is (stock, ETF, crypto, fund, index...) and where it lists.
- ``resolve`` checks one symbol has recent prices and says what it is. A bare
  symbol that is also a coin's code (BTC, ETH, XRP) carries the coin as an
  ``alternative``, so the caller can tell the two apart before anything runs.

Answers are kept for a few minutes. A lookup that could not reach Yahoo raises
``LookupUnavailable``; "Yahoo has no such instrument" is ``None``, so callers
can block the second and let the first through.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

import yfinance as yf

from tradingagents.dataflows.symbols import _CRYPTO_BASES, crypto_base, normalize_symbol

logger = logging.getLogger(__name__)

KINDS = {"EQUITY": "stock", "ETF": "etf", "CRYPTOCURRENCY": "crypto", "MUTUALFUND": "fund",
         "INDEX": "index", "FUTURE": "future", "CURRENCY": "currency"}
KIND_LABELS = {"stock": "Stock", "etf": "ETF", "crypto": "Crypto", "fund": "Fund", "index": "Index",
               "future": "Future", "currency": "Currency"}
TTL_SECONDS = 15 * 60
# yfinance's errors for "no such instrument", told apart from a failed request.
_NOT_FOUND = frozenset({"YFPricesMissingError", "YFTzMissingError", "YFTickerMissingError", "YFChartError"})
_SYMBOLISH = re.compile(r"^[A-Za-z0-9^=.\-]{1,20}$")
# Coin codes that are also, or could be taken for, a listed symbol: BTC and ETH
# are Grayscale funds on Yahoo, LINK a stock. Only these are checked for a coin
# alternative, so typing NVDA does not ask Yahoo about NVDA-USD.
COIN_CODES = frozenset(_CRYPTO_BASES | {
    "BNB", "TRX", "TON", "SHIB", "XLM", "HBAR", "SUI", "NEAR", "APT", "UNI", "ATOM", "ICP", "ETC", "FIL",
    "ARB", "OP", "INJ", "AAVE", "MKR", "ALGO", "VET", "XMR", "PEPE", "RNDR", "TAO", "SEI", "TIA", "KAS",
    "POL", "MATIC", "USDT", "USDC",
})
_cache: dict[tuple, tuple[float, Any]] = {}
_lock = threading.Lock()


class LookupUnavailable(RuntimeError):
    """Yahoo could not be asked; says nothing about whether the instrument exists."""


def _not_found(exc: Exception) -> bool:
    """Whether a yfinance error says the instrument does not exist (a 404), rather than a failed request.

    How it says so varies: its own exception types with ``raise_errors`` on, or
    the HTTP error of the session the data layer gives it (which raises on 404).
    """
    if type(exc).__name__ in _NOT_FOUND:
        return True
    status = getattr(getattr(exc, "response", None), "status_code", None)
    text = str(exc).lower()
    return status == 404 or "404" in text or "not found" in text or "delisted" in text


def _cached(key: tuple, compute):
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_SECONDS:
            return hit[1]
    value = compute()
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value


def asset_type_for(kind: str | None) -> str:
    """The analysis pipeline's two asset types: a coin, or anything else."""
    return "crypto" if kind == "crypto" else "stock"


def _match(quote: dict) -> dict | None:
    kind = KINDS.get(str(quote.get("quoteType") or "").upper())
    symbol = str(quote.get("symbol") or "").upper()
    if not kind or not symbol:
        return None
    return {"symbol": symbol, "name": quote.get("longname") or quote.get("shortname") or symbol,
            "kind": kind, "kind_label": KIND_LABELS[kind], "asset_type": asset_type_for(kind),
            "exchange": quote.get("exchDisp") or quote.get("exchange")}


def search(query: str, limit: int = 8) -> list[dict]:
    """Instruments matching a symbol or a name, best first; [] when nothing matches."""
    text = " ".join((query or "").split())
    if not text:
        return []
    key = ("search", text.upper(), limit)

    def ask() -> list[dict]:
        try:
            quotes = yf.Search(text, max_results=limit, news_count=0).quotes or []
        except Exception as exc:  # noqa: BLE001 - yfinance raises many kinds for a network failure
            raise LookupUnavailable(f"Yahoo Finance search could not be reached ({type(exc).__name__})") from None
        matches = [m for m in (_match(q) for q in quotes) if m]
        # Yahoo's search ranks by popularity and can leave out the exact
        # symbol typed (BTC, the fund) when a better-known match exists.
        # A word longer than a ticker ("bitcoin") is a name, not a symbol to try.
        if _SYMBOLISH.match(text) and (len(text) <= 6 or re.search(r"[0-9.^=\-]", text)):
            symbols = {m["symbol"] for m in matches}
            extra = [normalize_symbol(text)]
            if text.upper() in COIN_CODES:
                extra.append(f"{text.upper()}-USD")
            for symbol in extra:
                if symbol not in symbols:
                    found = _resolve_quietly(symbol)
                    if found:
                        matches.append({k: found[k] for k in ("symbol", "name", "kind", "kind_label",
                                                              "asset_type", "exchange")})
                        symbols.add(symbol)
        typed = text.upper()
        # The symbol exactly as typed, then its coin, then Yahoo's order.
        matches.sort(key=lambda m: (m["symbol"] != normalize_symbol(typed), m["symbol"] != f"{typed}-USD"))
        return matches[:limit]

    return _cached(key, ask)


def _resolve_quietly(symbol: str) -> dict | None:
    try:
        return _lookup(symbol)
    except LookupUnavailable:
        return None


def _lookup(symbol: str) -> dict | None:
    """One symbol exactly as given: what it is and its last close, or None when Yahoo has no prices."""
    def ask() -> dict | None:
        ticker = yf.Ticker(symbol)
        try:
            history = ticker.history(period="1mo", auto_adjust=False)
        except Exception as exc:  # noqa: BLE001
            # yfinance raises (with raise_errors on) for a symbol Yahoo does not
            # know: that is an answer, not an outage.
            if _not_found(exc):
                return None
            raise LookupUnavailable(f"Yahoo Finance could not be reached for {symbol} ({type(exc).__name__})") from None
        closes = history["Close"].dropna() if history is not None and "Close" in history else []
        if len(closes) == 0:
            return None
        try:
            info = ticker.get_info() or {}
        except Exception as exc:  # noqa: BLE001 - the name is a nicety; the prices decide
            logger.info("No profile for %s: %s", symbol, exc)
            info = {}
        kind = KINDS.get(str(info.get("quoteType") or "").upper())
        if kind is None:
            try:
                kind = KINDS.get(str(ticker.fast_info.get("quoteType") or "").upper())
            except Exception:  # noqa: BLE001
                kind = None
        kind = kind or ("crypto" if crypto_base(symbol) else "stock")
        return {
            "symbol": symbol, "name": info.get("longName") or info.get("shortName") or symbol,
            "kind": kind, "kind_label": KIND_LABELS[kind], "asset_type": asset_type_for(kind),
            "exchange": info.get("fullExchangeName") or info.get("exchange"),
            "currency": info.get("currency") or info.get("financialCurrency"),
            "last_close": float(closes.iloc[-1]), "as_of": closes.index[-1].strftime("%Y-%m-%d"),
        }

    return _cached(("lookup", symbol), ask)


def coin_symbol(symbol: str) -> str | None:
    """``BTC-USD`` for a bare coin code like ``BTC``; None for anything else."""
    plain = symbol.strip().upper()
    return f"{plain}-USD" if plain in COIN_CODES else None


def resolve(symbol: str, asset_type: str | None = None) -> dict | None:
    """The instrument a typed symbol names, checked to have prices; None when Yahoo has none.

    A crypto analysis of a bare code (``BTC``) means the coin, so it resolves to
    ``BTC-USD``. Anything else is taken as written (after the broker-spelling
    clean-up in ``normalize_symbol``), and when that bare symbol is also a
    coin's code the coin comes back as ``alternative``.
    """
    canonical = normalize_symbol(symbol or "")
    if not canonical:
        return None
    coin = coin_symbol(canonical)
    if asset_type == "crypto" and coin:
        canonical = coin
    found = _lookup(canonical)
    if found is None and coin:
        # Nothing listed under the bare code: the coin is the only reading left.
        found = _lookup(coin)
    if found is not None and coin and found["symbol"] != coin and found["kind"] != "crypto":
        alternative = _resolve_quietly(coin)
        if alternative and alternative["kind"] == "crypto":
            found = {**found, "alternative": alternative}
    return found
