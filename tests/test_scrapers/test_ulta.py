"""Tests for Ulta scraper JSON-LD and HTML parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.ulta import UltaScraper


class TestUltaJsonLd:
    def setup_method(self):
        self.config = {
            "slug": "ulta",
            "name": "Ulta",
            "product_id_regex": "pimprod(\\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = UltaScraper(self.config, self.client)

    def test_extract_product_id(self):
        url = "https://www.ulta.com/p/volumizing-mascara-pimprod2035641"
        assert self.scraper.extract_product_id(url) == "2035641"

    def test_no_match(self):
        url = "https://www.ulta.com/brand/mac"
        assert self.scraper.extract_product_id(url) is None

    def test_parse_jsonld(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "Test Mascara",
         "offers": {"@type": "Offer", "price": "12.99",
                    "availability": "https://schema.org/InStock"}}
        </script></head><body></body></html>'''
        item = {"id": 1, "retailer_id": 5}
        result = self.scraper._parse_jsonld(html, item)
        assert result is not None
        assert result["price"] == 12.99
        assert result["in_stock"] is True
        assert result["name"] == "Test Mascara"

    def test_parse_jsonld_no_product(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "WebPage", "name": "Ulta Beauty"}
        </script></head><body></body></html>'''
        result = self.scraper._parse_jsonld(html, {"id": 1})
        assert result is None
