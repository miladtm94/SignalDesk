"""The universes a screen can run over (fork-owned).

A stock universe is asked of Yahoo's screener as it stands today, so there is
no index constituent list to go stale. That makes it a list of today's
survivors: a screen run "as of" a past date over it leaves out whatever was
delisted since, which the validation figures say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tradingagents.dataflows.vendors import crypto_market
from tradingagents.dataflows.vendors.yahoo import screen as yahoo_screen

# Liquid US-listed ETFs across broad markets, styles, sectors, industries,
# countries, bonds, commodities and themes.
US_ETFS = ["SPY", "QQQ", "IWM", "DIA", "VTI", "RSP", "MDY", "IJR", "VUG", "VTV", "MTUM", "QUAL", "USMV", "SCHD", "VIG", "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC", "SMH", "SOXX", "IGV", "XBI", "IBB", "KRE", "XOP", "OIH", "XME", "GDX", "GDXJ", "ITB", "XHB", "XRT", "IYT", "ITA", "KWEB", "FXI", "EEM", "VWO", "EFA", "VEA", "EWJ", "EWZ", "INDA", "EWG", "EWU", "EWA", "EWY", "EWT", "TLT", "IEF", "SHY", "LQD", "HYG", "TIP", "AGG", "GLD", "SLV", "USO", "UNG", "DBC", "COPX", "URA", "LIT", "TAN", "ICLN", "ARKK", "BOTZ", "CIBR", "IBIT", "ETHA", "VNQ", "PAVE", "JETS"]  # noqa: SIM905 - a list this long reads better as one

# ASX-listed ETFs: Australian and global shares, sectors, themes, bonds, cash and metals.
ASX_ETFS = [f"{code}.AX" for code in ["VAS", "A200", "IOZ", "STW", "VGS", "IVV", "NDQ", "VTS", "VEU", "VDHG", "DHHF", "VAP", "VHY", "VGE", "VAF", "IAF", "QUAL", "MOAT", "HACK", "ASIA", "ETHI", "FAIR", "SEMI", "RBTZ", "ATEC", "FANG", "DRUG", "FOOD", "QRE", "OZR", "MVR", "MVW", "GDX", "QAU", "GOLD", "PMGOLD", "ETPMAG", "AAA", "BILL", "QPON", "HBRD", "IOO", "IEM", "IJR", "IHVV", "VISM", "VLC", "ACDC", "URNM", "CRYP", "VBTC", "IHD", "SYI", "MVA", "VSO", "SFY"]]  # noqa: SIM905

# Coins that are a dollar, or another coin in a wrapper: no trend of their own to screen.
_NOT_AN_ASSET = frozenset({
    "usdt", "usdc", "dai", "usds", "usde", "fdusd", "tusd", "pyusd", "usd1", "usdd", "busd", "susde", "susds",
    "usdtb", "rlusd", "bfusd", "usdf", "usdg", "usd0", "wbtc", "weth", "steth", "wsteth", "weeth", "cbbtc",
    "wbeth", "reth", "lbtc", "solvbtc", "jitosol", "msol", "bnsol", "rseth", "ezeth", "meth", "leo", "figr_heloc",
})


@dataclass(frozen=True)
class Universe:
    id: str
    label: str
    market: str            # us | au | crypto | mixed
    kind: str              # stock | etf | crypto | mixed
    description: str
    benchmark: str


UNIVERSES: dict[str, Universe] = {u.id: u for u in (
    Universe("us_large", "US large caps", "us", "stock",
             "US-listed companies above $20B, the 300 largest", "SPY"),
    Universe("us_mid", "US mid caps", "us", "stock",
             "US-listed companies between $3B and $20B, the 400 largest", "SPY"),
    Universe("asx_200", "ASX 200", "au", "stock",
             "The 200 largest ASX-listed companies", "^AXJO"),
    Universe("asx_small", "ASX small & mid caps", "au", "stock",
             "ASX-listed companies between A$300M and A$3B, the 250 largest", "^AXJO"),
    Universe("us_etfs", "US ETFs", "us", "etf",
             f"{len(US_ETFS)} liquid US-listed ETFs: markets, styles, sectors, countries, bonds, commodities, themes",
             "SPY"),
    Universe("asx_etfs", "ASX ETFs", "au", "etf",
             f"{len(ASX_ETFS)} ASX-listed ETFs: Australian and global shares, sectors, themes, bonds, metals",
             "^AXJO"),
    Universe("crypto_top", "Crypto top 50", "crypto", "crypto",
             "The 50 largest crypto assets by market cap, stablecoins and wrapped coins left out", "BTC-USD"),
    Universe("custom", "My list", "mixed", "mixed",
             "Tickers you name: a watchlist, your holdings, or an idea list", "SPY"),
)}


# The universe a custom list is ranked against, by market.
REFERENCE = {"us": "us_large", "au": "asx_200", "crypto": "crypto_top"}
# Yahoo's equity screener also returns exchange-traded funds; a company screen leaves them out.
_FUND_NAME = re.compile(r"\b(etf|index fund|ishares|betashares|spdr|vaneck|global x)\b|^vanguard ", re.I)


def _stock_rows(universe: str) -> list[dict]:
    if universe == "us_large":
        rows = yahoo_screen.equity_universe("us", 20e9, limit=300)
    elif universe == "us_mid":
        rows = yahoo_screen.equity_universe("us", 3e9, 20e9, limit=400)
    elif universe == "asx_200":
        rows = yahoo_screen.equity_universe("au", 5e8, limit=215)
    else:
        rows = yahoo_screen.equity_universe("au", 3e8, 3e9, limit=250)
    return [row for row in rows if not _FUND_NAME.search(str(row.get("name") or row.get("short_name") or ""))]


def kind_of(symbol: str) -> str:
    """What a symbol in a custom list is, from its spelling and the ETF lists."""
    if crypto_market.base_symbol(symbol):
        return "crypto"
    return "etf" if symbol in US_ETFS or symbol in ASX_ETFS else "stock"


def market_of(symbol: str) -> str:
    if crypto_market.base_symbol(symbol):
        return "crypto"
    return "au" if symbol.endswith(".AX") else "us"


def members(universe: str, tickers: list[str] | None = None) -> list[dict]:
    """The universe's instruments: ``symbol``, ``kind``, ``market`` and whatever the source gave."""
    spec = UNIVERSES[universe]
    if universe == "custom":
        symbols = list(dict.fromkeys(t.strip().upper() for t in tickers or [] if t.strip()))
        return [{"symbol": s, "kind": kind_of(s), "market": market_of(s)} for s in symbols]
    if spec.kind == "stock":
        return [{**row, "kind": "stock", "market": spec.market} for row in _stock_rows(universe)]
    if spec.kind == "etf":
        return [{"symbol": s, "kind": "etf", "market": spec.market} for s in (US_ETFS if spec.market == "us" else ASX_ETFS)]
    rows = []
    for coin in crypto_market.top_coins(120):
        symbol = str(coin.get("symbol") or "").lower()
        if not symbol or symbol in _NOT_AN_ASSET or "usd" in symbol:
            continue
        rows.append({"symbol": f"{symbol.upper()}-USD", "kind": "crypto", "market": "crypto",
                     "name": coin.get("name"), "market_cap": coin.get("market_cap"), "currency": "USD",
                     "ref_price": coin.get("current_price"),
                     "rank": coin.get("market_cap_rank"), "ath_change": coin.get("ath_change_percentage"),
                     "volume_24h": coin.get("total_volume")})
        if len(rows) >= 50:
            break
    return rows
