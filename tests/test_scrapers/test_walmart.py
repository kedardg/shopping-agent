"""Tests for Walmart scraper product ID extraction and __NEXT_DATA__ parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.walmart import WalmartScraper


class TestWalmartExtract:
    def setup_method(self):
        self.config = {
            "slug": "walmart",
            "name": "Walmart",
            "product_id_regex": r"/ip/[^/]+/(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = WalmartScraper(self.config, self.client)

    def test_extract_ip_url(self):
        url = "https://www.walmart.com/ip/Apple-AirPods-Pro-2/1752657021"
        assert self.scraper.extract_product_id(url) == "1752657021"

    def test_extract_long_slug(self):
        url = "https://www.walmart.com/ip/Some-Very-Long-Product-Name/987654321?from=searchResults"
        assert self.scraper.extract_product_id(url) == "987654321"

    def test_no_match(self):
        url = "https://www.walmart.com/browse/electronics/3944"
        assert self.scraper.extract_product_id(url) is None
