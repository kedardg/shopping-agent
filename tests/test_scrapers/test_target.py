"""Tests for Target scraper TCIN extraction and price parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.target import TargetScraper


class TestTargetExtract:
    def setup_method(self):
        self.config = {
            "slug": "target",
            "name": "Target",
            "product_id_regex": r"A-(\d+)",
        }
        self.client = httpx.AsyncClient()
        self.scraper = TargetScraper(self.config, self.client)

    def test_extract_tcin(self):
        url = "https://www.target.com/p/some-product/-/A-12345678"
        assert self.scraper.extract_product_id(url) == "12345678"

    def test_no_match(self):
        url = "https://www.target.com/c/electronics/-/N-5xtg6"
        assert self.scraper.extract_product_id(url) is None

    def test_to_float_string(self):
        assert TargetScraper._to_float("$29.99") == 29.99

    def test_to_float_with_comma(self):
        assert TargetScraper._to_float("$1,299.99") == 1299.99

    def test_to_float_number(self):
        assert TargetScraper._to_float(49.99) == 49.99

    def test_to_float_int(self):
        assert TargetScraper._to_float(50) == 50.0

    def test_to_float_invalid(self):
        assert TargetScraper._to_float(None) == 0.0
