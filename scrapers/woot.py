"""Woot Developer API scraper.

Woot (Amazon subsidiary) exposes deal feeds.
Endpoint: GET https://developer.woot.com/feed/{category}
Categories: Electronics, Computers, Home, Tools, Sport, Accessories, etc.
No API key required for feed endpoints.
"""

import logging
from urllib.parse import urlparse

from scrapers.base import BaseScraper

log = logging.getLogger(__name__)

# Woot feed categories to search
WOOT_CATEGORIES = [
    "Electronics", "Computers", "Home", "Tools", "Sport",
    "Accessories", "Shirt", "Sellout", "Wine",
]


class WootScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        product_id = item.get("product_id")
        url = item.get("url", "")

        # Try to find the product in Woot's feed
        api_base = self.config.get("api_config", {}).get(
            "base_url", "https://developer.woot.com/feed"
        )

        # Try scraping the product page directly if we have a URL
        if url:
            return await self._scrape_product_page(item, url)

        # Fall back to searching feeds
        for category in WOOT_CATEGORIES:
            feed_url = f"{api_base}/{category}"
            try:
                resp = await self.client.get(feed_url)
                resp.raise_for_status()
                offers = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else []

                for offer in offers:
                    items_list = offer.get("Items", [])
                    for woot_item in items_list:
                        offer_id = offer.get("Url", "").rstrip("/").split("/")[-1]
                        if product_id and offer_id == product_id:
                            return self._parse_woot_item(item, offer, woot_item)
            except Exception as e:
                log.debug("Woot feed %s error: %s", category, e)
                continue

        return {"item_id": item["id"], "error": "Product not found in Woot feeds"}

    async def _scrape_product_page(self, item: dict, url: str) -> dict:
        """Scrape Woot product page directly via HTTP."""
        resp = await self.client.get(url, follow_redirects=True)
        resp.raise_for_status()
        text = resp.text

        # Try to extract price from page HTML
        import re
        price_match = re.search(r'\$(\d+(?:\.\d{2})?)', text)
        if price_match:
            price = float(price_match.group(1))
            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": price,
                "sale_price": None,
                "in_stock": "sold out" not in text.lower(),
            }
        return {"item_id": item["id"], "error": "Could not extract price from Woot page"}

    def _parse_woot_item(self, item: dict, offer: dict, woot_item: dict) -> dict:
        """Parse a Woot feed item into our standard format."""
        attributes = woot_item.get("Attributes", [])
        price = None
        sale_price = None

        for attr in attributes:
            if attr.get("Key") == "List Price":
                try:
                    price = float(attr["Value"].replace("$", "").replace(",", ""))
                except (ValueError, KeyError):
                    pass
            elif attr.get("Key") == "Sale Price":
                try:
                    sale_price = float(attr["Value"].replace("$", "").replace(",", ""))
                except (ValueError, KeyError):
                    pass

        # Woot's sale price is the actual selling price
        actual_price = sale_price or price or 0.0

        return {
            "item_id": item["id"],
            "retailer_id": item.get("retailer_id"),
            "price": actual_price,
            "sale_price": sale_price if price and sale_price and sale_price < price else None,
            "in_stock": offer.get("SoldOut") is not True,
        }
