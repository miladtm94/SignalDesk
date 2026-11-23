"""What stands in for company fundamentals on a fund or a coin, and the SEC filing feed.

The fundamentals analyst's tools assume a company. For SPY, VAS.AX or BTC-USD
they all came back empty and the report was written from a price. These cover
the fund profile, the crypto profile and the dated SEC filings list, each of
which must also say plainly when it is asked about the wrong kind of instrument.
"""
from __future__ import annotations

import pandas as pd
import pytest

from tradingagents.agents import signaldesk_tools
from tradingagents.agents.analysts import fundamentals_analyst
from tradingagents.dataflows import date_window
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.vendors import crypto_market, sec_filings
from tradingagents.dataflows.vendors.yahoo import funds

TODAY = "2026-11-16"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(date_window, "get_current_date", lambda: TODAY)
    monkeypatch.setattr(funds, "get_current_date", lambda: TODAY)
    monkeypatch.setattr(crypto_market, "get_current_date", lambda: TODAY)
    monkeypatch.setattr(sec_filings, "get_current_date", lambda: TODAY)
    from tradingagents.dataflows import config
    monkeypatch.setattr(config, "_config", {**config.get_config(), "data_cache_dir": str(tmp_path)})


class _Funds:
    description = "Tracks the S&P 500."
    fund_overview = {"categoryName": "Large Blend", "family": "State Street", "legalType": "Exchange Traded Fund"}
    fund_operations = pd.DataFrame({"SPY": [0.000945, 0.03]},
                                   index=["Annual Report Expense Ratio", "Annual Holdings Turnover"])
    asset_classes = {"stockPosition": 0.999, "cashPosition": 0.001, "bondPosition": 0.0}
    top_holdings = pd.DataFrame({"Name": ["Apple Inc", "NVIDIA Corp"], "Holding Percent": [0.077, 0.0758]},
                                index=pd.Index(["AAPL", "NVDA"], name="Symbol"))
    sector_weightings = {"technology": 0.3823, "financial_services": 0.1203, "utilities": 0.0}
    equity_holdings = pd.DataFrame({"SPY": [0.0416, 0.197]}, index=["Price/Earnings", "Price/Book"])


def _ticker(info, fund=_Funds):
    class Ticker:
        def __init__(self, symbol):
            self.info = info
            self.funds_data = fund()

    return Ticker


ETF_INFO = {"quoteType": "ETF", "longName": "SPDR S&P 500 ETF Trust", "currency": "USD", "totalAssets": 7.9e11,
            "regularMarketPrice": 754.37, "navPrice": 754.06, "yield": 0.01, "ytdReturn": 11.7,
            "threeYearAverageReturn": 0.211, "fundInceptionDate": 727660800}


@pytest.mark.unit
def test_a_fund_profile_reports_holdings_cost_size_and_returns(monkeypatch):
    monkeypatch.setattr(funds.yf, "Ticker", _ticker(ETF_INFO))
    text = funds.get_fund_profile("SPY", TODAY)
    assert "Expense ratio: 0.09% a year" in text            # the report gives a fraction; 0.000945 is 0.09%
    assert "Assets under management: 790.00B USD" in text and "Listed since: 1993-01-22" in text
    assert "754.37 vs NAV 754.06 (+0.04%)" in text
    assert "Year to date +11.7%" in text and "3 years, a year +21.1%" in text     # percent and fraction, each as given
    assert "Top holdings (2 largest: 15.3% of the fund)" in text and "| Apple Inc | AAPL | 7.70% |" in text
    assert "Technology 38.2%, Financial services 12.0%" in text and "Utilities" not in text
    assert "P/E 24.0, P/B 5.1" in text                      # Yahoo gives the yield; the multiple is its inverse


@pytest.mark.unit
def test_a_company_is_told_it_is_not_a_fund(monkeypatch):
    monkeypatch.setattr(funds.yf, "Ticker", _ticker({"quoteType": "EQUITY"}))
    assert funds.get_fund_profile("NVDA", TODAY).startswith("NOT_A_FUND: NVDA is listed as EQUITY")


@pytest.mark.unit
def test_a_fund_profile_is_withheld_from_a_past_run(monkeypatch):
    monkeypatch.setattr(funds.yf, "Ticker", lambda symbol: pytest.fail("no request for a past date"))
    assert "withheld for this date" in funds.get_fund_profile("SPY", "2026-08-01")


