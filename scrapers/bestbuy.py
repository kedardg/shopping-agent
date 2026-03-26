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

    async def search(self, query: str, search_type: str = "name") -> list[dict]:
        """Search Best Buy by UPC or product name via the Products API.

        API: /v1/products(upc={upc})?apiKey=KEY or /v1/products(search={name})?apiKey=KEY
        """
        if not API_KEY:
            return []

        api_base = self.config.get("api_config", {}).get(
            "base_url", "https://api.bestbuy.com/v1"
        )

        if search_type == "upc":
            filter_str = f"(upc={query})"
        else:
            filter_str = f"(search={query})"

        url = f"{api_base}/products{filter_str}"
        params = {
            "apiKey": API_KEY,
            "show": "sku,name,salePrice,regularPrice,onSale,upc,url,onlineAvailabilityText",
            "format": "json",
            "pageSize": 5,
        }

        try:
            resp = await self.client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            log.warning("Best Buy search failed: %s", e)
            return []

        results = []
        for product in data.get("products", []):
            price = product.get("regularPrice")
            if price is None:
                continue
            sale = product.get("salePrice") if product.get("onSale") else None
            in_stock = "available" in (product.get("onlineAvailabilityText", "").lower())
            sku = str(product.get("sku", ""))
            results.append({
                "name": product.get("name", ""),
                "url": product.get("url", f"https://www.bestbuy.com/site/{sku}.p?skuId={sku}"),
                "price": float(price),
                "sale_price": float(sale) if sale else None,
                "product_id": sku,
                "upc": product.get("upc"),
                "in_stock": in_stock,
            })

        return results
