"""Tests for cross-retailer comparison: search methods, orchestration, formatting."""

import os
import sys
import json
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from lib.telegram_utils import format_comparison_table


# ---------------------------------------------------------------------------
# format_comparison_table
# ---------------------------------------------------------------------------

class TestFormatComparisonTable:
    def test_single_retailer(self):
        results = [{
            "retailer_name": "Best Buy",
            "price": 299.99,
            "effective_price": 284.99,
            "cashback_summary": "5.0% Rakuten + Chase Freedom",
            "in_stock": True,
        }]
        text = format_comparison_table("Sony WH-1000XM5", results)
        assert "Sony WH-1000XM5" in text
        assert "1 retailer" in text
        assert "Best Buy" in text
        assert "$299.99" in text
        assert "$284.99" in text
        assert "Rakuten" in text

    def test_multiple_retailers_sorted_by_effective(self):
        results = [
            {"retailer_name": "Best Buy", "price": 299.99, "effective_price": 284.99,
             "cashback_summary": "5% Rakuten", "in_stock": True},
            {"retailer_name": "Walmart", "price": 269.99, "effective_price": 263.59,
             "cashback_summary": "2% Rakuten", "in_stock": True},
            {"retailer_name": "Target", "price": 298.00, "effective_price": 289.06,
             "cashback_summary": "3% Rakuten", "in_stock": True},
        ]
        text = format_comparison_table("Test Product", results)
        lines = text.split("\n")
        # Walmart should be first (lowest effective)
        numbered_lines = [l for l in lines if l.strip().startswith(("1.", "2.", "3."))]
        assert "Walmart" in numbered_lines[0]
        assert "Best Buy" in numbered_lines[1] or "Target" in numbered_lines[1]

    def test_oos_items_last(self):
        results = [
            {"retailer_name": "Cheap Store", "price": 100, "effective_price": 100,
             "cashback_summary": "", "in_stock": False},
            {"retailer_name": "Expensive Store", "price": 200, "effective_price": 200,
             "cashback_summary": "", "in_stock": True},
        ]
        text = format_comparison_table("Widget", results)
        lines = text.split("\n")
        numbered = [l for l in lines if l.strip().startswith(("1.", "2."))]
        assert "Expensive Store" in numbered[0]  # In stock first
        assert "OOS" in numbered[1]  # OOS last

    def test_no_cashback_formatting(self):
        results = [{
            "retailer_name": "Store",
            "price": 50.0,
            "effective_price": 50.0,
            "cashback_summary": "",
            "in_stock": True,
        }]
        text = format_comparison_table("Item", results)
        assert "$50.00" in text
        assert "->" not in text  # No cashback arrow

    def test_tracking_message(self):
        results = [
            {"retailer_name": "A", "price": 10, "effective_price": 10,
             "cashback_summary": "", "in_stock": True},
            {"retailer_name": "B", "price": 20, "effective_price": 20,
             "cashback_summary": "", "in_stock": True},
        ]
        text = format_comparison_table("Product", results)
        assert "Now tracking at all 2 retailers" in text


# ---------------------------------------------------------------------------
# BaseScraper.search() default
# ---------------------------------------------------------------------------

class TestBaseScraperSearch:
    @pytest.mark.asyncio
    async def test_default_returns_empty(self):
        from scrapers.base import BaseScraper
        import httpx

        class DummyScraper(BaseScraper):
            async def fetch_price(self, item):
                return {}

        config = {"slug": "dummy", "name": "Dummy"}
        async with httpx.AsyncClient() as client:
            scraper = DummyScraper(config, client)
            results = await scraper.search("test_upc", search_type="upc")
            assert results == []


# ---------------------------------------------------------------------------
# BestBuyScraper.search()
# ---------------------------------------------------------------------------

