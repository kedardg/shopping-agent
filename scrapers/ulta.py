"""Ulta Beauty scraper — httpx + BeautifulSoup.

Strategy:
1. Fetch product page HTML
2. Parse JSON-LD schema.org Product data (most reliable)
3. Fall back to BeautifulSoup CSS selectors for price extraction
"""

import json
import logging
import re

from bs4 import BeautifulSoup

from scrapers.base import BaseScraper

log = logging.getLogger(__name__)


class UltaScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url", "")
        if not url:
            return {"item_id": item["id"], "error": "No URL"}

        resp = await self.client.get(url)
        resp.raise_for_status()
        html = resp.text

        # Strategy 1: JSON-LD
        result = self._parse_jsonld(html, item)
        if result and not result.get("error"):
            return result

        # Strategy 2: BeautifulSoup selectors
        result = self._parse_html(html, item)
        if result and not result.get("error"):
            return result

        return {"item_id": item["id"], "error": "Could not extract price from Ulta page"}

    def _parse_jsonld(self, html: str, item: dict) -> dict | None:
        """Extract price from JSON-LD Product schema."""
        try:
            soup = BeautifulSoup(html, "lxml")
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    data = json.loads(script.string or "")
                except (json.JSONDecodeError, TypeError):
                    continue

                # Handle both single object and list of objects
                items = data if isinstance(data, list) else [data]
                for obj in items:
                    if obj.get("@type") != "Product":
                        continue
                    offers = obj.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}

                    price = offers.get("price")
                    if price is not None:
                        price = float(price)
                        availability = offers.get("availability", "")
                        in_stock = "InStock" in availability or "instock" in availability.lower()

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
            log.debug("JSON-LD parse error for Ulta: %s", e)
        return None

    def _parse_html(self, html: str, item: dict) -> dict | None:
        """Fall back to CSS selectors."""
        try:
            soup = BeautifulSoup(html, "lxml")

            # Ulta price selectors
            price_el = (
                soup.select_one(".ProductPricing span.sr-only")
                or soup.select_one("[data-test='product-price']")
                or soup.select_one(".ProductHero__price")
                or soup.select_one(".product-detail-price")
            )

            if not price_el:
                return None

            price_text = price_el.get_text(strip=True)
            price_match = re.search(r'\$?([\d,]+\.?\d*)', price_text)
            if not price_match:
                return None

            price = float(price_match.group(1).replace(",", ""))

            # Check for sale price
            sale_el = soup.select_one(".ProductPricing__sale, [data-test='sale-price']")
            sale_price = None
            if sale_el:
                sale_match = re.search(r'\$?([\d,]+\.?\d*)', sale_el.get_text(strip=True))
                if sale_match:
                    sale_price = float(sale_match.group(1).replace(",", ""))
                    # If sale is lower, swap: price = regular, sale_price = current
                    if sale_price < price:
                        price, sale_price = sale_price, None

            # Product name
            name_el = soup.select_one("h1.ProductMainSection__productName, h1[data-test='product-title']")
            name = name_el.get_text(strip=True) if name_el else item.get("name", "")

            # Stock status
            oos_el = soup.select_one("[data-test='out-of-stock'], .ProductHero__outOfStock")
            in_stock = oos_el is None

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": price,
                "sale_price": sale_price,
                "in_stock": in_stock,
                "name": name,
            }
        except Exception as e:
            log.debug("HTML parse error for Ulta: %s", e)
            return None
