"""Tests for Sam's Club scraper product ID extraction and __NEXT_DATA__ parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.samsclub import SamsClubScraper


class TestSamsClubExtract:
    def setup_method(self):
        self.config = {
            "slug": "samsclub",
            "name": "Sam's Club",
            "product_id_regex": r"/p/[^/]+/(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = SamsClubScraper(self.config, self.client)

    def test_extract_product_id(self):
        url = "https://www.samsclub.com/p/member-mark-water/12345678"
        assert self.scraper.extract_product_id(url) == "12345678"

    def test_extract_with_query_params(self):
        url = "https://www.samsclub.com/p/some-product/987654?xid=plp"
        assert self.scraper.extract_product_id(url) == "987654"

    def test_no_match_homepage(self):
        url = "https://www.samsclub.com/"
        assert self.scraper.extract_product_id(url) is None

    def test_no_match_category(self):
        url = "https://www.samsclub.com/c/electronics/1200"
        assert self.scraper.extract_product_id(url) is None


class TestSamsClubParseNextData:
    def setup_method(self):
        self.config = {
            "slug": "samsclub",
            "name": "Sam's Club",
            "product_id_regex": r"/p/[^/]+/(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = SamsClubScraper(self.config, self.client)

    def test_parses_walmart_style_next_data(self):
        html = '''<html><head>
        <script id="__NEXT_DATA__" type="application/json">
        {"props": {"pageProps": {"initialData": {"data": {"product": {
            "name": "Member's Mark Water",
            "priceInfo": {"currentPrice": {"price": 3.98}},
            "availabilityStatus": "IN_STOCK"
        }}}}}}
        </script></head></html>'''
        result = self.scraper._parse_next_data(html, {"id": 1, "name": "Water"})
        assert result is not None
        assert result["price"] == 3.98
        assert result["in_stock"] is True

    def test_parses_pricing_path(self):
        html = '''<html><head>
        <script id="__NEXT_DATA__" type="application/json">
        {"props": {"pageProps": {"initialData": {"data": {"product": {
            "name": "Bulk Paper Towels",
            "pricing": {"finalPrice": 19.98, "listPrice": 24.98},
            "status": "AVAILABLE"
        }}}}}}
        </script></head></html>'''
        result = self.scraper._parse_next_data(html, {"id": 2, "name": "Towels"})
        assert result is not None
        assert result["price"] == 19.98
        assert result["sale_price"] == 24.98
        assert result["in_stock"] is True

    def test_no_next_data(self):
        html = "<html><body>No next data</body></html>"
        result = self.scraper._parse_next_data(html, {"id": 3})
        assert result is None

    def test_no_price(self):
        html = '''<html><head>
        <script id="__NEXT_DATA__" type="application/json">
        {"props": {"pageProps": {"initialData": {"data": {"product": {
            "name": "Test", "priceInfo": {}
        }}}}}}
        </script></head></html>'''
        result = self.scraper._parse_next_data(html, {"id": 4})
        assert result is None
