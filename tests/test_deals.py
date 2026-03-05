"""Tests for deal feed pipeline: rss_fetcher, dedup, classifier."""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


# ---------------------------------------------------------------------------
# RSS fetcher tests
# ---------------------------------------------------------------------------

class TestExtractEntry:
    def test_basic_entry(self):
        from deals.rss_fetcher import _extract_entry

        entry = {
            "title": "  50% off Samsung TV  ",
            "link": "https://example.com/deal?ref=123",
            "published_parsed": None,
            "author": "dealbot",
            "summary": "Great deal on a Samsung 65 inch TV",
        }
        result = _extract_entry(entry, "slickdeals")
        assert result["source"] == "slickdeals"
        assert result["title"] == "50% off Samsung TV"
        assert result["url"] == "https://example.com/deal?ref=123"
        assert result["extra_data"]["author"] == "dealbot"

    def test_missing_fields(self):
        from deals.rss_fetcher import _extract_entry

        result = _extract_entry({}, "reddit")
        assert result["source"] == "reddit"
        assert result["title"] == ""
        assert result["url"] == ""


# ---------------------------------------------------------------------------
# Dedup tests
# ---------------------------------------------------------------------------

class TestNormalizeUrl:
    def test_strips_tracking_params(self):
        from deals.dedup import normalize_url

        url = "https://example.com/deal?id=1&utm_source=newsletter&utm_medium=email"
        result = normalize_url(url)
        assert "utm_source" not in result
        assert "utm_medium" not in result
        assert "id=1" in result

    def test_lowercases_host(self):
        from deals.dedup import normalize_url

        url = "https://EXAMPLE.COM/Deal"
        result = normalize_url(url)
        assert "example.com" in result
        # Path case preserved
        assert "/Deal" in result

    def test_strips_fragment(self):
        from deals.dedup import normalize_url

        url = "https://example.com/deal#comments"
        result = normalize_url(url)
        assert "#" not in result

    def test_strips_common_affiliate_params(self):
        from deals.dedup import normalize_url

        url = "https://example.com/deal?tag=abc&ref=xyz&fbclid=123"
        result = normalize_url(url)
        assert "tag=" not in result
        assert "ref=" not in result
        assert "fbclid=" not in result

    def test_empty_url(self):
        from deals.dedup import normalize_url

        assert normalize_url("") == ""


class TestFilterNew:
    @pytest.mark.asyncio
    async def test_inserts_new_entries(self, db_conn):
        from deals.dedup import filter_new

        entries = [
            {"title": "Deal A", "url": "https://a.com/1", "source": "reddit"},
            {"title": "Deal B", "url": "https://b.com/2", "source": "slickdeals"},
        ]
        result = await filter_new(entries)
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_deduplicates(self, db_conn):
        from deals.dedup import filter_new

        entries = [
            {"title": "Deal A", "url": "https://a.com/1", "source": "reddit"},
        ]
        first = await filter_new(entries)
        assert len(first) == 1

        # Same URL again -- should be filtered
        second = await filter_new(entries)
        assert len(second) == 0

    @pytest.mark.asyncio
    async def test_skips_empty_url(self, db_conn):
        from deals.dedup import filter_new

        entries = [
            {"title": "No URL", "url": "", "source": "reddit"},
            {"title": "", "url": "https://x.com/1", "source": "reddit"},
        ]
        result = await filter_new(entries)
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Classifier tests
# ---------------------------------------------------------------------------

class TestClassifier:
    def test_extracts_price(self):
        from deals.classifier import classify_entry

        entry = {"title": "Samsung TV $499.99 (was $799.99)", "source": "slickdeals"}
        result = classify_entry(entry)
        assert result["price"] == 499.99
        assert result["original_price"] == 799.99

    def test_extracts_percentage(self):
        from deals.classifier import classify_entry

        entry = {"title": "50% off All Nike Shoes", "source": "reddit"}
        result = classify_entry(entry)
        assert result["discount_pct"] == 50.0

    def test_calculates_discount_from_two_prices(self):
        from deals.classifier import classify_entry

        entry = {"title": "Headphones $75 (reg $100)", "source": "dealnews"}
        result = classify_entry(entry)
        assert result["discount_pct"] == 25.0

    def test_score_higher_for_slickdeals(self):
        from deals.classifier import classify_entry

        sd = classify_entry({"title": "Deal $50", "source": "slickdeals"})
        dn = classify_entry({"title": "Deal $50", "source": "dealnews"})
        assert sd["score"] > dn["score"]

    def test_score_higher_for_bigger_discount(self):
        from deals.classifier import classify_entry

        big = classify_entry({"title": "70% off TVs", "source": "reddit"})
        small = classify_entry({"title": "10% off TVs", "source": "reddit"})
        assert big["score"] > small["score"]

    def test_score_capped_at_100(self):
        from deals.classifier import classify_entry

        entry = {
            "title": "All-time low! 90% off $5 Lightning Deal Flash Sale",
            "source": "slickdeals",
        }
        result = classify_entry(entry)
        assert result["score"] <= 100.0

    def test_no_price(self):
        from deals.classifier import classify_entry

        result = classify_entry({"title": "Great sale happening", "source": "reddit"})
        assert result["price"] is None
        assert result["score"] > 0  # Still scored on keywords


# ---------------------------------------------------------------------------
# Graph compilation
# ---------------------------------------------------------------------------

class TestDealFeedGraph:
    def test_compiles(self):
        from graphs.deal_feed import build_deal_feed_graph

        graph = build_deal_feed_graph()
        compiled = graph.compile()
        assert compiled is not None

    def test_has_all_nodes(self):
        from graphs.deal_feed import build_deal_feed_graph

        graph = build_deal_feed_graph()
        compiled = graph.compile()
        node_names = list(compiled.nodes.keys())
        expected = [
            "fetch_reddit", "fetch_slickdeals", "fetch_other_feeds",
            "deduplicate", "classify_deals", "format_digest", "send_digest",
        ]
        for name in expected:
            assert name in node_names, f"Missing node: {name}"


# ---------------------------------------------------------------------------
# Telegram formatting
# ---------------------------------------------------------------------------

class TestFormatDealDigest:
    def test_empty_list(self):
        from lib.telegram_utils import format_deal_digest

        assert format_deal_digest([]) == "No new deals today."

    def test_formats_deals(self):
        from lib.telegram_utils import format_deal_digest

        deals = [
            {"title": "TV Deal", "url": "https://x.com/1", "price": 299.99, "source": "reddit"},
            {"title": "Phone Deal", "url": "https://x.com/2", "price": None, "source": "slickdeals"},
        ]
        result = format_deal_digest(deals)
        assert "TV Deal" in result
        assert "$299.99" in result
        assert "Phone Deal" in result
        assert "[reddit]" in result
        assert "[slickdeals]" in result