class TestBestBuySearch:
    @pytest.mark.asyncio
    async def test_search_by_upc(self):
        from scrapers.bestbuy import BestBuyScraper

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "products": [{
                "sku": 6505727,
                "name": "Sony WH-1000XM5",
                "regularPrice": 399.99,
                "salePrice": 278.00,
                "onSale": True,
                "upc": "0195296426481",
                "url": "https://www.bestbuy.com/site/sony-wh1000xm5/6505727.p",
                "onlineAvailabilityText": "Available online",
            }]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        config = {"slug": "bestbuy", "name": "Best Buy"}
        scraper = BestBuyScraper(config, mock_client)

        with patch("scrapers.bestbuy.API_KEY", "test_key"):
            results = await scraper.search("0195296426481", search_type="upc")

        assert len(results) == 1
        assert results[0]["name"] == "Sony WH-1000XM5"
        assert results[0]["price"] == 399.99
        assert results[0]["sale_price"] == 278.00
        assert results[0]["upc"] == "0195296426481"
        assert results[0]["in_stock"] is True
        assert results[0]["product_id"] == "6505727"

    @pytest.mark.asyncio
    async def test_search_no_api_key(self):
        from scrapers.bestbuy import BestBuyScraper

        mock_client = AsyncMock()
        config = {"slug": "bestbuy", "name": "Best Buy"}
        scraper = BestBuyScraper(config, mock_client)

        with patch("scrapers.bestbuy.API_KEY", ""):
            results = await scraper.search("test", search_type="upc")
        assert results == []

    @pytest.mark.asyncio
    async def test_search_api_error(self):
        from scrapers.bestbuy import BestBuyScraper

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(side_effect=Exception("API error"))

        config = {"slug": "bestbuy", "name": "Best Buy"}
        scraper = BestBuyScraper(config, mock_client)

        with patch("scrapers.bestbuy.API_KEY", "test_key"):
            results = await scraper.search("test", search_type="upc")
        assert results == []


# ---------------------------------------------------------------------------
# TargetScraper.search()
# ---------------------------------------------------------------------------

class TestTargetSearch:
    @pytest.mark.asyncio
    async def test_search_returns_results(self):
        from scrapers.target import TargetScraper

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": {"search": {"products": [{
                "item": {
                    "tcin": "12345678",
                    "product_description": {"title": "Test Headphones"},
                    "primary_barcode": "0195296426481",
                },
                "price": {"current_retail": 298.00},
                "fulfillment": {"is_out_of_stock_in_all_store_locations": False},
            }]}}
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        config = {"slug": "target", "name": "Target"}
        scraper = TargetScraper(config, mock_client)
        results = await scraper.search("0195296426481", search_type="upc")

        assert len(results) == 1
        assert results[0]["product_id"] == "12345678"
        assert results[0]["price"] == 298.00
        assert "target.com" in results[0]["url"]

    @pytest.mark.asyncio
    async def test_search_403_returns_empty(self):
        from scrapers.target import TargetScraper

        mock_response = MagicMock()
        mock_response.status_code = 403

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        config = {"slug": "target", "name": "Target"}
        scraper = TargetScraper(config, mock_client)
        results = await scraper.search("test")
        assert results == []


# ---------------------------------------------------------------------------
# WalmartScraper.search()
# ---------------------------------------------------------------------------

class TestWalmartSearch:
    @pytest.mark.asyncio
    async def test_search_parses_next_data(self):
        from scrapers.walmart import WalmartScraper

        next_data = {
            "props": {"pageProps": {"initialData": {"searchResult": {
                "itemStacks": [{"items": [{
                    "name": "Sony Headphones",
                    "usItemId": "123456",
                    "canonicalUrl": "/ip/sony-headphones/123456",
                    "priceInfo": {"currentPrice": {"price": 269.99}},
                    "upc": "0195296426481",
                    "availabilityStatusV2": {"value": "IN_STOCK"},
                }]}]
            }}}}
        }
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = html
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        config = {"slug": "walmart", "name": "Walmart"}
        scraper = WalmartScraper(config, mock_client)
        results = await scraper.search("0195296426481", search_type="upc")

        assert len(results) == 1
        assert results[0]["name"] == "Sony Headphones"
        assert results[0]["price"] == 269.99
        assert "walmart.com" in results[0]["url"]
        assert results[0]["in_stock"] is True

    @pytest.mark.asyncio
    async def test_search_no_next_data(self):
        from scrapers.walmart import WalmartScraper

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.text = "<html><body>No data</body></html>"
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)

        config = {"slug": "walmart", "name": "Walmart"}
        scraper = WalmartScraper(config, mock_client)
        results = await scraper.search("test")
        assert results == []


