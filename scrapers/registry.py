"""Scraper dispatch and lifecycle management.

Manages shared httpx.AsyncClient for HTTP scrapers and BrowserManager
for Patchright scrapers. Call init_scrapers() from post_init,
close_scrapers() from post_shutdown.
"""

import logging

import httpx

from scrapers.base import BaseScraper
from scrapers.browser import BrowserScraper, BrowserManager
from scrapers.bestbuy import BestBuyScraper
from scrapers.woot import WootScraper
from scrapers.amazon import AmazonScraper
from scrapers.walmart import WalmartScraper
from scrapers.target import TargetScraper
from scrapers.ulta import UltaScraper
from scrapers.newegg import NeweggScraper
from scrapers.costco import CostcoScraper
from scrapers.samsclub import SamsClubScraper
from scrapers.microcenter import MicroCenterScraper

log = logging.getLogger(__name__)

_REGISTRY: dict[str, type] = {
    # Phase 1
    "bestbuy": BestBuyScraper,
    "woot": WootScraper,
    # Phase 2
    "amazon": AmazonScraper,
    "walmart": WalmartScraper,
    "target": TargetScraper,
    # Phase 3
    "ulta": UltaScraper,
    "newegg": NeweggScraper,
    "costco": CostcoScraper,
    "samsclub": SamsClubScraper,
    "microcenter": MicroCenterScraper,
}

_scrapers: dict[str, BaseScraper | BrowserScraper] = {}
_client: httpx.AsyncClient | None = None
_browser_manager: BrowserManager | None = None


async def init_scrapers(retailers_config: list[dict]) -> None:
    """Initialize all scrapers with shared resources. Call from post_init."""
    global _client, _browser_manager

    _client = httpx.AsyncClient(
        timeout=30.0,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        },
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
        follow_redirects=True,
    )

    for config in retailers_config:
        slug = config["slug"]
        cls = _REGISTRY.get(slug)
        if cls is None:
            continue

        if issubclass(cls, BrowserScraper):
            if _browser_manager is None:
                _browser_manager = await BrowserManager.create()
            _scrapers[slug] = cls(config, _browser_manager)
        else:
            _scrapers[slug] = cls(config, _client)

        log.info("Registered scraper: %s (%s)", slug, cls.__name__)

    log.info("Initialized %d scrapers", len(_scrapers))


def get_scraper(retailer_slug: str) -> BaseScraper | BrowserScraper:
    """Get scraper by retailer slug. Raises KeyError if not registered."""
    return _scrapers[retailer_slug]


def has_scraper(retailer_slug: str) -> bool:
    """Check if a scraper is registered for this retailer."""
    return retailer_slug in _scrapers


def get_all_slugs() -> list[str]:
    """Get list of all registered scraper slugs."""
    return list(_scrapers.keys())


async def close_scrapers() -> None:
    """Cleanup shared resources. Call from post_shutdown."""
    global _client, _browser_manager
    if _client:
        await _client.aclose()
        _client = None
    if _browser_manager:
        await _browser_manager.close()
        _browser_manager = None
    _scrapers.clear()
    log.info("Scrapers closed")
