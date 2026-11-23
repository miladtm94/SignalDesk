"""The sentiment analyst's social sources, as SignalDesk serves them.

Reddit refuses anonymous search and StockTwits lists no ASX security, so the
analyst was handed "unavailable" twice for most of what it was asked about.
These cover the sources added around that: ApeWisdom's mention counts, Bluesky
search (the one source that takes a date range), Reddit's own API with a key,
and the wrappers that keep upstream's names.
"""
from __future__ import annotations

import pytest

from tradingagents.dataflows import coverage, date_window, social
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.vendors import apewisdom, bluesky, reddit_api

TODAY = "2026-11-16"


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(date_window, "get_current_date", lambda: TODAY)
    monkeypatch.setenv("TRADINGAGENTS_CACHE_DIR", str(tmp_path))
    from tradingagents.dataflows import config
    monkeypatch.setattr(config, "_config", {**config.get_config(), "data_cache_dir": str(tmp_path)})
    monkeypatch.setattr(reddit_api, "_blocked_until", 0.0)


def _table(monkeypatch, rows, pages=1):
    calls = []

    def get_json(url, **kwargs):
        calls.append(url)
        return {"pages": pages, "results": rows}

    monkeypatch.setattr(apewisdom, "get_json", get_json)
    return calls


ROWS = [{"rank": 1, "ticker": "NVDA", "mentions": 444, "upvotes": 7816, "rank_24h_ago": 3, "mentions_24h_ago": 222},
        {"rank": 2, "ticker": "SPY", "mentions": 50, "upvotes": 10, "rank_24h_ago": 1, "mentions_24h_ago": 60}]


@pytest.mark.unit
def test_mention_counts_report_rank_and_change(monkeypatch):
    _table(monkeypatch, ROWS)
    text, outcome = apewisdom.reddit_buzz("NVDA", TODAY)
    assert outcome == "ok"
    assert "rank 1 of 2" in text and "444 mentions (222 a day earlier, +100%)" in text and "7,816 upvotes" in text


@pytest.mark.unit
def test_a_ticker_nobody_mentions_is_an_observation_not_an_outage(monkeypatch):
    _table(monkeypatch, ROWS)
    text, outcome = apewisdom.reddit_buzz("COST", TODAY)
    assert outcome == "empty" and "not among the 2 most-mentioned" in text


@pytest.mark.unit
def test_mention_counts_are_not_served_to_a_past_run_or_an_asx_listing(monkeypatch):
    calls = _table(monkeypatch, ROWS)
    text, outcome = apewisdom.reddit_buzz("NVDA", "2026-08-01")
    assert outcome == "withheld" and "last 24 hours only" in text
    text, outcome = apewisdom.reddit_buzz("BHP.AX", TODAY)
    assert outcome == "unavailable" and "US-listed" in text
    assert calls == []          # neither needed a request


@pytest.mark.unit
def test_crypto_is_looked_up_under_its_own_table(monkeypatch):
    calls = _table(monkeypatch, [{"rank": 1, "ticker": "BTC.X", "mentions": 9, "upvotes": 1}])
    text, outcome = apewisdom.reddit_buzz("BTC-USD", TODAY)
    assert outcome == "ok" and "all-crypto" in calls[0] and "crypto subreddits" in text


@pytest.mark.unit
def test_an_outage_is_reported_as_unavailable(monkeypatch):
    def down(url, **kwargs):
        raise VendorUnavailableError("ApeWisdom answered HTTP 503")

    monkeypatch.setattr(apewisdom, "get_json", down)
    text, outcome = apewisdom.reddit_buzz("NVDA", TODAY)
    assert outcome == "unavailable" and "not an absence of discussion" in text


def _post(text, handle="a.bsky.social", likes=1, reposts=0, replies=0, when="2026-11-12T10:00:00Z"):
    return {"author": {"handle": handle}, "record": {"text": text, "createdAt": when},
            "likeCount": likes, "repostCount": reposts, "replyCount": replies}


