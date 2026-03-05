"""Abstract base scraper for Patchright-based retailers.

Used by: Amazon, Newegg.
These don't need an httpx client — they use Patchright browser contexts.
"""

import logging
import re
from abc import ABC, abstractmethod

log = logging.getLogger(__name__)


class BrowserManager:
    """Singleton managing a single Patchright browser instance.

    Vends fresh browser contexts per scrape to prevent memory accumulation.
    """

    def __init__(self, browser, playwright):
        self._browser = browser
        self._playwright = playwright

    @classmethod
    async def create(cls):
        from patchright.async_api import async_playwright

        pw = await async_playwright().start()
        browser = await pw.chromium.launch(headless=True)
        return cls(browser, pw)

    async def new_context(self):
        """Create a fresh browser context with anti-fingerprint defaults."""
        return await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )

    async def close(self):
        await self._browser.close()
        await self._playwright.stop()


class BrowserScraper(ABC):
    """Patchright-based scraper base. Receives a shared BrowserManager."""

    def __init__(self, retailer_config: dict, browser_manager: BrowserManager):
        self.config = retailer_config
        self.browser_manager = browser_manager
        self.slug = retailer_config["slug"]
        self.name = retailer_config["name"]

    @abstractmethod
    async def fetch_price(self, item: dict) -> dict:
        """Fetch current price for an item.

        Returns:
            {"item_id": int, "price": float, "in_stock": bool, "sale_price": float|None}
            or {"item_id": int, "error": str} on failure.
        """
        ...

    async def fetch_price_safe(self, item: dict) -> dict:
        """Wrapper that guarantees no exception escapes (superstep safety)."""
        try:
            return await self.fetch_price(item)
        except Exception as e:
            log.error("Browser scraper error for %s [%s]: %s", item.get("name", "?"), self.slug, e)
            return {"item_id": item["id"], "error": str(e)}

    def extract_product_id(self, url: str) -> str | None:
        """Extract retailer-specific product ID from URL using config regex."""
        regex = self.config.get("product_id_regex")
        if not regex:
            return None
        match = re.search(regex, url)
        return match.group(1) if match else None
