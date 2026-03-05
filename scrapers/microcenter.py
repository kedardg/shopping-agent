"""Micro Center scraper -- httpx + JSON-LD + BeautifulSoup.

Micro Center URLs: microcenter.com/product/{productID}/{slug}
Product ID regex: /product/(\\d+)

Strategy:
1. Fetch product page via httpx
2. Parse JSON-LD schema.org Product data (comprehensive on Micro Center)
3. Fall back to BeautifulSoup CSS selectors
"""

import json
import logging
import re

from bs4 import BeautifulSoup

from scrapers.base import BaseScraper, extract_schema_org_price

log = logging.getLogger(__name__)


class MicroCenterScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url", "")
        product_id = item.get("product_id")

        if not url and product_id:
            url = f"https://www.microcenter.com/product/{product_id}/"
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

        # Strategy 1: extruct schema.org (handles JSON-LD, Microdata, RDFa)
        result = extract_schema_org_price(html, item)
        if result:
            return result

        # Strategy 2: JSON-LD manual parse
        result = self._parse_jsonld(html, item)
        if result:
            return result

        # Strategy 3: BeautifulSoup CSS selectors
        result = self._parse_html(html, item)
        if result:
            return result

        return {"item_id": item["id"], "error": "Could not extract price from Micro Center page"}

    def _parse_jsonld(self, html: str, item: dict) -> dict | None:
        """Extract price from JSON-LD script tags."""
        try:
            soup = BeautifulSoup(html, "lxml")
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    data = json.loads(script.string or "")
                except (json.JSONDecodeError, TypeError):
                    continue

                items = data if isinstance(data, list) else [data]
                for obj in items:
                    if obj.get("@type") != "Product":
                        continue
                    offers = obj.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}

                    price = offers.get("price") or offers.get("lowPrice")
                    if price is None:
                        continue

                    price = float(str(price).replace(",", "").replace("$", ""))
                    availability = offers.get("availability", "")
                    in_stock = "InStock" in str(availability)
                    name = obj.get("name") or item.get("name", "")

                    return {
                        "item_id": item["id"],
                        "retailer_id": item.get("retailer_id"),
                        "price": price,
                        "sale_price": None,
                        "in_stock": in_stock,
                        "name": name,
                    }
        except Exception as e:
            log.debug("JSON-LD parse error for Micro Center: %s", e)
        return None

    def _parse_html(self, html: str, item: dict) -> dict | None:
        """Fall back to Micro Center-specific CSS selectors."""
        try:
            soup = BeautifulSoup(html, "lxml")

            # Micro Center price selectors
            price_el = (
                soup.select_one("#pricing .price span")
                or soup.select_one("[itemprop='price']")
                or soup.select_one(".product-price .price")
                or soup.select_one("#finalPrice")
            )

            if not price_el:
                return None

            # Get price from content attribute first (more reliable), then text
            price_text = price_el.get("content") or price_el.get_text(strip=True)
            price_match = re.search(r'\$?([\d,]+\.?\d*)', str(price_text))
            if not price_match:
                return None

            price = float(price_match.group(1).replace(",", ""))

            # Product name
            name_el = soup.select_one("h1[data-name], h1.product-title, span[data-name]")
            name = name_el.get_text(strip=True) if name_el else item.get("name", "")

            # Stock status -- Micro Center shows per-store availability
            oos_el = soup.select_one(".oos-message, .out-of-stock, .inventory-out")
            in_stock = oos_el is None

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": price,
                "sale_price": None,
                "in_stock": in_stock,
                "name": name,
            }
        except Exception as e:
            log.debug("HTML parse error for Micro Center: %s", e)
            return None