@pytest.mark.unit
def test_a_fund_with_missing_sections_still_reports_the_rest(monkeypatch):
    class Sparse:
        description = ""
        fund_overview = {"family": "BetaShares"}

        @property
        def fund_operations(self):
            raise KeyError("no operations")

        asset_classes = {}
        top_holdings = pd.DataFrame()
        sector_weightings = {}
        equity_holdings = pd.DataFrame()

    monkeypatch.setattr(funds.yf, "Ticker", _ticker({"quoteType": "ETF", "longName": "BetaShares NASDAQ 100",
                                                     "totalAssets": 9.7e9, "currency": "AUD"}, Sparse))
    text = funds.get_fund_profile("NDQ.AX", TODAY)
    assert "Issuer: BetaShares" in text and "9.70B AUD" in text and "Expense ratio" not in text


COIN = {"id": "bitcoin", "symbol": "btc", "name": "Bitcoin", "current_price": 64742, "market_cap": 1.30e12,
        "market_cap_rank": 1, "fully_diluted_valuation": 1.30e12, "total_volume": 3.756e10,
        "circulating_supply": 20.11e6, "max_supply": 21e6, "total_supply": 20.11e6, "ath": 126080,
        "ath_change_percentage": -48.7, "ath_date": "2025-10-06T10:57:42.000Z",
        "price_change_percentage_24h": 4.2, "price_change_percentage_7d_in_currency": -13.2}
FEAR = {"data": [{"value": "10", "value_classification": "Extreme Fear", "timestamp": "1794787200"},      # 2026-11-16
                 {"value": "25", "value_classification": "Extreme Fear", "timestamp": "1785801600"},      # 2026-08-04
                 {"value": "60", "value_classification": "Greed", "timestamp": "1780000000"}]}


def _crypto_sources(monkeypatch, fail=()):
    asked = []

    def get_json(url, **kwargs):
        asked.append(url)
        for name in fail:
            if name in url:
                raise VendorUnavailableError(f"{name} answered HTTP 503")
        if "coins/markets" in url:
            return [COIN, {**COIN, "name": "Bitcoin clone", "market_cap": 5.0}]
        if "/global" in url:
            return {"data": {"total_market_cap": {"usd": 2.19e12}, "market_cap_change_percentage_24h_usd": -1.8,
                             "market_cap_percentage": {"btc": 59.4, "eth": 10.1}}}
        if "alternative.me" in url:
            return FEAR
        if "bybit" in url:
            return {"result": {"list": [{"fundingRate": "-0.000057", "fundingIntervalHour": "8",
                                         "openInterestValue": "4560000000"}]}}
        raise AssertionError(url)

    monkeypatch.setattr(crypto_market, "get_json", get_json)
    return asked


@pytest.mark.unit
def test_a_crypto_profile_reports_supply_market_and_positioning(monkeypatch):
    _crypto_sources(monkeypatch)
    text = crypto_market.get_crypto_profile("BTC-USD", TODAY)
    assert "Bitcoin (BTC): price $64,742; market cap $1.30T, rank 1" in text and "Bitcoin clone" not in text
    assert "95.8% of the 21.00M maximum" in text and "now -48.7% from it" in text
    assert "Bitcoin 59.4% of it" in text
    assert "funding -0.0057% every 8 hours (-6.2% a year; shorts pay longs); open interest $4.56B" in text
    assert "Fear & Greed index on 2026-11-16: 10 of 100 (Extreme Fear)" in text


@pytest.mark.unit
def test_a_past_crypto_run_gets_only_the_index_as_it_stood(monkeypatch):
    asked = _crypto_sources(monkeypatch)
    text = crypto_market.get_crypto_profile("SOL-USD", "2026-08-04")
    assert "Withheld for 2026-08-04" in text and "Fear & Greed index on 2026-08-04: 25 of 100" in text
    assert all("alternative.me" in url for url in asked)        # nothing live was even requested


@pytest.mark.unit
def test_one_source_down_costs_only_its_section(monkeypatch):
    _crypto_sources(monkeypatch, fail=("bybit", "okx", "binance", "/global"))
    text = crypto_market.get_crypto_profile("BTC-USD", TODAY)
    assert "Valuation and supply" in text and "Fear & Greed" in text
    assert "Derivatives positioning" not in text and "source(s) did not answer" in text