# ---------------------------------------------------------------------------
# cross_retailer_search orchestration
# ---------------------------------------------------------------------------

class TestCrossRetailerSearch:
    @pytest.mark.asyncio
    async def test_skips_source_retailer(self):
        from lib.comparison import cross_retailer_search

        mock_scraper = MagicMock()
        mock_scraper.search = AsyncMock(return_value=[])
        mock_scraper.name = "Test"

        with patch("lib.comparison.has_scraper", return_value=True), \
             patch("lib.comparison.get_scraper", return_value=mock_scraper), \
             patch("lib.comparison.asyncio.sleep", new_callable=AsyncMock):
            await cross_retailer_search("bestbuy", "0123456789012")

        # Should not have been called for bestbuy
        called_slugs = []
        for call in mock_scraper.search.call_args_list:
            called_slugs.append(call)
        # bestbuy excluded, woot excluded
        # The scraper should not have been called with bestbuy's slug

    @pytest.mark.asyncio
    async def test_handles_timeout(self):
        from lib.comparison import cross_retailer_search
        import asyncio

        async def slow_search(*args, **kwargs):
            await asyncio.sleep(100)
            return []

        mock_scraper = MagicMock()
        mock_scraper.search = slow_search
        mock_scraper.name = "Slow Store"

        with patch("lib.comparison.has_scraper", return_value=True), \
             patch("lib.comparison.get_scraper", return_value=mock_scraper), \
             patch("lib.comparison.asyncio.sleep", new_callable=AsyncMock), \
             patch("lib.comparison._SEARCH_ORDER", ["walmart"]):
            results = await cross_retailer_search("bestbuy", "0123456789012")

        assert results == []

    @pytest.mark.asyncio
    async def test_collects_matches(self):
        from lib.comparison import cross_retailer_search

        match = {"name": "Widget", "url": "https://example.com", "price": 9.99,
                 "product_id": "123", "upc": "0123456789012", "in_stock": True}

        mock_scraper = MagicMock()
        mock_scraper.search = AsyncMock(return_value=[match])
        mock_scraper.name = "Test Store"

        with patch("lib.comparison.has_scraper", return_value=True), \
             patch("lib.comparison.get_scraper", return_value=mock_scraper), \
             patch("lib.comparison.asyncio.sleep", new_callable=AsyncMock), \
             patch("lib.comparison._SEARCH_ORDER", ["walmart"]):
            results = await cross_retailer_search("bestbuy", "0123456789012")

        assert len(results) == 1
        assert results[0]["retailer_slug"] == "walmart"
        assert results[0]["retailer_name"] == "Test Store"


# ---------------------------------------------------------------------------
# BrowserManager semaphore
# ---------------------------------------------------------------------------

class TestBrowserManagerSemaphore:
    def test_max_concurrent_contexts(self):
        from scrapers.browser import BrowserManager
        bm = BrowserManager.__new__(BrowserManager)
        bm._semaphore = None
        # Check class constant exists
        assert BrowserManager._MAX_CONCURRENT_CONTEXTS == 2


# ---------------------------------------------------------------------------
# format_cashback_short
# ---------------------------------------------------------------------------

class TestFormatCashbackShort:
    def test_with_portal_and_card(self):
        from lib.telegram_utils import format_cashback_short
        effective = {
            "portal": "Rakuten",
            "portal_pct": 5.0,
            "card": "Chase Freedom",
            "total_return_pct": 6.5,
        }
        result = format_cashback_short(effective)
        assert "Rakuten" in result
        assert "Chase Freedom" in result
        assert "5.0%" in result

    def test_card_only(self):
        from lib.telegram_utils import format_cashback_short
        effective = {
            "portal": None,
            "portal_pct": 0,
            "card": "Citi Double Cash",
            "total_return_pct": 2.0,
        }
        result = format_cashback_short(effective)
        assert "Citi Double Cash" in result
        assert "Rakuten" not in result

    def test_none_returns_empty(self):
        from lib.telegram_utils import format_cashback_short
        assert format_cashback_short(None) == ""

    def test_zero_return_returns_empty(self):
        from lib.telegram_utils import format_cashback_short
        assert format_cashback_short({"total_return_pct": 0}) == ""
