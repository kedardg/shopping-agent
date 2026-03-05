"""Tests for Costco scraper product ID extraction and parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.costco import CostcoScraper


class TestCostcoExtract:
    def setup_method(self):
        self.config = {
            "slug": "costco",
            "name": "Costco",
            "product_id_regex": r"\.(\d+)\.html",
        }
        self.client = httpx.AsyncClient()
        self.scraper = CostcoScraper(self.config, self.client)

    def test_extract_product_id(self):
        url = "https://www.costco.com/apple-airpods-pro-2nd-generation.product.4000216081.html"
        assert self.scraper.extract_product_id(url) == "4000216081"

    def test_extract_shorter_id(self):
        url = "https://www.costco.com/some-product.product.100812345.html"
        assert self.scraper.extract_product_id(url) == "100812345"

    def test_no_match_category(self):
        url = "https://www.costco.com/electronics.html"
        assert self.scraper.extract_product_id(url) is None

    def test_no_match_no_id(self):
        url = "https://www.costco.com/"
        assert self.scraper.extract_product_id(url) is None


class TestCostcoParseJsonld:
    def setup_method(self):
        self.config = {"slug": "costco", "name": "Costco", "product_id_regex": r"\.(\d+)\.html"}
        self.client = httpx.AsyncClient()
        self.scraper = CostcoScraper(self.config, self.client)

    def test_parses_product_jsonld(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "Kirkland Water",
         "offers": {"@type": "Offer", "price": "4.99", "availability": "https://schema.org/InStock"}}
        </script></head><body></body></html>'''
        result = self.scraper._parse_jsonld(html, {"id": 1, "name": "Water"})
        assert result is not None
        assert result["price"] == 4.99
        assert result["in_stock"] is True

    def test_no_product_returns_none(self):
        html = '<html><body>No product here</body></html>'
        result = self.scraper._parse_jsonld(html, {"id": 2})
        assert result is None