@pytest.mark.unit
def test_bluesky_searches_a_us_ticker_by_cashtag_inside_the_window(monkeypatch):
    asked = {}

    def get_json(url, **kwargs):
        asked.update(kwargs["params"])
        return {"hitsTotal": 3, "posts": [
            _post("$NVDA guidance looks conservative into the print", likes=40, reposts=5),
            _post("$NVDA", likes=900),                                             # a bare cashtag over a picture
            _post("Daily wrap $QQQ $SPY $NVDA $AMD $TSLA $AAPL $MSFT movers today", likes=50),   # a scanner digest
            _post("I think $NVDA is fine here honestly", likes=2),
        ]}

    monkeypatch.setattr(bluesky, "get_json", get_json)
    text, outcome = bluesky.fetch_bluesky_posts("NVDA", "2026-11-09", "2026-11-16")
    assert outcome == "ok"
    assert asked["q"] == "$NVDA" and asked["since"] == "2026-11-09T00:00:00Z" and asked["until"] == "2026-11-17T00:00:00Z"
    assert "guidance looks conservative" in text and "♥40 ↻5" in text
    assert "Daily wrap" not in text and "♥900" not in text
    assert text.index("guidance") < text.index("is fine here")      # most engaged-with first


@pytest.mark.unit
def test_bluesky_searches_an_asx_listing_by_company_name(monkeypatch):
    asked = {}

    def get_json(url, **kwargs):
        asked.update(kwargs["params"])
        return {"posts": [_post("NEXTDC pauses uncontracted data centre projects after backlash"),
                          _post("BHP stands for brochure horsepower in the car world")]}

    monkeypatch.setattr(bluesky, "get_json", get_json)
    text, outcome = bluesky.fetch_bluesky_posts("NXT.AX", "2026-11-09", "2026-11-16", name="NEXTDC")
    assert asked["q"] == '"NEXTDC"' and outcome == "ok"
    assert "pauses uncontracted" in text and "brochure" not in text


@pytest.mark.unit
def test_bluesky_without_a_searchable_name_says_so(monkeypatch):
    monkeypatch.setattr(bluesky, "get_json", lambda *a, **k: pytest.fail("no request expected"))
    text, outcome = bluesky.fetch_bluesky_posts("BHP.AX", "2026-11-09", "2026-11-16", name=None)
    assert outcome == "unavailable" and "not an absence of discussion" in text


@pytest.mark.unit
def test_one_account_cannot_fill_the_block(monkeypatch):
    posts = [_post(f"$NVDA take number {i} with enough words to read", handle="loud.bsky.social", likes=100 - i)
             for i in range(6)] + [_post("$NVDA a second voice with a real opinion", handle="other.bsky.social")]
    monkeypatch.setattr(bluesky, "get_json", lambda *a, **k: {"posts": posts})
    text, _ = bluesky.fetch_bluesky_posts("NVDA", "2026-11-09", "2026-11-16")
    assert text.count("@loud.bsky.social") == 2 and "@other.bsky.social" in text


@pytest.mark.unit
def test_anonymous_reddit_is_asked_once_then_skipped(monkeypatch):
    from tradingagents.dataflows.vendors import reddit as upstream
    calls = []

    def refused(ticker, sub, limit, timeout, _retry=True):
        calls.append(_retry)
        return None

    monkeypatch.setattr(upstream, "_fetch_subreddit_rss", refused)
    first, outcome = reddit_api.fetch_reddit_posts("NVDA", ["stocks"])
    again, _ = reddit_api.fetch_reddit_posts("NVDA", ["stocks"])
    assert outcome == "unavailable" and calls == [False]           # no minute-long back-off, no second request
    assert "no longer grants API access" in first and "asked again later" in again


@pytest.mark.unit
def test_reddit_feed_posts_are_trimmed_to_the_window(monkeypatch):
    from tradingagents.dataflows.vendors import reddit as upstream
    posts = [
        {"title": "NXT raise thoughts", "selftext": "Dilution again", "created_utc": 1794441600,
         "subreddit": "ASX_Bets"},                                                   # 2026-11-12
        {"title": "Old NXT thread", "selftext": "", "created_utc": 1785000000, "subreddit": "ASX_Bets"},
    ]
    monkeypatch.setattr(upstream, "_fetch_subreddit_rss", lambda *a, **k: posts)
    text, outcome = reddit_api.fetch_reddit_posts("NXT.AX", list(reddit_api.AU_SUBREDDITS),
                                                  start_date="2026-11-09", end_date="2026-11-16")
    assert outcome == "ok" and "NXT raise thoughts" in text and "Old NXT thread" not in text
    assert "r/AusFinance: <no posts found mentioning NXT.AX>" in text and "public feed" in text


