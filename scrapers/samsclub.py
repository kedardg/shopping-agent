"""Sam's Club scraper — httpx + __NEXT_DATA__ JSON extraction.

Sam's Club URLs: samsclub.com/p/product-name/productID
Product ID regex from config: /p/[^/]+/(\\d+)

Sam's Club (owned by Walmart) uses the same Next.js __NEXT_DATA__ pattern,
so we follow the Walmart scraper approach with Sam's Club-specific JSON paths.
"""

import json
import logging
import re

from scrapers.base import BaseScraper, extract_schema_org_price

log = logging.getLogger(__name__)

_NEXT_DATA_RE = re.compile(
    r'<script\s+id="__NEXT_DATA__"\s+type="application/json">(.*?)</script>',
    re.DOTALL,
)


class SamsClubScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url", "")
        product_id = item.get("product_id")

        if not url and product_id:
            url = f"https://www.samsclub.com/p/-/{product_id}"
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
        html = resp.text

        # Strategy 1: __NEXT_DATA__ extraction (same as Walmart)
        result = self._parse_next_data(html, item)
        if result:
            return result

        # Strategy 2: extruct schema.org fallback
        result = extract_schema_org_price(html, item)
        if result:
            return result

        # Strategy 3: regex price fallback
        return self._parse_html_fallback(html, item)

    def _parse_next_data(self, html: str, item: dict) -> dict | None:
        """Extract pricing from __NEXT_DATA__ JSON."""
        match = _NEXT_DATA_RE.search(html)
        if not match:
            return None

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None

        try:
            props = data.get("props", {}).get("pageProps", {})
            initial_data = props.get("initialData", {}).get("data", {})

            # Sam's Club uses slightly different paths than Walmart
            product = initial_data.get("product", {}) or initial_data.get("item", {})

            # Try multiple price paths
            price = None
            sale_price = None

            # Path 1: priceInfo (Walmart-style)
            price_info = product.get("priceInfo", {})
            if price_info:
                current = price_info.get("currentPrice", {})
                was = price_info.get("wasPrice", {})
                price = current.get("price")
                was_price = was.get("price") if was else None
                if was_price and price and float(was_price) > float(price):
                    sale_price = float(was_price)

            # Path 2: pricing object
            if price is None:
                pricing = product.get("pricing", {})
                price = pricing.get("finalPrice") or pricing.get("price")
                list_price = pricing.get("listPrice")
                if list_price and price and float(list_price) > float(price):
                    sale_price = float(list_price)

            # Path 3: offers array
            if price is None:
                offers = product.get("offers", [])
                if offers:
                    price = offers[0].get("price")

            if price is None:
                return None

            name = product.get("name") or product.get("title") or item.get("name", "")
            availability = product.get("availabilityStatus", "") or product.get("status", "")
            in_stock = availability.upper() in ("IN_STOCK", "AVAILABLE", "")

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": float(price),
                "sale_price": sale_price,
                "in_stock": in_stock,
                "name": name,
            }
        except (KeyError, TypeError, ValueError) as e:
            log.debug("__NEXT_DATA__ parse failed for Sam's Club: %s", e)
            return None

    def _parse_html_fallback(self, html: str, item: dict) -> dict:
        """Fallback: extract price via regex from HTML."""
        price_match = re.search(
            r'(?:finalPrice|currentPrice|price)"?\s*:\s*"?\$?([\d,]+\.?\d*)', html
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

        return {"item_id": item["id"], "error": "Could not extract price from Sam's Club page"}
