"""Target scraper with Redsky API + TGT_DATA HTML fallback.

Strategy:
1. Try Redsky aggregations API (may require valid API key)
2. Fall back to HTML page and extract __TGT_DATA__ JSON
3. Return error if both fail
"""

import json
import logging
import os
import re

from scrapers.base import BaseScraper

log = logging.getLogger(__name__)

REDSKY_KEY = os.environ.get(
    "TARGET_REDSKY_KEY", "9f36aeafbe60771e321a7cc95a78140772ab3e96"
)

_TGT_DATA_RE = re.compile(
    r'<script[^>]*>.*?__TGT_DATA__\s*=\s*(\{.*?\})\s*;?\s*</script>',
    re.DOTALL,
)


class TargetScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        tcin = item.get("product_id")
        url = item.get("url", "")

        if not tcin:
            # Try to extract TCIN from URL
            tcin = self.extract_product_id(url) if url else None
        if not tcin:
            return {"item_id": item["id"], "error": "No TCIN/product_id"}

        # Strategy 1: Redsky API
        result = await self._try_redsky(tcin, item)
        if result and not result.get("error"):
            return result

        # Strategy 2: HTML page scrape
        if url:
            result = await self._try_html(url, item)
            if result and not result.get("error"):
                return result

        return {"item_id": item["id"], "error": "Both Redsky and HTML extraction failed"}

    async def _try_redsky(self, tcin: str, item: dict) -> dict | None:
        """Try Target's Redsky API."""
        api_base = self.config.get("api_config", {}).get(
            "base_url", "https://redsky.target.com/redsky_aggregations/v1"
        )
        url = f"{api_base}/web/pdp_client_v1"
        params = {
            "key": REDSKY_KEY,
            "tcin": tcin,
            "pricing_store_id": "3991",  # Default store
        }

        try:
            resp = await self.client.get(url, params=params)
            if resp.status_code in (403, 404, 401):
                log.debug("Redsky API returned %d for TCIN %s", resp.status_code, tcin)
                return None
            resp.raise_for_status()

            data = resp.json()
            product = data.get("data", {}).get("product", {})
            price_data = product.get("price", {})

            current = price_data.get("current_retail") or price_data.get("formatted_current_price")
            reg = price_data.get("reg_retail")

            if current is None:
                return None

            price = self._to_float(current)
            reg_price = self._to_float(reg) if reg else None

            name = product.get("item", {}).get("product_description", {}).get("title", "")

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": price,
                "sale_price": price if reg_price and reg_price > price else None,
                "in_stock": product.get("fulfillment", {}).get("is_out_of_stock_in_all_store_locations") is not True,
                "name": name or item.get("name", ""),
            }
        except Exception as e:
            log.debug("Redsky API error: %s", e)
            return None

    async def _try_html(self, url: str, item: dict) -> dict | None:
        """Fall back to HTML page and extract __TGT_DATA__."""
        try:
            resp = await self.client.get(url)
            resp.raise_for_status()

            match = _TGT_DATA_RE.search(resp.text)
            if not match:
                # Simpler fallback: find price in meta tags or JSON-LD
                return self._parse_meta_price(resp.text, item)

            data = json.loads(match.group(1))
            # Navigate TGT_DATA structure
            queries = data.get("__PRELOADED_QUERIES__", {})
            for key, value in queries.items():
                if "product" in str(key).lower():
                    product = value.get("data", {}).get("product", {})
                    if product:
                        price_data = product.get("price", {})
                        current = price_data.get("current_retail")
                        if current:
                            return {
                                "item_id": item["id"],
                                "retailer_id": item.get("retailer_id"),
                                "price": float(current),
                                "sale_price": None,
                                "in_stock": True,
                                "name": item.get("name", ""),
                            }
            return None
        except Exception as e:
            log.debug("HTML extraction error: %s", e)
            return None

    def _parse_meta_price(self, html: str, item: dict) -> dict | None:
        """Last resort: extract price from meta tags or JSON-LD."""
        price_match = re.search(r'"price"\s*:\s*"?([\d.]+)"?', html)
        if price_match:
            try:
                return {
                    "item_id": item["id"],
                    "retailer_id": item.get("retailer_id"),
                    "price": float(price_match.group(1)),
                    "sale_price": None,
                    "in_stock": True,
                }
            except ValueError:
                pass
        return None

    async def search(self, query: str, search_type: str = "name") -> list[dict]:
        """Search Target via Redsky product search API."""
        api_base = self.config.get("api_config", {}).get(
            "base_url", "https://redsky.target.com/redsky_aggregations/v1"
        )
        url = f"{api_base}/web/plp_search_v2"
        params = {
            "key": REDSKY_KEY,
            "keyword": query,
            "count": 5,
            "offset": 0,
            "default_purchasability_filter": "true",
            "pricing_store_id": "3991",
        }

        try:
            resp = await self.client.get(url, params=params)
            if resp.status_code in (403, 404, 401):
                log.debug("Target search returned %d", resp.status_code)
                return []
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            log.warning("Target search failed: %s", e)
            return []

        results = []
        search_data = data.get("data", {}).get("search", {})
        for product in search_data.get("products", []):
            item_data = product.get("item", {})
            price_data = product.get("price", {})

            current = price_data.get("current_retail") or price_data.get("formatted_current_price")
            if current is None:
                continue

            tcin = item_data.get("tcin", "")
            title = item_data.get("product_description", {}).get("title", "")

            results.append({
                "name": title,
                "url": f"https://www.target.com/p/-/A-{tcin}" if tcin else "",
                "price": self._to_float(current),
                "sale_price": None,
                "product_id": tcin,
                "upc": item_data.get("primary_barcode"),
                "in_stock": product.get("fulfillment", {}).get("is_out_of_stock_in_all_store_locations") is not True,
            })

        return results

    @staticmethod
    def _to_float(val) -> float:
        """Convert price value (string or number) to float."""
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str):
            return float(val.replace("$", "").replace(",", ""))
        return 0.0
