"""Tests for Amazon scraper product ID extraction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from scrapers.amazon import AmazonScraper
from scrapers.browser import BrowserManager


class TestAmazonExtract:
    def setup_method(self):
        self.config = {
            "slug": "amazon",
            "name": "Amazon",
            "product_id_regex": r"/(?:dp|gp/product)/([A-Z0-9]{10})",
        }
        # BrowserManager.create() is async; use None for extract-only tests
        self.scraper = AmazonScraper.__new__(AmazonScraper)
        self.scraper.config = self.config
        self.scraper.slug = "amazon"
        self.scraper.name = "Amazon"

    def test_extract_dp_url(self):
        url = "https://www.amazon.com/dp/B09V3KXJPB"
        assert self.scraper.extract_product_id(url) == "B09V3KXJPB"

    def test_extract_product_page(self):
        url = "https://www.amazon.com/Apple-MacBook-Laptop-12-core-18-core/dp/B0DL2GGQKQ?th=1"
        assert self.scraper.extract_product_id(url) == "B0DL2GGQKQ"

    def test_extract_gp_product(self):
        url = "https://www.amazon.com/gp/product/B0DL2GGQKQ/ref=ppx_yo_dt_b_asin_title_o00_s00"
        assert self.scraper.extract_product_id(url) == "B0DL2GGQKQ"

    def test_no_match(self):
        url = "https://www.amazon.com/s?k=laptop"
        assert self.scraper.extract_product_id(url) is None
