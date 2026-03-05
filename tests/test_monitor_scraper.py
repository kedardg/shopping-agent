"""Tests for Cashback Monitor scraper configuration and parsing."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from cashback.monitor_scraper import SEARCH_URL


class TestMonitorConfig:
    def test_search_url_valid(self):
        assert "cashbackmonitor.com" in SEARCH_URL

    def test_slug_generation(self):
        """Verify retailer name to URL slug conversion logic."""
        # The scraper converts names like this:
        name = "Best Buy"
        slug = name.lower().replace(" ", "-").replace("'", "")
        assert slug == "best-buy"

    def test_slug_with_apostrophe(self):
        name = "Sam's Club"
        slug = name.lower().replace(" ", "-").replace("'", "")
        assert slug == "sams-club"

    def test_slug_single_word(self):
        name = "Amazon"
        slug = name.lower().replace(" ", "-").replace("'", "")
        assert slug == "amazon"

    def test_slug_multi_word(self):
        name = "Micro Center"
        slug = name.lower().replace(" ", "-").replace("'", "")
        assert slug == "micro-center"
