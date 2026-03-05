"""Tests for Newegg scraper product ID extraction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from scrapers.newegg import NeweggScraper, _VIEWPORTS, _USER_AGENTS


class TestNeweggExtract:
    def setup_method(self):
        self.config = {
            "slug": "newegg",
            "name": "Newegg",
            "product_id_regex": "/p/([A-Z0-9-]+)",
        }
        self.scraper = NeweggScraper.__new__(NeweggScraper)
        self.scraper.config = self.config
        self.scraper.slug = "newegg"
        self.scraper.name = "Newegg"

    def test_extract_product_id(self):
        url = "https://www.newegg.com/p/N82E16814126678"
        assert self.scraper.extract_product_id(url) == "N82E16814126678"

    def test_extract_combo_product(self):
        url = "https://www.newegg.com/combo/p/2BA-00DK-000T4"
        assert self.scraper.extract_product_id(url) == "2BA-00DK-000T4"

    def test_no_match(self):
        url = "https://www.newegg.com/GPUs/SubCategory/ID-48"
        assert self.scraper.extract_product_id(url) is None

    def test_viewports_not_empty(self):
        assert len(_VIEWPORTS) >= 3

    def test_user_agents_not_empty(self):
        assert len(_USER_AGENTS) >= 3
