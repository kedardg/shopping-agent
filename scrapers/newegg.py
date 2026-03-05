"""Newegg scraper — Patchright with anti-bot handling.

Uses browser automation with:
- Random delays (3-10s) between actions
- Viewport randomization
- stealth page navigation
"""

import asyncio
import json
import logging
import random
import re

from scrapers.browser import BrowserScraper

log = logging.getLogger(__name__)

# Random viewport sizes to reduce fingerprinting
_VIEWPORTS = [
    {"width": 1920, "height": 1080},
    {"width": 1440, "height": 900},
    {"width": 1366, "height": 768},
    {"width": 1536, "height": 864},
    {"width": 1680, "height": 1050},
]

_USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
]


class NeweggScraper(BrowserScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url", "")
        if not url:
            return {"item_id": item["id"], "error": "No URL"}

        viewport = random.choice(_VIEWPORTS)
        ua = random.choice(_USER_AGENTS)

        context = await self.browser_manager._browser.new_context(
            viewport=viewport,
            user_agent=ua,
        )
        try:
            page = await context.new_page()

            # Random delay before navigation (anti-bot)
            await asyncio.sleep(random.uniform(3.0, 6.0))

            await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # Wait for price element to load
            try:
                await page.wait_for_selector(
                    ".price-current, .product-price, [itemprop='price']",
                    timeout=10000,
                )
            except Exception:
                log.debug("Price element not found on Newegg page for item %d", item["id"])

            # Additional random delay to let JS hydrate
            await asyncio.sleep(random.uniform(1.0, 3.0))

            # Try JSON-LD first
            result = await self._extract_jsonld(page, item)
            if result:
                return result

            # Fall back to DOM extraction
            result = await self._extract_dom(page, item)
            if result:
                return result

            return {"item_id": item["id"], "error": "Could not extract price from Newegg"}

        finally:
            await context.close()

    async def _extract_jsonld(self, page, item: dict) -> dict | None:
        """Extract price from JSON-LD schema.org Product."""
        try:
            scripts = await page.evaluate("""() => {
                return Array.from(document.querySelectorAll('script[type="application/ld+json"]'))
                    .map(s => s.textContent);
            }""")
            for script_text in scripts:
                try:
                    data = json.loads(script_text)
                except (json.JSONDecodeError, TypeError):
                    continue

                items = data if isinstance(data, list) else [data]
                for obj in items:
                    if obj.get("@type") != "Product":
                        continue
                    offers = obj.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}
                    price = offers.get("price")
                    if price is not None:
                        return {
                            "item_id": item["id"],
                            "retailer_id": item.get("retailer_id"),
                            "price": float(price),
                            "sale_price": None,
                            "in_stock": "InStock" in offers.get("availability", ""),
                            "name": obj.get("name") or item.get("name", ""),
                        }
        except Exception as e:
            log.debug("JSON-LD extraction error for Newegg: %s", e)
        return None

    async def _extract_dom(self, page, item: dict) -> dict | None:
        """Extract price from Newegg DOM elements."""
        try:
            result = await page.evaluate("""() => {
                // Price: Newegg uses .price-current with dollar and cents
                const priceEl = document.querySelector('.price-current');
                let price = null;
                if (priceEl) {
                    const dollars = priceEl.querySelector('strong');
                    const cents = priceEl.querySelector('sup');
                    if (dollars) {
                        const d = dollars.textContent.replace(/[,$]/g, '');
                        const c = cents ? cents.textContent.replace(/[^0-9]/g, '') : '00';
                        price = parseFloat(d + '.' + c);
                    }
                }

                // Fallback: itemprop="price"
                if (!price) {
                    const metaPrice = document.querySelector('[itemprop="price"]');
                    if (metaPrice) {
                        price = parseFloat(metaPrice.getAttribute('content') || metaPrice.textContent.replace(/[,$]/g, ''));
                    }
                }

                // Stock status
                const oosEl = document.querySelector('.product-inventory .product-flag, .out-of-stock-tag');
                const inStock = !oosEl || !oosEl.textContent.toLowerCase().includes('out of stock');

                // Product title
                const titleEl = document.querySelector('h1.product-title, h1[class*="title"]');
                const name = titleEl ? titleEl.textContent.trim() : '';

                // Was price (for sale detection)
                const wasEl = document.querySelector('.price-was-data');
                let salePrice = null;
                if (wasEl) {
                    const wasText = wasEl.textContent.replace(/[,$]/g, '');
                    const wasMatch = wasText.match(/(\\d+\\.?\\d*)/);
                    if (wasMatch && price) {
                        salePrice = price;  // current is the sale price
                    }
                }

                return { price, salePrice, inStock, name };
            }""")

            if not result or result.get("price") is None:
                return None

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": result["price"],
                "sale_price": result.get("salePrice"),
                "in_stock": result.get("inStock", True),
                "name": result.get("name") or item.get("name", ""),
            }
        except Exception as e:
            log.debug("DOM extraction error for Newegg: %s", e)
            return None
