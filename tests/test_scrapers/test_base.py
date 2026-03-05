"""Tests for scraper base classes."""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.base import BaseScraper


class FakeScraper(BaseScraper):
    """Concrete scraper for testing."""

    async def fetch_price(self, item: dict) -> dict:
        return {"item_id": item["id"], "price": 99.99, "in_stock": True, "sale_price": None}


class FailingScraper(BaseScraper):
    """Scraper that always raises."""

    async def fetch_price(self, item: dict) -> dict:
        raise RuntimeError("Network error")


class TestBaseScraper:
    def setup_method(self):
        self.config = {
            "slug": "test",
            "name": "Test Store",
            "product_id_regex": r"/product/(\d+)",
        }
        self.client = httpx.AsyncClient()

    def test_extract_product_id(self):
        scraper = FakeScraper(self.config, self.client)
        assert scraper.extract_product_id("https://test.com/product/12345") == "12345"

    def test_extract_product_id_no_match(self):
        scraper = FakeScraper(self.config, self.client)
        assert scraper.extract_product_id("https://other.com/page") is None

    def test_extract_product_id_no_regex(self):
        config = {"slug": "test", "name": "Test"}
        scraper = FakeScraper(config, self.client)
        assert scraper.extract_product_id("https://test.com/product/12345") is None

    @pytest.mark.asyncio
    async def test_fetch_price_safe_success(self):
        scraper = FakeScraper(self.config, self.client)
        result = await scraper.fetch_price_safe({"id": 1, "name": "Test"})
        assert result["price"] == 99.99
        assert "error" not in result

    @pytest.mark.asyncio
    async def test_fetch_price_safe_catches_exception(self):
        scraper = FailingScraper(self.config, self.client)
        result = await scraper.fetch_price_safe({"id": 1, "name": "Test"})
        assert result["item_id"] == 1
        assert "error" in result
        assert "Network error" in result["error"]
