"""Amazon scraper using Patchright (anti-detection Playwright fork).

Extracts price from rendered DOM. Uses fresh browser contexts per scrape.
Rate-limited: 5s minimum between requests.
"""

import asyncio
import logging
import re
import time

from scrapers.browser import BrowserScraper

log = logging.getLogger(__name__)

# Minimum interval between Amazon requests (seconds)
_RATE_LIMIT_SEC = 5.0
_last_request_time = 0.0

# CSS selectors to try for price extraction (in priority order)
_PRICE_SELECTORS = [
    "span.a-price span.a-offscreen",         # Current primary price element
    "#priceblock_ourprice",                    # Legacy price block
    "#priceblock_dealprice",                   # Deal price block
    "span.a-price-whole",                      # Whole dollar amount
    "#corePrice_feature_div span.a-offscreen", # Core price feature
    "#price_inside_buybox",                    # Buy box price
]

_CAPTCHA_INDICATORS = [
    "captcha",
    "robot check",
    "enter the characters",
    "type the characters",
]


class AmazonScraper(BrowserScraper):

    async def fetch_price(self, item: dict) -> dict:
        url = item.get("url")
        if not url:
            product_id = item.get("product_id")
            if product_id:
                url = f"https://www.amazon.com/dp/{product_id}"
            else:
                return {"item_id": item["id"], "error": "No URL or ASIN"}

        # Rate limiting
        global _last_request_time
        elapsed = time.monotonic() - _last_request_time
        if elapsed < _RATE_LIMIT_SEC:
            await asyncio.sleep(_RATE_LIMIT_SEC - elapsed)
        _last_request_time = time.monotonic()

        context = await self.browser_manager.new_context()
        try:
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)  # Let JS render

            # Check for CAPTCHA
            body_text = (await page.text_content("body") or "").lower()
            for indicator in _CAPTCHA_INDICATORS:
                if indicator in body_text:
                    return {"item_id": item["id"], "error": "CAPTCHA detected"}

            # Try each price selector
            price = await self._extract_price(page)
            if price is None:
                return {"item_id": item["id"], "error": "Could not find price on page"}

            # Check availability
            in_stock = await self._check_availability(page)

            # Try to get product title for name update
            title = await self._get_title(page)

            return {
                "item_id": item["id"],
                "retailer_id": item.get("retailer_id"),
                "price": price,
                "sale_price": None,  # Amazon doesn't cleanly separate these
                "in_stock": in_stock,
                "name": title or item.get("name", ""),
            }
        finally:
            await context.close()

    async def _extract_price(self, page) -> float | None:
        """Try multiple selectors to find the price."""
        for selector in _PRICE_SELECTORS:
            try:
                el = page.locator(selector).first
                if await el.count() > 0:
                    text = await el.text_content()
                    if text:
                        return self._parse_price(text)
            except Exception:
                continue
        return None

    @staticmethod
    def _parse_price(text: str) -> float | None:
        """Parse price from text like '$29.99' or '$1,299.00'."""
        match = re.search(r'\$?([\d,]+\.?\d*)', text.replace("\n", "").strip())
        if match:
            try:
                return float(match.group(1).replace(",", ""))
            except ValueError:
                return None
        return None

    async def _check_availability(self, page) -> bool:
        """Check if item is in stock."""
        try:
            avail = page.locator("#availability")
            if await avail.count() > 0:
                text = (await avail.text_content() or "").lower()
                if "currently unavailable" in text or "out of stock" in text:
                    return False
        except Exception:
            pass
        return True

    async def _get_title(self, page) -> str | None:
        """Extract product title from page."""
        try:
            title_el = page.locator("#productTitle")
            if await title_el.count() > 0:
                text = await title_el.text_content()
                return text.strip() if text else None
        except Exception:
            return None
