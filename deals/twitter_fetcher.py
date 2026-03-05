"""Twitter/X deal feed fetcher via AIsa API.

Uses openclaw's aisa-twitter-api skill to search deal accounts and
deal-related keywords. ~$0.0004 per query.

Monitored accounts: deal-focused Twitter accounts.
Search queries: deal/coupon keywords with retailer names.
"""

import json
import logging
import os
import re
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timezone

log = logging.getLogger(__name__)

AISA_API_KEY = os.environ.get("AISA_API_KEY", "")
AISA_BASE_URL = "https://api.aisa.one/apis/v1"

# Deal-focused Twitter accounts to monitor
DEAL_ACCOUNTS = [
    "waborose",       # Wario64 - game/tech deals
    "IGNDeals",       # IGN Deals
    "Slickdeals",     # Slickdeals official
    "DealsMaven",     # Deals Maven
    "techaborose",    # Tech deals
]

# Search queries for deals (rotated to stay under rate limits)
DEAL_QUERIES = [
    "deal OR deals price drop lowest price -is:retweet",
    "lightning deal OR flash sale OR clearance -is:retweet",
    "coupon code OR promo code free shipping -is:retweet",
]

# URL pattern to extract from tweet text
_URL_RE = re.compile(r'https?://\S+')

# Price pattern in tweet text
_PRICE_RE = re.compile(r'\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)')


def _aisa_request(endpoint: str, params: dict) -> dict | None:
    """Make a GET request to AIsa API. Returns parsed JSON or None."""
    if not AISA_API_KEY:
        log.debug("AISA_API_KEY not set, skipping Twitter fetch")
        return None

    query_string = urllib.parse.urlencode(
        {k: v for k, v in params.items() if v is not None}
    )
    url = f"{AISA_BASE_URL}{endpoint}?{query_string}"

    headers = {
        "Authorization": f"Bearer {AISA_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "OpenClaw-Shopping/1.0",
    }

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.HTTPError, urllib.error.URLError) as e:
        log.warning("AIsa API error: %s", e)
        return None
    except Exception as e:
        log.warning("Twitter fetch error: %s", e)
        return None


def _parse_tweets_to_entries(tweets: list[dict], source_label: str) -> list[dict]:
    """Convert raw tweet objects to deal feed entry format."""
    entries = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for tweet in tweets:
        text = tweet.get("text", "") or tweet.get("full_text", "")
        if not text:
            continue

        # Extract URLs from tweet
        urls = _URL_RE.findall(text)
        # Filter out twitter/x internal links
        urls = [u for u in urls if "twitter.com" not in u and "t.co" not in u and "x.com" not in u]

        # Extract price if present
        prices = [float(p.replace(",", "")) for p in _PRICE_RE.findall(text)]
        price = min(prices) if prices else None

        # Use first external URL or construct tweet URL
        tweet_id = tweet.get("id_str") or tweet.get("id", "")
        user = tweet.get("user", {})
        username = user.get("screen_name", "") if isinstance(user, dict) else ""

        entry_url = urls[0] if urls else f"https://x.com/{username}/status/{tweet_id}"

        # Truncate title to first 120 chars of tweet
        title = text[:120].replace("\n", " ").strip()
        if len(text) > 120:
            title += "..."

        entries.append({
            "title": title,
            "url": entry_url,
            "source": source_label,
            "price": price,
            "fetched_at": now,
            "extra_data": {
                "summary": text,
                "tweet_id": str(tweet_id),
                "username": username,
                "external_urls": urls,
            },
        })

    return entries


async def fetch_account_deals(username: str) -> list[dict]:
    """Fetch recent deal tweets from a specific account."""
    import asyncio

    result = await asyncio.to_thread(
        _aisa_request,
        "/twitter/user/user_last_tweet",
        {"userName": username},
    )
    if not result:
        return []

    # AIsa returns tweets in data.tweets or similar structure
    tweets = result.get("data", {}).get("tweets", [])
    if not tweets and isinstance(result.get("data"), list):
        tweets = result["data"]

    return _parse_tweets_to_entries(tweets, f"twitter/@{username}")


async def fetch_deal_search(query: str) -> list[dict]:
    """Search Twitter for deal-related tweets."""
    import asyncio

    result = await asyncio.to_thread(
        _aisa_request,
        "/twitter/tweet/advanced_search",
        {"query": query, "queryType": "Latest"},
    )
    if not result:
        return []

    tweets = result.get("data", {}).get("tweets", [])
    if not tweets and isinstance(result.get("data"), list):
        tweets = result["data"]

    return _parse_tweets_to_entries(tweets, "twitter/search")


async def fetch_all() -> list[dict]:
    """Fetch deals from all monitored accounts and search queries.

    Returns combined list of deal entries ready for dedup + classification.
    """
    if not AISA_API_KEY:
        log.info("AISA_API_KEY not set, skipping Twitter deal feed")
        return []

    all_entries = []

    # Fetch from deal accounts
    for username in DEAL_ACCOUNTS:
        try:
            entries = await fetch_account_deals(username)
            all_entries.extend(entries)
            log.debug("Fetched %d entries from @%s", len(entries), username)
        except Exception as e:
            log.warning("Failed to fetch @%s: %s", username, e)

    # Run one search query per cycle (rotate to spread cost)
    query_idx = datetime.now(timezone.utc).hour % len(DEAL_QUERIES)
    query = DEAL_QUERIES[query_idx]
    try:
        entries = await fetch_deal_search(query)
        all_entries.extend(entries)
        log.debug("Fetched %d entries from search: %s", len(entries), query[:40])
    except Exception as e:
        log.warning("Deal search failed: %s", e)

    log.info("Twitter feed: %d total entries from %d accounts + search",
             len(all_entries), len(DEAL_ACCOUNTS))
    return all_entries
