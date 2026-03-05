"""Tests for Woot scraper product ID extraction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.woot import WootScraper


class TestWootExtract:
    def setup_method(self):
        self.config = {
            "slug": "woot",
            "name": "Woot",
            "product_id_regex": r"/offers/([a-z0-9-]+)",
            "api_config": {"base_url": "https://developer.woot.com/feed"},
        }
        self.client = httpx.AsyncClient()
        self.scraper = WootScraper(self.config, self.client)

    def test_extract_offer_slug(self):
        url = "https://www.woot.com/offers/some-cool-product-deal"
        assert self.scraper.extract_product_id(url) == "some-cool-product-deal"

    def test_no_match(self):
        url = "https://www.woot.com/category/electronics"
        assert self.scraper.extract_product_id(url) is None
