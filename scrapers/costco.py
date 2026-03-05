"""Costco scraper — httpx + extruct/BeautifulSoup.

Costco URLs: costco.com/product-name.productID.html
Product ID regex from config: \\\\.(\\d+)\\\\.html

Strategy:
1. Fetch product page via httpx
2. Try extruct schema.org Product extraction (JSON-LD)
3. Fall back to BeautifulSoup CSS selectors
"""

import json
import logging
import re

from bs4 import BeautifulSoup

from scrapers.base import BaseScraper, extract_schema_org_price

log = logging.getLogger(__name__)


class CostcoScraper(BaseScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url", "")
        product_id = item.get("product_id")

        if not url and product_id:
            url = f"https://www.costco.com/.product.{product_id}.html"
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

        # Strategy 1: extruct schema.org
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

        return {"item_id": item["id"], "error": "Could not extract price from Costco page"}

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
            log.debug("JSON-LD parse error for Costco: %s", e)
        return None

    def _parse_html(self, html: str, item: dict) -> dict | None:
        """Fall back to Costco-specific CSS selectors."""
        try:
            soup = BeautifulSoup(html, "lxml")

            # Costco price selectors
            price_el = (
                soup.select_one("[automation-id='productPriceOutput']")
                or soup.select_one(".price-wrapper .value, .your-price .value")
                or soup.select_one("#pull-right-price span")
                or soup.select_one(".pricing .price")
            )

            if not price_el:
                return None

            price_text = price_el.get_text(strip=True)
            price_match = re.search(r'\$?([\d,]+\.?\d*)', price_text)
            if not price_match:
                return None

            price = float(price_match.group(1).replace(",", ""))

            # Product name
            name_el = soup.select_one("h1[automation-id='productName'], h1.product-title")
            name = name_el.get_text(strip=True) if name_el else item.get("name", "")

            # Stock status
            oos_el = soup.select_one(
                "[automation-id='outOfStockMessage'], .out-of-stock-msg"
            )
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
            log.debug("HTML parse error for Costco: %s", e)
            return None
