"""Walmart scraper via __NEXT_DATA__ JSON extraction.

Walmart renders product data in a __NEXT_DATA__ script tag.
We fetch the page via httpx and parse the embedded JSON.
"""

import json
import logging
import re

from scrapers.base import BaseScraper

log = logging.getLogger(__name__)

_NEXT_DATA_RE = re.compile(
    r'<script\s+id="__NEXT_DATA__"\s+type="application/json">(.*?)</script>',
    re.DOTALL,
)


class WalmartScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url")
        product_id = item.get("product_id")

        if not url and product_id:
            url = f"https://www.walmart.com/ip/{product_id}"
        if not url:
            return {"item_id": item["id"], "error": "No URL or product ID"}

        resp = await self.client.get(
            url,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        resp.raise_for_status()

        # Try __NEXT_DATA__ extraction
        result = self._parse_next_data(resp.text, item)
        if result:
            return result

        # Fallback: regex price extraction from HTML
        return self._parse_html_fallback(resp.text, item)

    def _parse_next_data(self, html: str, item: dict) -> dict | None:
        """Extract pricing from __NEXT_DATA__ JSON."""
        match = _NEXT_DATA_RE.search(html)
        if not match:
            return None

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None

        # Navigate the nested structure to find product data
        try:
            props = data.get("props", {}).get("pageProps", {})
            initial_data = props.get("initialData", {}).get("data", {})
            product = initial_data.get("product", {})

            price_map = product.get("priceInfo", {})
            current = price_map.get("currentPrice", {})
            was = price_map.get("wasPrice", {})

            price = current.get("price")
            was_price = was.get("price") if was else None

            if price is None:
                # Try alternative path
                offers = product.get("offers", [])
                if offers:
                    price = offers[0].get("price")

            if price is None:
                return None

            name = product.get("name", item.get("name", ""))
            in_stock = product.get("availabilityStatus", "").upper() == "IN_STOCK"

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": float(price),
                "sale_price": float(was_price) if was_price and float(was_price) > float(price) else None,
                "in_stock": in_stock,
                "name": name,
            }
        except (KeyError, TypeError, ValueError) as e:
            log.debug("__NEXT_DATA__ parse failed: %s", e)
            return None

    def _parse_html_fallback(self, html: str, item: dict) -> dict:
        """Fallback: extract price via regex from HTML."""
        # Look for price patterns in the page
        price_match = re.search(
            r'(?:currentPrice|price)"?\s*:\s*"?\$?([\d,]+\.?\d*)', html
        )
        if price_match:
            try:
                price = float(price_match.group(1).replace(",", ""))
                return {
                    "item_id": item["id"],
                    "retailer_id": item.get("retailer_id"),
                    "price": price,
                    "sale_price": None,
                    "in_stock": "out of stock" not in html.lower(),
                }
            except ValueError:
                pass

        return {"item_id": item["id"], "error": "Could not extract price from Walmart page"}