@pytest.mark.unit
def test_reddit_keys_are_no_longer_offered(monkeypatch):
    # Reddit closed its Data API to new apps; a key left in .env must not change what is asked.
    monkeypatch.setenv("REDDIT_CLIENT_ID", "id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "secret")
    assert not hasattr(reddit_api, "configured") and not hasattr(reddit_api, "_access_token")
    from tradingagents.dataflows import health
    assert all("REDDIT_CLIENT_ID" not in key["env"] for key in health.OPTIONAL_KEYS)


@pytest.mark.unit
@pytest.mark.parametrize("ticker,suffix", [("BHP.AX", ".AX"), ("SHOP.TO", ".TO"), ("NVDA", None), ("BRK.B", None),
                                           ("BTC-USD", None)])
def test_exchange_suffix(ticker, suffix):
    assert social.exchange_suffix(ticker) == suffix


@pytest.mark.unit
def test_an_asx_listing_is_searched_in_the_australian_subreddits():
    assert social.subreddits_for("NXT.AX") == social.AU_SUBREDDITS
    assert social.subreddits_for("NVDA") == ("wallstreetbets", "stocks", "investing")
    assert social.subreddits_for("BTC-USD")[0] == "Bitcoin"


@pytest.mark.unit
def test_the_wrappers_name_every_source_and_report_each_outcome(monkeypatch):
    monkeypatch.setattr(social, "_company_name", lambda ticker: "NEXTDC")
    monkeypatch.setattr(social.upstream_stocktwits, "fetch_stocktwits_messages",
                        lambda *a, **k: pytest.fail("StockTwits lists no ASX security"))
    monkeypatch.setattr(social.bluesky, "fetch_bluesky_posts", lambda *a, **k: ("bluesky block", "ok"))
    monkeypatch.setattr(social.reddit_api, "fetch_reddit_posts", lambda *a, **k: ("<Reddit unavailable: x>", "unavailable"))
    monkeypatch.setattr(social.apewisdom, "reddit_buzz", lambda *a, **k: ("mention block", "ok"))
    seen = []
    with coverage.recording(lambda source, outcome: seen.append((source, outcome))):
        first = social.fetch_stocktwits_messages("NXT.AX", start_date="2026-11-09", end_date="2026-11-16")
        second = social.fetch_reddit_posts("NXT.AX", start_date="2026-11-09", end_date="2026-11-16")
    assert "not .AX listings" in first and "bluesky block" in first
    assert "<Reddit unavailable" in second and "mention block" in second
    # StockTwits and the mention table do not cover the ASX: the model is told,
    # but they are not tallied as sources this run went without.
    assert seen == [("bluesky", "ok"), ("reddit", "unavailable")]


@pytest.mark.unit
def test_a_us_ticker_tallies_all_four_sources(monkeypatch):
    monkeypatch.setattr(social, "_company_name", lambda ticker: "NVIDIA")
    monkeypatch.setattr(social.upstream_stocktwits, "fetch_stocktwits_messages",
                        lambda *a, **k: "Bullish: 6 (20%) · Bearish: 10 (33%)\n\n[2026-11-16 · @a · Bullish] $NVDA up")
    monkeypatch.setattr(social.bluesky, "fetch_bluesky_posts", lambda *a, **k: ("<no readable Bluesky posts>", "empty"))
    monkeypatch.setattr(social.reddit_api, "fetch_reddit_posts", lambda *a, **k: ("posts", "ok"))
    monkeypatch.setattr(social.apewisdom, "reddit_buzz", lambda *a, **k: ("mention block", "ok"))
    seen = []
    with coverage.recording(lambda source, outcome: seen.append((source, outcome))):
        social.fetch_stocktwits_messages("NVDA", start_date="2026-11-09", end_date="2026-11-16")
        social.fetch_reddit_posts("NVDA", start_date="2026-11-09", end_date="2026-11-16")
    assert seen == [("stocktwits", "ok"), ("bluesky", "empty"), ("reddit", "ok"), ("reddit_mentions", "ok")]


@pytest.mark.unit
def test_outcomes_go_nowhere_without_a_recorder_and_a_broken_one_costs_nothing():
    coverage.record("stocktwits", "ok")                       # no recorder bound: a no-op

    def broken(source, outcome):
        raise RuntimeError("tally failed")

    with coverage.recording(broken):
        coverage.record("stocktwits", "ok")
