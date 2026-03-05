"""Rakuten cashback rate scraper -- httpx + HTML parsing.

Fetches rakuten.com store pages to get current cashback percentages.
"""

import logging
import re

import httpx

from lib import db

log = logging.getLogger(__name__)

RAKUTEN_STORE_URL = "https://www.rakuten.com/{slug}"

# Map retailer names to Rakuten store slugs
_RAKUTEN_SLUGS: dict[str, str] = {
    "Amazon": "amazon.com",
    "Best Buy": "bestbuy.com",
    "Walmart": "walmart.com",
    "Target": "target.com",
    "Ulta": "ulta.com",
    "Newegg": "newegg.com",
    "Sam's Club": "samsclub.com",
    "Micro Center": "microcenter.com",
}

_RATE_RE = re.compile(r"Up\s+to\s+([\d.]+)%\s+Cash\s+Back", re.IGNORECASE)
_RATE_SIMPLE_RE = re.compile(r"([\d.]+)%\s+Cash\s+Back", re.IGNORECASE)


async def scrape_retailer_rate(
    retailer_name: str, client: httpx.AsyncClient
) -> dict | None:
    """Scrape Rakuten cashback rate for a single retailer.

    Returns {"source": "Rakuten", "rate_pct": float} or None.
    """
    slug = _RAKUTEN_SLUGS.get(retailer_name)
    if not slug:
        return None

    url = RAKUTEN_STORE_URL.format(slug=slug)
    try:
        resp = await client.get(url, follow_redirects=True)
        if resp.status_code == 404:
            log.debug("Rakuten store not found for %s", retailer_name)
            return None
        resp.raise_for_status()

        html = resp.text
        # Try "Up to X% Cash Back" first, then simpler "X% Cash Back"
        match = _RATE_RE.search(html) or _RATE_SIMPLE_RE.search(html)
        if match:
            rate = float(match.group(1))
            return {"source": "Rakuten", "rate_pct": rate}

        # Try JSON-LD or meta tags as fallback
        json_match = re.search(r'"cashback_percent"\s*:\s*([\d.]+)', html)
        if json_match:
            rate = float(json_match.group(1))
            return {"source": "Rakuten", "rate_pct": rate}

        log.debug("No Rakuten rate found for %s", retailer_name)
        return None

    except Exception as e:
        log.warning("Rakuten scrape failed for %s: %s", retailer_name, e)
        return None


async def refresh_all_rates(
    retailer_names: list[str], client: httpx.AsyncClient
) -> int:
    """Scrape Rakuten rates for all retailers and persist to DB.

    Returns number of rates upserted.
    """
    total = 0
    for name in retailer_names:
        result = await scrape_retailer_rate(name, client)
        if result:
            await db.upsert_cashback_rate(
                name, result["source"], result["rate_pct"], "cashback"
            )
            total += 1
    log.info("Refreshed %d Rakuten rates", total)
    return total
