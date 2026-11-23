"""What a crypto asset is worth, how it is supplied and how the market is positioned (fork-owned).

A coin has no statements, so the fundamentals analyst's company tools returned
a name and a market cap for BTC-USD and nothing else. What stands in for
fundamentals is public and keyless:

- CoinGecko: market cap and rank, supply issued against the maximum, the
  distance from the all-time high, volume against market cap, and the whole
  market's size and Bitcoin's share of it.
- alternative.me's Fear & Greed index, with its full daily history, so a run
  dated in the past reads the index as it stood then.
- A derivatives exchange's perpetual swap (Bybit, then OKX, then Binance): the
  funding rate longs pay shorts and the open interest, which say how crowded
  the trade is.

CoinGecko's and the exchanges' figures are today's, so a past run gets only the
dated index.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from tradingagents.dataflows.date_window import get_current_date, is_historical
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.fetch import cached, get_json
from tradingagents.dataflows.symbols import crypto_base, normalize_symbol

logger = logging.getLogger(__name__)

COINGECKO = "https://api.coingecko.com/api/v3"
FEAR_GREED = "https://api.alternative.me/fng/"
SNAPSHOT_SECONDS = 10 * 60
DAY_SECONDS = 24 * 3600


def base_symbol(ticker: str) -> str | None:
    """``BTC`` for ``BTC-USD``/``BTCUSDT``; any ``<BASE>-USD`` pair counts, known or not."""
    known = crypto_base(ticker)
    if known:
        return known
    canonical = normalize_symbol(ticker)
    for quote in ("-USDT", "-USDC", "-USD"):
        if canonical.endswith(quote) and canonical[: -len(quote)].isalnum():
            return canonical[: -len(quote)]
    return None


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(value) >= size:
            return f"${value / size:,.2f}{unit}"
    return f"${value:,.2f}" if abs(value) < 1000 else f"${value:,.0f}"


def _units(value: float | None) -> str:
    if value is None:
        return "n/a"
    for size, unit in ((1e9, "B"), (1e6, "M")):
        if abs(value) >= size:
            return f"{value / size:,.2f}{unit}"
    return f"{value:,.0f}"


def _signed(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.1f}%"


def coin_market(base: str) -> dict | None:
    """CoinGecko's market row for the largest coin trading under ``base``, or None."""
    rows = cached("coingecko", f"markets:{base.lower()}", SNAPSHOT_SECONDS, lambda: get_json(
        f"{COINGECKO}/coins/markets", source="CoinGecko",
        params={"vs_currency": "usd", "symbols": base.lower(), "price_change_percentage": "7d,30d,200d,1y"}))
    rows = [row for row in rows or [] if isinstance(row, dict)]
    # Several coins can share a symbol; the one the market means is the largest.
    rows.sort(key=lambda row: _num(row.get("market_cap")) or 0, reverse=True)
    return rows[0] if rows else None


def top_coins(count: int = 100) -> list[dict]:
    """The largest coins by market cap, for the screener's crypto universe."""
    return cached("coingecko", f"top:{count}", 30 * 60, lambda: get_json(
        f"{COINGECKO}/coins/markets", source="CoinGecko",
        params={"vs_currency": "usd", "order": "market_cap_desc", "per_page": min(count, 250), "page": 1,
                "price_change_percentage": "7d,30d,200d,1y"})) or []


