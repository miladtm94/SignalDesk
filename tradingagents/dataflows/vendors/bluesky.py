"""Posts about an instrument from Bluesky's public search (fork-owned).

Bluesky's AppView answers post searches with no key or account, and its
robots.txt admits crawling the public API. Unlike the StockTwits and Reddit
feeds, the search takes a date range (``since``/``until``), so a run dated in
the past reads what was posted in its own window: the only social source here
that is point-in-time.

A US ticker is searched as its cashtag (``$NVDA``). Elsewhere a cashtag is
ambiguous (``$BHP`` matches a Polish workplace-safety acronym), so the company's
name is searched instead and a post is kept only if it names the company.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.fetch import cached, get_json
from tradingagents.dataflows.symbols import crypto_base, normalize_symbol

logger = logging.getLogger(__name__)

SOURCE = "Bluesky"
SEARCH = "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts"
PAGE = 60
LIVE_CACHE_SECONDS = 20 * 60
SETTLED_CACHE_SECONDS = 365 * 24 * 3600
_CASHTAG = re.compile(r"\$[A-Za-z][A-Za-z.]{0,7}\b")
# A post that lists many tickers is a scanner's digest, not a view on this one.
_MAX_CASHTAGS = 5
_HASHTAG = re.compile(r"#\w+")
_MAX_HASHTAGS = 6       # a wall of hashtags is promotion
_MIN_WORDS = 4
_PER_AUTHOR = 2


def _query(ticker: str, name: str | None) -> tuple[str, list[str]] | None:
    """The search to run and the terms a kept post must contain, or None when
    nothing unambiguous can be searched."""
    canonical = normalize_symbol(ticker)
    base = crypto_base(ticker)
    if base:
        return f"${base}", [f"${base}".lower()] + ([name.lower()] if name else [])
    if "." not in canonical and "=" not in canonical and not canonical.startswith("^"):
        return f"${canonical}", [f"${canonical}".lower()]
    if name and len(name) >= 5:
        return f'"{name}"', [name.lower()]
    return None


def _search(query: str, start_date: str, end_date: str) -> dict:
    until = (datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
    params = {"q": query, "limit": PAGE, "sort": "top", "lang": "en",
              "since": f"{start_date}T00:00:00Z", "until": until}
    settled = datetime.strptime(end_date, "%Y-%m-%d") < datetime.now() - timedelta(days=3)
    return cached("bluesky", f"{query}|{start_date}|{end_date}",
                  SETTLED_CACHE_SECONDS if settled else LIVE_CACHE_SECONDS,
                  lambda: get_json(SEARCH, source=SOURCE, params=params))


def _posts(data: dict, must_contain: list[str]) -> list[dict]:
    kept, per_author = [], {}
    for post in data.get("posts") or []:
        record = post.get("record") or {}
        text = " ".join(str(record.get("text") or "").split())
        lowered = text.lower()
        if not any(term in lowered for term in must_contain):
            continue
        if len(_CASHTAG.findall(text)) > _MAX_CASHTAGS or len(_HASHTAG.findall(text)) > _MAX_HASHTAGS:
            continue
        if len(_CASHTAG.sub("", text).split()) < _MIN_WORDS:
            continue  # a bare cashtag over a picture says nothing readable
        handle = (post.get("author") or {}).get("handle") or "?"
        if per_author.get(handle, 0) >= _PER_AUTHOR:
            continue
        per_author[handle] = per_author.get(handle, 0) + 1
        likes, reposts, replies = (int(post.get(key) or 0) for key in ("likeCount", "repostCount", "replyCount"))
        kept.append({"when": str(record.get("createdAt") or "")[:10], "handle": handle, "text": text,
                     "likes": likes, "reposts": reposts, "replies": replies,
                     "weight": likes + 2 * reposts + replies})
    return sorted(kept, key=lambda p: p["weight"], reverse=True)


def fetch_bluesky_posts(
    ticker: str,
    start_date: str,
    end_date: str,
    name: str | None = None,
    limit: int = 12,
    screen=None,
) -> tuple[str, str]:
    """The most engaged-with posts about ``ticker`` in the window: a block and its outcome."""
    label = ticker.upper()
    query = _query(ticker, name)
    if query is None:
        return (f"<Bluesky unavailable for {label}: no unambiguous cashtag or company name to "
                f"search; this is not an absence of discussion>", "unavailable")
    search, must_contain = query
    try:
        data = _search(search, start_date, end_date)
    except VendorUnavailableError as exc:
        logger.warning("Bluesky search for %s unavailable: %s", label, exc)
        return f"<Bluesky unavailable: {exc}; this is not an absence of discussion>", "unavailable"
    posts = _posts(data if isinstance(data, dict) else {}, must_contain)
    note = ""
    if screen and posts:
        keep, note = screen([p["text"][:1000] for p in posts])
        posts = [p for p, kept in zip(posts, keep, strict=True) if kept]
    total = data.get("hitsTotal") if isinstance(data, dict) else None
    head = (f"Bluesky posts matching {search} from {start_date} to {end_date}"
            + (f" ({total:,} matched in all)" if isinstance(total, int) else "")
            + ", most engaged-with first; ♥ likes, ↻ reposts, 💬 replies")
    if not posts:
        return f"{head}:\n<no readable Bluesky posts about {label} in this window>", "empty"
    lines = [f"[{p['when']} · @{p['handle']} · ♥{p['likes']} ↻{p['reposts']} 💬{p['replies']}] "
             f"{p['text'][:280]}{'…' if len(p['text']) > 280 else ''}" for p in posts[:limit]]
    return (f"{note}\n\n" if note else "") + f"{head}:\n" + "\n".join(lines), "ok"
