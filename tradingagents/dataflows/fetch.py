"""HTTP and disk-cache helpers shared by SignalDesk's own vendors (fork-owned).

Every failure to get an answer is raised as ``VendorUnavailableError`` with the
source's name and never the request's URL, which can carry a key.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.errors import VendorUnavailableError
from tradingagents.dataflows.files import replace_file

logger = logging.getLogger(__name__)

# A generic client name: nothing about the person or their machine leaves with a request.
USER_AGENT = "research-console/1.0 (personal, non-commercial)"


def get_json(
    url: str,
    *,
    source: str,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = 15.0,
    auth: tuple[str, str] | None = None,
) -> Any:
    """The JSON a public endpoint answers with, or ``VendorUnavailableError``."""
    try:
        response = requests.get(
            url, params=params, timeout=timeout, auth=auth,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})},
        )
    except requests.RequestException as exc:
        raise VendorUnavailableError(f"{source} could not be reached ({type(exc).__name__})") from None
    if response.status_code == 429:
        raise VendorUnavailableError(f"{source} is rate limiting requests (HTTP 429)")
    if response.status_code >= 400:
        raise VendorUnavailableError(f"{source} answered HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError:
        raise VendorUnavailableError(f"{source} returned something other than JSON") from None


def cache_path(namespace: str, key: str) -> Path:
    digest = hashlib.sha1(key.encode()).hexdigest()[:20]
    return Path(get_config()["data_cache_dir"]) / namespace / f"{digest}.json"


def cached(namespace: str, key: str, ttl_seconds: float, load: Callable[[], Any]) -> Any:
    """``load()``'s JSON-serialisable answer, kept on disk for ``ttl_seconds``.

    A failed load is never cached; an unreadable or unwritable cache only costs
    the request again.
    """
    path = cache_path(namespace, key)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - saved["fetched"] <= ttl_seconds:
            return saved["value"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    value = load()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(path, lambda temp: Path(temp).write_text(
            json.dumps({"fetched": time.time(), "value": value}), encoding="utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        logger.debug("Could not cache %s/%s: %s", namespace, key, exc)
    return value
