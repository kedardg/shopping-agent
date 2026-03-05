"""Tests for Rakuten cashback scraper parsing logic."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from cashback.rakuten import _RAKUTEN_SLUGS, _RATE_RE, _RATE_SIMPLE_RE


class TestRakutenSlugMapping:
    def test_all_major_retailers_have_slugs(self):
        expected = ["Amazon", "Best Buy", "Walmart", "Target", "Ulta", "Newegg", "Sam's Club", "Micro Center"]
        for name in expected:
            assert name in _RAKUTEN_SLUGS, f"Missing Rakuten slug for {name}"

    def test_slug_format(self):
        """All slugs should be lowercase domain-like strings."""
        for name, slug in _RAKUTEN_SLUGS.items():
            assert slug == slug.lower(), f"Slug for {name} should be lowercase"
            assert "." in slug or slug.isalpha(), f"Slug for {name} looks malformed: {slug}"

    def test_costco_not_in_rakuten(self):
        """Costco isn't on Rakuten (warehouse club limitation)."""
        assert "Costco" not in _RAKUTEN_SLUGS

    def test_woot_not_in_rakuten(self):
        """Woot is Amazon subsidiary, not separately on Rakuten."""
        assert "Woot" not in _RAKUTEN_SLUGS


class TestRakutenRateRegex:
    def test_up_to_rate(self):
        match = _RATE_RE.search("Up to 8% Cash Back")
        assert match is not None
        assert match.group(1) == "8"

    def test_up_to_decimal_rate(self):
        match = _RATE_RE.search("Up to 3.5% Cash Back at Best Buy")
        assert match is not None
        assert match.group(1) == "3.5"

    def test_simple_rate(self):
        match = _RATE_SIMPLE_RE.search("5% Cash Back")
        assert match is not None
        assert match.group(1) == "5"

    def test_simple_decimal_rate(self):
        match = _RATE_SIMPLE_RE.search("2.5% Cash Back")
        assert match is not None
        assert match.group(1) == "2.5"

    def test_no_match(self):
        assert _RATE_RE.search("No cashback here") is None
        assert _RATE_SIMPLE_RE.search("No cashback here") is None

    def test_case_insensitive(self):
        match = _RATE_RE.search("up TO 10% cash back")
        assert match is not None
        assert match.group(1) == "10"
