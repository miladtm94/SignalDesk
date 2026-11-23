"""News that says what the articles contain, and Finnhub as the keyed source.

Google News gives a headline and a publisher. The summaries of the articles
published in the run's window are added from Yahoo's feed (and Finnhub with a
key), and a site's quote page is no longer counted as a headline.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tradingagents.dataflows import date_window
from tradingagents.dataflows.errors import NoMarketDataError, VendorNotConfiguredError
from tradingagents.dataflows.vendors import finnhub, google_news

TODAY = "2026-11-16"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(date_window, "get_current_date", lambda: TODAY)
    monkeypatch.setattr(finnhub, "get_current_date", lambda: TODAY)
    from tradingagents.dataflows import config
    monkeypatch.setattr(config, "_config", {**config.get_config(), "data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(google_news, "_profile_name", lambda canonical: "NVIDIA Corporation")
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)


@pytest.mark.unit
@pytest.mark.parametrize("title,junk", [
    ("NVIDIA Corporation (NVDA) Stock Price, News, Quote & History", True),
    ("NVIDIA (NVDA) Stock Price, Quote, News & History", True),
    ("BHP Group share price today", True),
    ("Nvidia stock price target cut after CEO exit", False),
    ("Why Nvidia shares fell 8% on Thursday", False),
])
def test_a_quote_page_is_not_news(title, junk):
    assert google_news.is_quote_page(title) is junk


def _yahoo_feed(monkeypatch, articles):
    from tradingagents.dataflows.vendors.yahoo import news as yahoo_news

    class Ticker:
        def __init__(self, symbol):
            pass

        def get_news(self, count=10):
            return [{"content": {"title": title, "summary": summary, "pubDate": published,
                                 "provider": {"displayName": source}}} for title, summary, published, source in articles]

    monkeypatch.setattr(yahoo_news.yf, "Ticker", Ticker)


LONG = "Analysts cut their targets after the chief executive resigned, citing uncertainty over the product roadmap."


@pytest.mark.unit
def test_summaries_are_added_for_articles_in_the_window_that_name_the_company(monkeypatch):
    _yahoo_feed(monkeypatch, [
        ("Wall Street sours on Nvidia after exit", LONG, "2026-11-15T13:00:00Z", "Yahoo Finance"),
        ("Bitcoin slides again", "Crypto fell as traders cut risk across the board this week, analysts said.",
         "2026-11-15T12:00:00Z", "CoinDesk"),                                       # tagged NVDA, about something else
        ("Nvidia guidance preview", LONG, "2026-10-01T12:00:00Z", "Reuters"),       # before the window
        ("Nvidia short note", "Too short.", "2026-11-14T12:00:00Z", "Blog"),
    ])
    text = google_news.article_summaries("NVDA", "2026-11-09", "2026-11-16")
    assert "### What the articles say (Yahoo Finance" in text
    assert "Wall Street sours on Nvidia" in text and "Analysts cut their targets" in text
    assert "Bitcoin" not in text and "guidance preview" not in text and "short note" not in text


@pytest.mark.unit
def test_headlines_survive_when_no_summary_source_answers(monkeypatch):
    from tradingagents.dataflows.vendors.yahoo import news as yahoo_news

    def down(symbol):
        raise RuntimeError("Yahoo Finance is currently down")

    monkeypatch.setattr(yahoo_news.yf, "Ticker", down)
    monkeypatch.setattr(google_news, "search", lambda query, start, end, edition=None: [
        {"title": "Nvidia chief resigns", "source": "Reuters", "published": "2026-11-12T10:00:00+00:00"}])
    text = google_news.get_news_google("NVDA", "2026-11-09", "2026-11-16")
    assert "Nvidia chief resigns" in text and "What the articles say" not in text


@pytest.mark.unit
def test_finnhub_is_skipped_without_a_key_and_for_listings_it_does_not_cover(monkeypatch):
    with pytest.raises(VendorNotConfiguredError):
        finnhub.get_news("NVDA", "2026-11-09", "2026-11-16")
    monkeypatch.setenv("FINNHUB_API_KEY", "secret-key")
    with pytest.raises(NoMarketDataError):
        finnhub.get_insider_transactions("BHP.AX", TODAY)


@pytest.mark.unit
def test_finnhub_news_carries_summaries_and_sends_the_key_in_a_header(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "secret-key")
    seen = {}

    def get_json(url, **kwargs):
        seen.update(url=url, params=kwargs["params"], headers=kwargs["headers"])
        stamp = int(datetime(2026, 11, 12, 10, tzinfo=UTC).timestamp())
        return [{"datetime": stamp, "headline": "Nvidia chief resigns", "summary": LONG, "source": "Reuters"}]

    monkeypatch.setattr(finnhub, "get_json", get_json)
    text = finnhub.get_news("NVDA", "2026-11-09", "2026-11-16")
    assert "2026-11-12 · Reuters · Nvidia chief resigns" in text and "Analysts cut their targets" in text
    assert seen["headers"] == {"X-Finnhub-Token": "secret-key"} and "secret-key" not in str(seen["params"])
    assert seen["params"] == {"symbol": "NVDA", "from": "2026-11-09", "to": "2026-11-16"}


@pytest.mark.unit
def test_finnhub_insider_trades_are_served_by_filing_date(monkeypatch):
    monkeypatch.setenv("FINNHUB_API_KEY", "secret-key")
    monkeypatch.setattr(finnhub, "get_json", lambda url, **kwargs: {"data": [
        {"name": "Doe Jane", "share": 1000, "change": -500, "filingDate": "2026-11-10",
         "transactionDate": "2026-11-06", "transactionCode": "S", "transactionPrice": 200.0},
        {"name": "Roe Rick", "share": 9000, "change": 2000, "filingDate": "2026-11-14",
         "transactionDate": "2026-11-11", "transactionCode": "P", "transactionPrice": 150.0},
    ]})
    late = finnhub.get_insider_transactions("NVDA", TODAY)
    assert "Open-market buys $300,000; open-market sells $100,000" in late and "Roe Rick" in late
    # Traded on the 11th, filed on the 14th: a run dated the 12th could not have known.
    early = finnhub.get_insider_transactions("NVDA", "2026-11-12")
    assert "Roe Rick" not in early and "Doe Jane" in early