def _coin_lines(row: dict) -> list[str]:
    cap, volume = _num(row.get("market_cap")), _num(row.get("total_volume"))
    supply, maximum, total = (_num(row.get(key)) for key in ("circulating_supply", "max_supply", "total_supply"))
    lines = [f"- {row.get('name')} ({str(row.get('symbol') or '').upper()}): price {_usd(_num(row.get('current_price')))}; "
             f"market cap {_usd(cap)}, rank {row.get('market_cap_rank') or 'n/a'}"]
    fdv = _num(row.get("fully_diluted_valuation"))
    if fdv and cap and fdv > cap * 1.02:
        lines.append(f"- Fully diluted value {_usd(fdv)}: {fdv / cap:.2f}x the market cap, so "
                     f"{(1 - cap / fdv) * 100:.0f}% of the eventual supply is still to be issued or unlocked")
    if supply:
        issued = f"; {supply / maximum * 100:.1f}% of the {_units(maximum)} maximum" if maximum else (
            f"; no maximum supply (total {_units(total)})" if total else "")
        lines.append(f"- Circulating supply {_units(supply)}{issued}")
    if volume and cap:
        lines.append(f"- 24-hour volume {_usd(volume)}: {volume / cap * 100:.1f}% of market cap")
    changes = [("24 hours", "price_change_percentage_24h"), ("7 days", "price_change_percentage_7d_in_currency"),
               ("30 days", "price_change_percentage_30d_in_currency"),
               ("200 days", "price_change_percentage_200d_in_currency"),
               ("1 year", "price_change_percentage_1y_in_currency")]
    lines.append("- Price change: " + ", ".join(f"{label} {_signed(_num(row.get(key)))}" for label, key in changes))
    high = _num(row.get("ath"))
    if high:
        lines.append(f"- All-time high {_usd(high)} on {str(row.get('ath_date') or '')[:10]}: "
                     f"now {_signed(_num(row.get('ath_change_percentage')))} from it")
    return lines


def _market_lines() -> list[str]:
    data = (cached("coingecko", "global", SNAPSHOT_SECONDS,
                   lambda: get_json(f"{COINGECKO}/global", source="CoinGecko")) or {}).get("data") or {}
    cap = _num((data.get("total_market_cap") or {}).get("usd"))
    share = data.get("market_cap_percentage") or {}
    if not cap:
        return []
    line = (f"- All crypto: market cap {_usd(cap)} ({_signed(_num(data.get('market_cap_change_percentage_24h_usd')))} "
            f"in 24 hours); Bitcoin {_num(share.get('btc')) or 0:.1f}% of it, Ether {_num(share.get('eth')) or 0:.1f}%")
    return [line, "- A rising Bitcoin share means money is leaving smaller coins for Bitcoin; a falling one, the reverse."]


def fear_greed_history() -> list[tuple[str, int, str]]:
    """Every day of the index, oldest first: (date, value 0-100, label)."""
    data = cached("fear_greed", "all", 6 * 3600, lambda: get_json(
        FEAR_GREED, source="alternative.me Fear & Greed", params={"limit": 0}))
    rows = []
    for row in (data or {}).get("data") or []:
        try:
            day = datetime.fromtimestamp(int(row["timestamp"]), tz=UTC).strftime("%Y-%m-%d")
            rows.append((day, int(row["value"]), str(row.get("value_classification") or "")))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(rows)


def _fear_greed_lines(day: str) -> list[str]:
    rows = [row for row in fear_greed_history() if row[0] <= day]
    if not rows:
        return []
    when, value, label = rows[-1]
    week = [v for _, v, _ in rows[-7:]]
    month = [v for _, v, _ in rows[-30:]]
    return [f"- Fear & Greed index on {when}: {value} of 100 ({label}); 7-day average {sum(week) / len(week):.0f}, "
            f"30-day range {min(month)}–{max(month)}",
            "- Below 25 is extreme fear, which has marked washed-out lows more often than tops; above 75 is "
            "extreme greed, a crowded market. It describes the whole crypto market, not this coin."]


def _bybit(base: str) -> dict | None:
    data = get_json("https://api.bybit.com/v5/market/tickers", source="Bybit",
                    params={"category": "linear", "symbol": f"{base}USDT"})
    rows = ((data or {}).get("result") or {}).get("list") or []
    if not rows:
        return None
    row = rows[0]
    return {"venue": "Bybit", "funding": _num(row.get("fundingRate")),
            "hours": _num(row.get("fundingIntervalHour")) or 8.0,
            "open_interest_usd": _num(row.get("openInterestValue"))}


