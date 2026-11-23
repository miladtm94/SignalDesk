"""Symbol lookup: a bare coin code is told apart from the fund that shares it, offline."""

from __future__ import annotations

import pandas as pd
import pytest

from tradingagents.dataflows.vendors.yahoo import lookup

PRICES = {"BTC": 25.78, "BTC-USD": 60926.0, "SOL-USD": 70.5, "NXT.AX": 9.14}
INFO = {"BTC": {"quoteType": "ETF", "longName": "Grayscale Bitcoin Mini Trust ETF", "currency": "USD"},
        "BTC-USD": {"quoteType": "CRYPTOCURRENCY", "shortName": "Bitcoin USD", "currency": "USD"},
        "SOL-USD": {"quoteType": "CRYPTOCURRENCY", "shortName": "Solana USD", "currency": "USD"},
        "NXT.AX": {"quoteType": "EQUITY", "longName": "NEXTDC Limited", "currency": "AUD"}}


class FakeTicker:
    def __init__(self, symbol):
        self.symbol = symbol

    def history(self, period, auto_adjust=False):
        price = PRICES.get(self.symbol)
        if price is None:
            return pd.DataFrame()
        return pd.DataFrame({"Close": [price]}, index=pd.to_datetime(["2026-11-20"]))

    def get_info(self):
        return INFO.get(self.symbol, {})


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(lookup.yf, "Ticker", FakeTicker)
    monkeypatch.setattr(lookup, "_cache", {})


@pytest.mark.unit
def test_a_bare_coin_code_is_the_fund_with_the_coin_beside_it():
    found = lookup.resolve("BTC", "stock")
    assert found["kind"] == "etf" and found["alternative"]["symbol"] == "BTC-USD"


@pytest.mark.unit
def test_a_crypto_analysis_of_a_bare_code_means_the_coin():
    found = lookup.resolve("BTC", "crypto")
    assert found["symbol"] == "BTC-USD" and found["asset_type"] == "crypto" and "alternative" not in found


@pytest.mark.unit
def test_a_code_with_no_prices_of_its_own_falls_to_the_coin():
    assert lookup.resolve("SOL", "stock")["symbol"] == "SOL-USD"


@pytest.mark.unit
def test_an_unknown_symbol_is_none_and_a_listing_resolves():
    assert lookup.resolve("ZZQQX") is None
    nxt = lookup.resolve("nxt.ax")
    assert nxt["name"] == "NEXTDC Limited" and nxt["currency"] == "AUD" and nxt["last_close"] == 9.14


@pytest.mark.unit
def test_an_unreachable_yahoo_is_not_a_missing_instrument(monkeypatch):
    class Down(FakeTicker):
        def history(self, period, auto_adjust=False):
            raise ConnectionError("offline")

    monkeypatch.setattr(lookup.yf, "Ticker", Down)
    with pytest.raises(lookup.LookupUnavailable):
        lookup.resolve("NVDA")


@pytest.mark.unit
def test_search_puts_the_exact_symbol_and_its_coin_first(monkeypatch):
    class FakeSearch:
        def __init__(self, text, max_results, news_count):
            self.quotes = [{"symbol": "BTC-USD", "quoteType": "CRYPTOCURRENCY", "shortname": "Bitcoin USD",
                            "exchDisp": "CCC"},
                           {"symbol": "BTC=F", "quoteType": "FUTURE", "shortname": "Bitcoin Futures"},
                           {"symbol": "XYZ", "quoteType": "OPTION"}]

    monkeypatch.setattr(lookup.yf, "Search", FakeSearch)
    found = lookup.search("btc")
    assert [m["symbol"] for m in found] == ["BTC", "BTC-USD", "BTC=F"]          # the option is dropped
    assert found[0]["kind_label"] == "ETF" and found[1]["asset_type"] == "crypto"


@pytest.mark.unit
def test_yfinance_s_missing_prices_error_is_not_an_outage(monkeypatch):
    class YFPricesMissingError(Exception):
        pass

    class Missing(FakeTicker):
        def history(self, period, auto_adjust=False):
            raise YFPricesMissingError("possibly delisted")

    monkeypatch.setattr(lookup.yf, "Ticker", Missing)
    assert lookup.resolve("ZZQQX") is None


@pytest.mark.unit
def test_an_http_404_is_a_missing_instrument_and_a_timeout_is_not(monkeypatch):
    class Http404(FakeTicker):
        def history(self, period, auto_adjust=False):
            raise RuntimeError('HTTP Error 404: {"description":"Quote not found for symbol: ZZQQX"}')

    monkeypatch.setattr(lookup.yf, "Ticker", Http404)
    assert lookup.resolve("ZZQQX") is None

    class Timeout(FakeTicker):
        def history(self, period, auto_adjust=False):
            raise TimeoutError("read timed out")

    monkeypatch.setattr(lookup.yf, "Ticker", Timeout)
    monkeypatch.setattr(lookup, "_cache", {})
    with pytest.raises(lookup.LookupUnavailable):
        lookup.resolve("NVDA")
