"""The data-source check: every source asked once for one ticker, each answer classified."""
from __future__ import annotations

import pytest

from tradingagents.dataflows import health
from tradingagents.dataflows.errors import (
    NoMarketDataError,
    VendorNotConfiguredError,
    VendorUnavailableError,
)


@pytest.mark.unit
@pytest.mark.parametrize("text,status", [
    ("# Stock data for NVDA\nDate,Open", "ok"),
    ("DATA_UNAVAILABLE: no configured vendor could serve get_news right now", "unavailable"),
    ("<Reddit unavailable: Reddit refuses anonymous search; this is not an absence>", "unavailable"),
    ("# Company Fundamentals for NVDA\n# Point-in-time as of: 2026-08-01\n\nProfile fundamentals are withheld for this date.", "withheld"),
    ("No insider transactions reported for symbol 'SPY'", "empty"),
    ("<no Reddit posts found mentioning NVDA across r/stocks recently>", "empty"),
    ("NOT_A_FUND: NVDA is listed as EQUITY", "not_applicable"),
    ("", "empty"),
])
def test_an_answer_is_classified_by_how_it_reads(text, status):
    assert health._classify(text) == status


def _plan(monkeypatch, kind, fetches):
    monkeypatch.setattr(health, "_kind", lambda ticker: kind)
    monkeypatch.setattr(health, "checks", lambda ticker, day: [
        (name, "Group", name.title(), applies, fetch) for name, applies, fetch in fetches])


def _raise(error):
    def fetch():
        raise error
    return fetch


@pytest.mark.unit
def test_every_source_reports_a_status_and_none_raises(monkeypatch):
    everything = {"stock", "etf", "crypto"}
    _plan(monkeypatch, "etf", [
        ("prices", everything, lambda: "Date,Close\n2026-11-13,100"),
        ("statements", {"stock"}, lambda: pytest.fail("a fund has no statements to ask for")),
        ("news", everything, _raise(VendorUnavailableError("Google News search did not answer (HTTP 429)"))),
        ("macro", everything, _raise(VendorNotConfiguredError("FRED_API_KEY is not set"))),
        ("insiders", everything, _raise(NoMarketDataError("VAS.AX", "VAS.AX", "no insider data"))),
        ("social", everything, lambda: "NOT_APPLICABLE: StockTwits lists US securities"),
        ("broken", everything, _raise(KeyError("shape changed"))),
    ])
    report = health.check_sources("vas.ax", "2026-11-16")
    statuses = {row["id"]: row["status"] for row in report["sources"]}
    assert statuses == {"prices": "ok", "statements": "not_applicable", "news": "unavailable",
                        "macro": "not_configured", "insiders": "empty", "social": "not_applicable", "broken": "error"}
    assert report["ticker"] == "VAS.AX" and report["kind"] == "etf"
    assert report["working"] == 1 and report["applicable"] == 5          # the two that do not apply are not counted
    news = next(row for row in report["sources"] if row["id"] == "news")
    assert "HTTP 429" in news["detail"] and news["chars"] == 0


@pytest.mark.unit
def test_keys_are_reported_as_set_or_not_never_by_value(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "super-secret")
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    keys = {key["name"]: key for key in health.key_status()}
    assert keys["Finnhub"]["configured"] is True and keys["FRED"]["configured"] is False
    assert "Reddit Data API" not in keys          # Reddit no longer issues keys to outside apps
    assert "super-secret" not in str(keys)


@pytest.mark.unit
def test_the_plan_covers_what_each_kind_of_instrument_needs():
    plan = {identifier: applies for identifier, _group, _label, applies, _fetch in health.checks("NVDA", "2026-11-16")}
    assert "etf" in plan["fund"] and "stock" not in plan["fund"]
    assert "crypto" in plan["crypto"] and "etf" not in plan["crypto"]
    assert "etf" not in plan["income"] and "crypto" not in plan["filings"]
    assert all(kind in plan["prices"] for kind in ("stock", "etf", "crypto"))