@pytest.mark.unit
def test_every_source_down_is_an_outage_and_a_stock_is_not_crypto(monkeypatch):
    _crypto_sources(monkeypatch, fail=("coingecko", "alternative", "bybit", "okx", "binance"))
    with pytest.raises(VendorUnavailableError):
        crypto_market.get_crypto_profile("BTC-USD", TODAY)
    assert signaldesk_tools.get_crypto_profile.func("BTC-USD", TODAY, TODAY).startswith("DATA_UNAVAILABLE")
    assert crypto_market.get_crypto_profile("NVDA", TODAY).startswith("NOT_CRYPTO")


@pytest.mark.unit
@pytest.mark.parametrize("ticker,base", [("BTC-USD", "BTC"), ("BTCUSDT", "BTC"), ("SUI-USD", "SUI"), ("NVDA", None),
                                         ("BHP.AX", None)])
def test_base_symbol(ticker, base):
    assert crypto_market.base_symbol(ticker) == base


SUBMISSIONS = {"name": "ACME CORP", "filings": {"recent": {
    "filingDate": ["2026-11-12", "2026-11-05", "2026-11-04", "2026-10-20", "2026-10-02", "2026-06-01"],
    "form": ["8-K", "4", "8-K", "S-3ASR", "4", "10-Q"],
    "items": ["5.02,9.01", "", "2.02,9.01", "", "", ""],
    "accessionNumber": ["0001-26-000009", "0001-26-000008", "0001-26-000007", "0001-26-000006", "0001-26-000005",
                        "0001-26-000001"],
    "primaryDocument": ["a.htm"] * 6, "primaryDocDescription": [""] * 6}}}


class _Page:
    def __init__(self, payload=None, text=""):
        self._payload, self.text = payload, text

    def json(self):
        return self._payload


def _edgar(monkeypatch, release="<html><body><p>ACME REPORTS RECORD THIRD QUARTER. " + "Revenue rose 20%. " * 30
           + "</p></body></html>"):
    monkeypatch.setattr(sec_filings.sec_edgar, "cik_for", lambda ticker: "0000000042" if ticker == "ACME" else None)
    monkeypatch.setattr(sec_filings, "_submissions", lambda cik: SUBMISSIONS)
    asked = []

    def get(url):
        asked.append(url)
        if url.endswith("index.json"):
            return _Page({"directory": {"item": [{"name": "acme-8k.htm"}, {"name": "ex992slides.htm"},
                                                 {"name": "acme-ex991.htm"}]}})
        return _Page(text=release)

    monkeypatch.setattr(sec_filings, "_get", get)
    return asked


@pytest.mark.unit
def test_filings_name_each_event_and_quote_the_latest_earnings_release(monkeypatch):
    asked = _edgar(monkeypatch)
    text = sec_filings.get_company_filings("ACME", TODAY)
    assert "| 2026-11-12 | 8-K | director or officer departed or appointed |" in text
    assert "| 2026-11-04 | 8-K | results of operations (earnings release) |" in text
    assert "shelf registration" in text and "| 10-Q |" not in text        # June is outside the 120 days
    assert "Form 4 (an insider's trade): 2 filed in the window, 1 of them in the last 30 days." in text
    assert "### Earnings release filed 2026-11-04" in text and "ACME REPORTS RECORD THIRD QUARTER" in text
    assert asked[-1].endswith("/42/000126000007/acme-ex991.htm")          # exhibit 99.1, not the slides


@pytest.mark.unit
def test_a_past_run_sees_only_what_was_filed_by_then(monkeypatch):
    _edgar(monkeypatch)
    text = sec_filings.get_company_filings("ACME", "2026-11-03")
    assert "2026-11-12" not in text and "2026-11-04" not in text and "Earnings release" not in text
    assert "S-3ASR" in text and "| 2026-06-01 |" not in text


@pytest.mark.unit
def test_a_release_that_cannot_be_read_leaves_the_table(monkeypatch):
    _edgar(monkeypatch, release="short")
    text = sec_filings.get_company_filings("ACME", TODAY)
    assert "results of operations" in text and "### Earnings release" not in text


@pytest.mark.unit
def test_a_non_filer_gets_a_plain_note_from_the_tool(monkeypatch):
    _edgar(monkeypatch)
    note = signaldesk_tools.get_company_filings.func("BHP.AX", TODAY, TODAY)
    assert note.startswith("No SEC filings for BHP.AX") and "rely on the news tools" in note


@pytest.mark.unit
def test_the_fundamentals_analyst_is_offered_the_instrument_tools():
    names = [tool.name for tool in fundamentals_analyst.TOOLS]
    assert {"get_fund_profile", "get_crypto_profile", "get_company_filings"} <= set(names)
