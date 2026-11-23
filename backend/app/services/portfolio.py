"""The saved book: current holdings and cash the decision agents can work against.

Upstream keeps three states apart, and so does the console: a book with
positions, a flat book (saved, with no positions), and no book at all. A run
uses the book only when asked to, and records the exact book it was given.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from backend.adapters.tradingagents_adapter import (
    SymbolLookupUnavailable,
    load_current_market_chart,
    normalize_portfolio,
    resolve_symbol,
)

from ..database import SessionLocal
from ..models import AppPreference
from ..schemas import PortfolioWrite

PREFERENCE_KEY = "portfolio"


def load_book() -> tuple[dict[str, Any] | None, datetime | None]:
    """The saved book and when it was saved, or (None, None) when there is none."""
    with SessionLocal() as session:
        row = session.get(AppPreference, PREFERENCE_KEY)
        if row is None or not isinstance(row.value, dict) or "book" not in row.value:
            return None, None
        return row.value["book"], row.updated_at


def used_by_default() -> bool:
    """Whether new analyses and backtests start on deciding against the saved book."""
    with SessionLocal() as session:
        row = session.get(AppPreference, PREFERENCE_KEY)
        return bool(row is not None and isinstance(row.value, dict) and row.value.get("use_by_default"))


def exchange_rate(source: str, target: str) -> float:
    """Units of ``target`` per unit of ``source`` at the latest daily close; raises ValueError."""
    try:
        chart = load_current_market_chart(f"{source}{target}=X", limit=5)
        rate = float(chart.candles[-1]["close"])
    except Exception as exc:
        raise ValueError(f"{source} cash could not be converted to {target}: no exchange rate "
                         f"({type(exc).__name__}). Try again, or enter that cash in {target}.") from exc
    if not rate > 0:
        raise ValueError(f"{source} cash could not be converted to {target}: no exchange rate.")
    return rate


def _total_cash(data: dict[str, Any]) -> dict[str, Any]:
    """Cash per account totalled in the book's currency, each balance keeping the rate it was taken at."""
    balances = data.get("cash_balances") or []
    if not balances:
        return data
    named = {b["currency"] for b in balances if b.get("currency")}
    currency = data.get("currency") or (next(iter(named)) if len(named) == 1 else None)
    if currency is None:
        raise ValueError(f"Cash is held in {' and '.join(sorted(named))}: name the book's currency to total it in.")
    rates: dict[str, float] = {currency: 1.0}
    total = 0.0
    for balance in balances:
        held = balance.get("currency") or currency
        if held not in rates:
            rates[held] = exchange_rate(held, currency)
        balance["currency"], balance["rate"] = held, None if held == currency else round(rates[held], 6)
        total += balance["amount"] * rates[held]
    return {**data, "currency": currency, "cash": round(total, 2)}


def save_book(payload: PortfolioWrite) -> tuple[dict[str, Any], datetime]:
    """Validate the book as upstream reads it, then keep it; raises ValueError when unusable.

    The launch default is kept beside the book, not in it: a run's snapshot is
    the book alone.
    """
    book = normalize_portfolio(_total_cash(payload.model_dump(mode="json", exclude={"use_by_default"})))
    value = {"book": book, "use_by_default": payload.use_by_default}
    with SessionLocal.begin() as session:
        row = session.get(AppPreference, PREFERENCE_KEY)
        if row is None:
            row = AppPreference(key=PREFERENCE_KEY, value=value)
            session.add(row)
        else:
            row.value = value
        session.flush()
        session.refresh(row)
        return book, row.updated_at


def clear_book() -> bool:
    """Forget the saved book, so runs have no portfolio context; True when there was one."""
    with SessionLocal.begin() as session:
        row = session.get(AppPreference, PREFERENCE_KEY)
        if row is None:
            return False
        session.delete(row)
        return True


# Where a holding is a coin rather than a fund that shares its code.
CRYPTO_VENUES = ("kraken", "coinbase", "binance", "swyftx", "coinspot", "independent reserve", "btc markets",
                 "crypto.com", "bybit", "okx", "gemini", "bitstamp", "kucoin", "digital surge", "coinjar",
                 "ledger", "trezor", "wallet", "metamask")


def _crypto_venue(account: str | None) -> bool:
    name = (account or "").lower()
    return any(venue in name for venue in CRYPTO_VENUES)


def _nearer(price: float | None, a: float | None, b: float | None) -> bool:
    """Whether ``price`` is clearly nearer ``a`` than ``b`` (on a log scale: 100k is far from 25)."""
    if not price or not a or not b or price <= 0 or a <= 0 or b <= 0:
        return False
    return abs(math.log(price / a)) + 0.5 < abs(math.log(price / b))


def _quote(ticker: str, position: dict[str, Any]) -> dict[str, Any]:
    """One holding's last close and what it is, with the coin it more likely means when its code is a fund's."""
    out: dict[str, Any] = {"ticker": ticker, "last_close": None, "as_of": None}
    try:
        found = resolve_symbol(ticker)
    except SymbolLookupUnavailable as exc:
        return {**out, "error": f"Price check unavailable: {exc}"}
    if found is None:
        return {**out, "error": f"Yahoo Finance has no prices for {ticker}: check the symbol."}
    coin = None
    if found["symbol"] != ticker.strip().upper() and found["kind"] == "crypto":
        # The code itself has no prices; only the coin has (SOL, delisted as a stock).
        coin, found = found, None
    elif found.get("alternative"):
        coin = found["alternative"]
    if found is not None:
        out.update(last_close=found["last_close"], as_of=found["as_of"], name=found["name"],
                   kind=found["kind"], kind_label=found["kind_label"], currency=found.get("currency"))
    if coin is not None:
        average = position.get("average_price")
        venue = _crypto_venue(position.get("account"))
        likely = found is None or venue or _nearer(average, coin["last_close"], found["last_close"])
        if found is None:
            reason = f"{ticker} has no prices of its own; the coin is {coin['symbol']}."
        elif venue:
            what = "an ETF" if found["kind"] == "etf" else f"a {found['kind_label'].lower()}"
            reason = (f"{ticker} on Yahoo is {found['name']}, {what}; held at "
                      f"{position.get('account')}, it is more likely {coin['name']} ({coin['symbol']}).")
        elif likely:
            reason = (f"{ticker} on Yahoo is {found['name']} at {found['last_close']:,.2f}; your average price "
                      f"of {average:,.2f} fits {coin['name']} ({coin['symbol']}) instead.")
        else:
            reason = f"{ticker} is {found['name']}. If you hold the coin, it is {coin['symbol']}."
        out["suggestion"] = {"symbol": coin["symbol"], "name": coin["name"], "last_close": coin["last_close"],
                             "currency": coin.get("currency"), "likely": bool(likely), "reason": reason}
    return out


def quotes(book: dict[str, Any]) -> list[dict[str, Any]]:
    """The latest daily close of every held instrument and what it is, each in its own quote currency."""
    first: dict[str, dict[str, Any]] = {}
    # A ticker held in two accounts is priced once.
    for position in book.get("positions", []):
        first.setdefault(position["ticker"], position)
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(lambda item: _quote(*item), first.items()))
