"""Async RSS feed fetcher with ETag/If-Modified-Since caching.

feedparser is synchronous -- always use asyncio.to_thread().
Never pass a URL to feedparser.parse() directly (it uses blocking urllib).
Fetch with httpx async first, then parse the bytes.
"""

import asyncio
import logging
import os
from datetime import datetime, timezone

import feedparser
import httpx

from lib.file_utils import load_json

log = logging.getLogger(__name__)

# Conditional GET caches (in-memory, reset on restart)
_etags: dict[str, str] = {}
_last_modified: dict[str, str] = {}

# Shared client (initialized lazily)
_client: httpx.AsyncClient | None = None

# Feeds config (loaded lazily)
_feeds_config: dict | None = None


def _get_feeds_config() -> dict:
    global _feeds_config
    if _feeds_config is None:
        config_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "config", "feeds.json"
        )
        _feeds_config = load_json(config_path, default={})
    return _feeds_config


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=30.0,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (compatible; OpenClaw-Shopping/1.0; "
                    "+https://github.com/openclaw)"
                ),
            },
            follow_redirects=True,
        )
    return _client


async def close_client() -> None:
    """Close the shared HTTP client. Call from post_shutdown."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def fetch(feed_name: str) -> list[dict]:
    """Fetch and parse an RSS feed by config name.

    Uses ETag/If-Modified-Since for conditional GET.
    Returns list of normalized entry dicts.
    """
    config = _get_feeds_config()
    feed_config = config.get(feed_name)
    if not feed_config:
        log.warning("Unknown feed: %s", feed_name)
        return []

    url = feed_config["url"]
    category = feed_config.get("category", feed_name)
    client = await _get_client()

    # Build conditional GET headers
    headers = {}
    if feed_name in _etags:
        headers["If-None-Match"] = _etags[feed_name]
    if feed_name in _last_modified:
        headers["If-Modified-Since"] = _last_modified[feed_name]

    try:
        response = await client.get(url, headers=headers)

        if response.status_code == 304:
            log.debug("Feed %s unchanged (304)", feed_name)
            return []

        response.raise_for_status()

        # Cache conditional GET tokens
        etag = response.headers.get("ETag")
        if etag:
            _etags[feed_name] = etag
        lm = response.headers.get("Last-Modified")
        if lm:
            _last_modified[feed_name] = lm

        # Parse in thread pool (feedparser is synchronous/CPU-bound)
        feed = await asyncio.to_thread(feedparser.parse, response.content)

        entries = [_extract_entry(e, category) for e in feed.entries]
        log.info("Fetched %d entries from %s", len(entries), feed_name)
        return entries

    except httpx.HTTPStatusError as e:
        log.error("HTTP error fetching %s: %s", feed_name, e)
        return []
    except Exception as e:
        log.error("Error fetching %s: %s", feed_name, e)
        return []


def _extract_entry(entry, source: str) -> dict:
    """Normalize a feedparser entry into our standard dict."""
    # Get the best link
    link = entry.get("link", "")

    # Parse published date
    published = entry.get("published_parsed") or entry.get("updated_parsed")
    posted_at = None
    if published:
        try:
            from time import mktime
            posted_at = datetime.fromtimestamp(mktime(published), tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        except (ValueError, OverflowError):
            pass

    return {
        "source": source,
        "title": entry.get("title", "").strip(),
        "url": link.strip(),
        "posted_at": posted_at,
        "extra_data": {
            "author": entry.get("author"),
            "summary": (entry.get("summary", "") or "")[:500],
        },
    }
