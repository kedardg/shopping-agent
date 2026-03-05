"""Best Buy Developer API scraper.

API docs: https://bestbuyapis.github.io/api-reference/
Endpoint: GET /v1/products/{sku}.json?apiKey=KEY
Rate limit: 5 req/sec (per config).
"""

import logging
import os

from scrapers.base import BaseScraper

log = logging.getLogger(__name__)

API_KEY = os.environ.get("BESTBUY_API_KEY", "")


class BestBuyScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        sku = item.get("product_id")
        if not sku:
            return {"item_id": item["id"], "error": "No SKU/product_id"}

        api_base = self.config.get("api_config", {}).get(
            "base_url", "https://api.bestbuy.com/v1"
        )
        url = f"{api_base}/products/{sku}.json"
        params = {
            "apiKey": API_KEY,
            "show": "sku,name,salePrice,regularPrice,onSale,inStoreAvailability,onlineAvailabilityText",
            "format": "json",
        }

        resp = await self.client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()

        price = data.get("regularPrice")
        sale_price = data.get("salePrice") if data.get("onSale") else None
        in_stock = "available" in (data.get("onlineAvailabilityText", "").lower())

        return {
            "item_id": item["id"],
            "retailer_id": item.get("retailer_id"),
            "price": float(price) if price is not None else 0.0,
            "sale_price": float(sale_price) if sale_price is not None else None,
            "in_stock": in_stock,
            "name": data.get("name", item.get("name", "")),
        }
