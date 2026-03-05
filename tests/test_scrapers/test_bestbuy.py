"""Tests for Best Buy scraper product ID extraction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import httpx
from scrapers.bestbuy import BestBuyScraper


class TestBestBuyExtract:
    def setup_method(self):
        self.config = {
            "slug": "bestbuy",
            "name": "Best Buy",
            "product_id_regex": r"(?:/|skuId=)(\d{7})",
            "api_config": {"base_url": "https://api.bestbuy.com/v1"},
        }
        self.client = httpx.AsyncClient()
        self.scraper = BestBuyScraper(self.config, self.client)

    def test_extract_from_sku_param(self):
        url = "https://www.bestbuy.com/site/some-product/1234567.p?skuId=1234567"
        assert self.scraper.extract_product_id(url) == "1234567"

    def test_extract_from_path(self):
        url = "https://www.bestbuy.com/site/apple-macbook-air/1234567.p"
        assert self.scraper.extract_product_id(url) == "1234567"

    def test_no_match(self):
        url = "https://www.bestbuy.com/site/category/computers"
        assert self.scraper.extract_product_id(url) is None
