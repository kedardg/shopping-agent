"""Abstract base scraper for HTTP-only retailers.

Used by: Best Buy, Woot, Walmart, Target, Ulta.
Browser-based scrapers (Amazon, Newegg) use BrowserScraper instead.
"""

import logging
import re
from abc import ABC, abstractmethod

import httpx

log = logging.getLogger(__name__)


class BaseScraper(ABC):
    """HTTP-only scraper base. Receives a shared httpx.AsyncClient."""

    def __init__(self, retailer_config: dict, client: httpx.AsyncClient):
        self.config = retailer_config
        self.client = client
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
        """Wrapper that guarantees no exception escapes (superstep safety).

        LangGraph Send fan-out uses superstep semantics: if ANY branch raises,
        ALL results are lost. Scrapers MUST NOT raise exceptions.
        """
        try:
            return await self.fetch_price(item)
        except Exception as e:
            log.error("Scraper error for %s [%s]: %s", item.get("name", "?"), self.slug, e)
            return {"item_id": item["id"], "error": str(e)}

    def extract_product_id(self, url: str) -> str | None:
        """Extract retailer-specific product ID from URL using config regex."""
        regex = self.config.get("product_id_regex")
        if not regex:
            return None
        match = re.search(regex, url)
        return match.group(1) if match else None
