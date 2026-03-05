"""Tests for router command parsing."""

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from router import parse


class TestParse:
    def test_help_command(self):
        result = parse("/help")
        assert result["handled"] is True
        assert result["command"] == "help"

    def test_track_with_url(self):
        result = parse("/track https://www.bestbuy.com/site/some-product/1234567.p")
        assert result["handled"] is True
        assert result["command"] == "track"
        assert "bestbuy" in result["args"]

    def test_bare_bestbuy_url(self):
        result = parse("https://www.bestbuy.com/site/some-product/1234567.p?skuId=1234567")
        assert result["handled"] is True
        assert result["command"] == "track_url"
        assert result["retailer"]["slug"] == "bestbuy"

    def test_bare_amazon_url(self):
        result = parse("https://www.amazon.com/dp/B09V3KXJPB")
        assert result["handled"] is True
        assert result["command"] == "track_url"
        assert result["retailer"]["slug"] == "amazon"

    def test_list_command(self):
        result = parse("/list")
        assert result["handled"] is True
        assert result["command"] == "list"

    def test_status_with_id(self):
        result = parse("/status 42")
        assert result["handled"] is True
        assert result["command"] == "status"
        assert result["args"] == "42"

    def test_bought_with_price(self):
        result = parse("/bought 5 29.99")
        assert result["handled"] is True
        assert result["command"] == "bought"
        assert result["args"] == "5 29.99"

    def test_cancel_command(self):
        result = parse("/cancel 3")
        assert result["handled"] is True
        assert result["command"] == "cancel"
        assert result["args"] == "3"

    def test_setthreshold(self):
        result = parse("/setthreshold 1 15%")
        assert result["handled"] is True
        assert result["command"] == "setthreshold"
        assert result["args"] == "1 15%"

    def test_deals_command(self):
        result = parse("/deals")
        assert result["handled"] is True
        assert result["command"] == "deals"

    def test_unknown_command(self):
        result = parse("/foobar")
        assert result["handled"] is True
        assert result["command"] == "unknown"

    def test_plain_text(self):
        result = parse("hello there")
        assert result["handled"] is False

    def test_backup_command(self):
        result = parse("/backup")
        assert result["handled"] is True
        assert result["command"] == "backup"

    def test_walmart_url(self):
        result = parse("https://www.walmart.com/ip/Some-Product/123456789")
        assert result["handled"] is True
        assert result["retailer"]["slug"] == "walmart"

    def test_target_url(self):
        result = parse("https://www.target.com/p/some-product/-/A-12345678")
        assert result["handled"] is True
        assert result["retailer"]["slug"] == "target"

    def test_case_insensitive_commands(self):
        result = parse("/HELP")
        assert result["command"] == "help"

    def test_whitespace_handling(self):
        result = parse("  /list  ")
        assert result["command"] == "list"
