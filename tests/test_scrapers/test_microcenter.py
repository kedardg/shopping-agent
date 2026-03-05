"""Tests for Micro Center scraper product ID extraction and JSON-LD parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.microcenter import MicroCenterScraper


class TestMicroCenterExtract:
    def setup_method(self):
        self.config = {
            "slug": "microcenter",
            "name": "Micro Center",
            "product_id_regex": r"/product/(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = MicroCenterScraper(self.config, self.client)

    def test_extract_product_id(self):
        url = "https://www.microcenter.com/product/690840/amd-ryzen-5-5600x"
        assert self.scraper.extract_product_id(url) == "690840"

    def test_extract_with_query_params(self):
        url = "https://www.microcenter.com/product/812206/hp-laptop?storeid=101"
        assert self.scraper.extract_product_id(url) == "812206"

    def test_no_match_category(self):
        url = "https://www.microcenter.com/category/4294966776/cpus"
        assert self.scraper.extract_product_id(url) is None

    def test_no_match_homepage(self):
        url = "https://www.microcenter.com/"
        assert self.scraper.extract_product_id(url) is None


class TestMicroCenterParseJsonld:
    def setup_method(self):
        self.config = {
            "slug": "microcenter",
            "name": "Micro Center",
            "product_id_regex": r"/product/(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = MicroCenterScraper(self.config, self.client)

    def test_parses_product_jsonld(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "AMD Ryzen 5 5600X",
         "offers": {"@type": "Offer", "price": "149.99",
                    "priceCurrency": "USD",
                    "availability": "https://schema.org/InStock"}}
        </script></head><body></body></html>'''
        result = self.scraper._parse_jsonld(html, {"id": 1, "name": "Ryzen"})
        assert result is not None
        assert result["price"] == 149.99
        assert result["in_stock"] is True
        assert result["name"] == "AMD Ryzen 5 5600X"

    def test_out_of_stock(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "GPU",
         "offers": {"price": "599.99", "availability": "https://schema.org/OutOfStock"}}
        </script></head><body></body></html>'''
        result = self.scraper._parse_jsonld(html, {"id": 2, "name": "GPU"})
        assert result is not None
        assert result["price"] == 599.99
        assert result["in_stock"] is False

    def test_no_product_returns_none(self):
        html = "<html><body>No product here</body></html>"
        result = self.scraper._parse_jsonld(html, {"id": 3})
        assert result is None
