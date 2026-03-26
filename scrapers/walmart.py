"""Walmart scraper via __NEXT_DATA__ JSON extraction.

Walmart renders product data in a __NEXT_DATA__ script tag.
We fetch the page via httpx and parse the embedded JSON.
"""

import json
import logging
import re
from urllib.parse import quote_plus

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
            upc = product.get("upc") or product.get("gtin13")

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": float(price),
                "sale_price": float(was_price) if was_price and float(was_price) > float(price) else None,
                "in_stock": in_stock,
                "name": name,
                "upc": upc,
            }
        except (KeyError, TypeError, ValueError) as e:
            log.debug("__NEXT_DATA__ parse failed: %s", e)
            return None

    async def search(self, query: str, search_type: str = "name") -> list[dict]:
        """Search Walmart via search page + __NEXT_DATA__ extraction."""
        search_url = f"https://www.walmart.com/search?q={quote_plus(query)}"

        try:
            resp = await self.client.get(
                search_url,
                headers={
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            resp.raise_for_status()
        except Exception as e:
            log.warning("Walmart search failed: %s", e)
            return []

        match = _NEXT_DATA_RE.search(resp.text)
        if not match:
            return []

        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []

        results = []
        try:
            props = data.get("props", {}).get("pageProps", {})
            initial_data = props.get("initialData", {}).get("searchResult", {})
            items = initial_data.get("itemStacks", [{}])
            # Walmart nests search results in itemStacks
            for stack in items:
                for product in stack.get("items", [])[:5]:
                    price_info = product.get("priceInfo", {})
                    current = price_info.get("currentPrice", {})
                    price = current.get("price")
                    if price is None:
                        continue

                    product_id = product.get("usItemId", "")
                    canonical_url = product.get("canonicalUrl", "")
                    url = f"https://www.walmart.com{canonical_url}" if canonical_url else ""

                    results.append({
                        "name": product.get("name", ""),
                        "url": url,
                        "price": float(price),
                        "sale_price": None,
                        "product_id": product_id,
                        "upc": product.get("upc"),
                        "in_stock": product.get("availabilityStatusV2", {}).get("value", "") == "IN_STOCK",
                    })
                if results:
                    break  # Only use first stack with results
        except (KeyError, TypeError, ValueError) as e:
            log.debug("Walmart search parse failed: %s", e)

        return results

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