def _okx(base: str) -> dict | None:
    data = get_json("https://www.okx.com/api/v5/public/funding-rate", source="OKX",
                    params={"instId": f"{base}-USDT-SWAP"})
    rows = (data or {}).get("data") or []
    return {"venue": "OKX", "funding": _num(rows[0].get("fundingRate")), "hours": 8.0,
            "open_interest_usd": None} if rows else None


def _binance(base: str) -> dict | None:
    data = get_json("https://fapi.binance.com/fapi/v1/premiumIndex", source="Binance",
                    params={"symbol": f"{base}USDT"})
    return {"venue": "Binance", "funding": _num(data.get("lastFundingRate")), "hours": 8.0,
            "open_interest_usd": None} if isinstance(data, dict) and data.get("symbol") else None


def perpetual_swap(base: str) -> dict | None:
    """The coin's perpetual swap on the first exchange that answers, or None."""
    for read in (_bybit, _okx, _binance):
        try:
            swap = read(base.upper())
        except VendorUnavailableError as exc:
            logger.debug("Perpetual swap for %s: %s", base, exc)
            continue
        if swap and swap.get("funding") is not None:
            return swap
    return None


def _swap_lines(base: str) -> list[str]:
    swap = perpetual_swap(base)
    if not swap:
        return []
    rate, hours = swap["funding"], swap["hours"]
    yearly = rate * (24 / hours) * 365 * 100
    side = "longs pay shorts" if rate > 0 else "shorts pay longs" if rate < 0 else "neither side pays"
    line = (f"- {base.upper()}USDT perpetual on {swap['venue']}: funding {rate * 100:+.4f}% every {hours:.0f} hours "
            f"({yearly:+.1f}% a year; {side})")
    if swap.get("open_interest_usd"):
        line += f"; open interest {_usd(swap['open_interest_usd'])}"
    return [line, "- Strongly positive funding is leveraged longs crowding in, which leaves the price exposed to a "
                  "flush; negative funding is the market leaning short, which can fuel a squeeze."]


def get_crypto_profile(ticker: str, as_of_date: str | None = None) -> str:
    """A crypto asset's valuation, supply, market backdrop and positioning, as markdown."""
    base = base_symbol(ticker)
    if not base:
        return (f"NOT_CRYPTO: {ticker.upper()} is not a crypto pair. Use get_fundamentals for a company, "
                f"or get_fund_profile for an ETF.")
    day = as_of_date or get_current_date()
    past = is_historical(day)
    header = [f"# Crypto profile for {base}", f"# As of: {day}", ""]
    sections: list[tuple[str, list[str]]] = []
    failures: list[str] = []

    def section(title: str, read) -> None:
        try:
            lines = read()
        except VendorUnavailableError as exc:
            failures.append(str(exc))
            return
        if lines:
            sections.append((title, lines))

    if past:
        header += [f"Withheld for {day}: market cap, supply, the market's size and derivatives positioning "
                   f"are today's snapshot, so serving them would leak post-decision information. The "
                   f"sentiment index is served as it stood on {day}.", ""]
    else:
        row_box: dict = {}

        def coin() -> list[str]:
            row_box["row"] = coin_market(base)
            return _coin_lines(row_box["row"]) if row_box["row"] else []

        section("Valuation and supply (CoinGecko)", coin)
        section("The crypto market (CoinGecko)", _market_lines)
        section("Derivatives positioning", lambda: _swap_lines(base))
    section("Market sentiment (alternative.me)", lambda: _fear_greed_lines(day))
    if not sections:
        if failures:
            raise VendorUnavailableError("; ".join(dict.fromkeys(failures)))
        return f"NO_DATA_AVAILABLE: no crypto market data was found for {base}."
    body = [line for title, lines in sections for line in (f"### {title}", "", *lines, "")]
    if failures:
        header += [f"Note: {len(failures)} source(s) did not answer and are missing "
                   f"({'; '.join(dict.fromkeys(failures))}).", ""]
    return "\n".join(header + body).rstrip() + "\n"
