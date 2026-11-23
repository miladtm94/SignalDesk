"""Reddit posts from Reddit's public feed, asked once and remembered when refused (fork-owned).

Reddit answers anonymous search with HTTP 403 from most networks (RSS and JSON
alike), after a 429 that upstream's fetcher waits a minute on: every run paid
the minute and got nothing. Reddit has also closed its Data API to new apps:
since 2026 it accepts no public API applications and registers apps only on its
Developer Platform, whose apps run inside Reddit rather than reading it from
outside. So there is no key to add. What is left:

- The anonymous feed is asked once per run, with no wait. A refusal is
  remembered for half an hour, so later runs skip the request and say why.
- ApeWisdom's Reddit mention counts (``apewisdom.py``), keyless, stand in for
  the posts: how often the ticker was named, not what was said.

Posts are trimmed to the run's window.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime

from tradingagents.dataflows.date_window import coverage_gap, in_window
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.symbols import crypto_base

logger = logging.getLogger(__name__)

SOURCE = "Reddit"
PAGE = 100
BLOCKED_SECONDS = 30 * 60
_lock = threading.Lock()
_blocked_until = 0.0                           # anonymous feed refused until then

# Where an Australian listing is discussed; the US subreddits barely mention it.
AU_SUBREDDITS = ("ASX_Bets", "AusFinance", "ASX")


def _feed_posts(query: str, subreddits: list[str], timeout: float) -> list[dict]:
    """The anonymous feed, asked once; a refusal pauses it for ``BLOCKED_SECONDS``."""
    global _blocked_until
    with _lock:
        blocked = time.monotonic() < _blocked_until
    if blocked:
        raise VendorUnavailableError(f"{SOURCE} refuses anonymous search (asked again later)")
    try:
        from tradingagents.dataflows.vendors.reddit import _FEED_PAGE, _fetch_subreddit_rss
    except ImportError:  # upstream reworked its fetcher
        raise VendorUnavailableError(f"{SOURCE}'s anonymous feed reader is not available") from None
    posts = _fetch_subreddit_rss(query, "+".join(subreddits), _FEED_PAGE, timeout, _retry=False)
    if posts is None:
        with _lock:
            _blocked_until = time.monotonic() + BLOCKED_SECONDS
        raise VendorUnavailableError(f"{SOURCE} refuses anonymous search")
    return posts


def _when(post: dict) -> datetime | None:
    stamp = post.get("created_utc")
    try:
        return datetime.fromtimestamp(float(stamp), tz=UTC) if stamp else None
    except (TypeError, ValueError, OSError):
        return None


def fetch_reddit_posts(
    ticker: str,
    subreddits: list[str],
    *,
    limit_per_sub: int = 5,
    timeout: float = 10.0,
    start_date: str | None = None,
    end_date: str | None = None,
    screen=None,
) -> tuple[str, str]:
    """Recent posts about ``ticker`` in ``subreddits``: a text block and its outcome."""
    label = (crypto_base(ticker) or ticker).upper()
    subs = ", ".join(f"r/{s}" for s in subreddits)
    try:
        posts = _feed_posts(crypto_base(ticker) or ticker.split(".")[0], subreddits, timeout)
    except VendorUnavailableError as exc:
        logger.info("Reddit posts for %s unavailable: %s", label, exc)
        return (f"<Reddit unavailable: {exc} ({subs}); this is not an absence of discussion. Reddit no "
                f"longer grants API access to outside apps, so its mention counts below are the Reddit read.>",
                "unavailable")

    window = bool(start_date and end_date)
    kept = posts
    if window:
        start, end = datetime.strptime(start_date, "%Y-%m-%d"), datetime.strptime(end_date, "%Y-%m-%d")
        kept = [p for p in posts if in_window(_when(p), start, end)]
    if not kept:
        gap = window and len(posts) >= PAGE and coverage_gap(
            [_when(p) for p in posts], start_date, end_date, "Reddit search", f"discussion of {label}")
        period = f"within {start_date}..{end_date}" if window else "recently"
        return gap or f"<no Reddit posts found mentioning {label} across {subs} {period}>", (
            "unavailable" if gap else "empty")

    note = ""
    if screen:
        keep, note = screen([f"{p['title']}\n{p['selftext']}"[:1000] for p in kept])
        kept = [p for p, ok in zip(kept, keep, strict=True) if ok]
        if not kept:
            return f"{note}\n\n<no Reddit posts about {label} after screening>", "empty"

    by_sub: dict[str, tuple[str, list[dict]]] = {s.lower(): (s, []) for s in subreddits}
    for post in kept:
        sub = post.get("subreddit") or (subreddits[0] if len(subreddits) == 1 else "unknown")
        by_sub.setdefault(sub.lower(), (sub, []))[1].append(post)
    blocks = []
    for sub, sub_posts in by_sub.values():
        if not sub_posts:
            blocks.append(f"r/{sub}: <no posts found mentioning {label}>")
            continue
        lines = [f"r/{sub} — {min(len(sub_posts), limit_per_sub)} of {len(sub_posts)} posts mentioning {label}:"]
        for post in sub_posts[:limit_per_sub]:
            when = _when(post)
            engagement = (f" · {post['score']} points, {post['comments']} comments"
                          if post.get("score") is not None else "")
            body = " ".join(str(post.get("selftext") or "").split())
            lines.append(f"  [{when:%Y-%m-%d}{engagement}] " + " ".join(str(post.get("title") or "").split())
                         + (f"\n    body excerpt: {body[:240]}{'…' if len(body) > 240 else ''}" if body else ""))
        blocks.append("\n".join(lines))
    return "\n\n".join(([note] if note else []) + ["(Source: Reddit's public feed.)"] + blocks), "ok"
