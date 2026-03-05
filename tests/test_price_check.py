"""Tests for the price check graph pipeline."""

import os
import sys
import pytest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from graphs.price_check import (
    build_price_check_graph,
    _should_alert,
    persist_prices,
    _format_price_alert,
)


class TestShouldAlert:
    @pytest.mark.asyncio
    async def test_alert_below_target(self):
        item = {"id": 1, "target_price": 100.0, "threshold_pct": 10.0}
        result = {"price": 89.99}
        assert await _should_alert(item, result) is True

    @pytest.mark.asyncio
    async def test_no_alert_above_target(self):
        item = {"id": 1, "target_price": 100.0, "threshold_pct": 10.0}
        result = {"price": 105.0}
        with patch("graphs.price_check.db.get_price_history_max", return_value=105.0):
            assert await _should_alert(item, result) is False

    @pytest.mark.asyncio
    async def test_no_alert_zero_price(self):
        item = {"id": 1, "target_price": 100.0, "threshold_pct": 10.0}
        result = {"price": 0}
        assert await _should_alert(item, result) is False

    @pytest.mark.asyncio
    async def test_alert_threshold_drop(self):
        item = {"id": 1, "target_price": None, "threshold_pct": 10.0}
        result = {"price": 85.0}
        # Historical max was 100, current is 85 = 15% drop > 10% threshold
        with patch("graphs.price_check.db.get_price_history_max", return_value=100.0):
            assert await _should_alert(item, result) is True

    @pytest.mark.asyncio
    async def test_no_alert_small_drop(self):
        item = {"id": 1, "target_price": None, "threshold_pct": 10.0}
        result = {"price": 95.0}
        # Historical max was 100, current is 95 = 5% drop < 10% threshold
        with patch("graphs.price_check.db.get_price_history_max", return_value=100.0):
            assert await _should_alert(item, result) is False

    @pytest.mark.asyncio
    async def test_no_history(self):
        item = {"id": 1, "target_price": None, "threshold_pct": 10.0}
        result = {"price": 95.0}
        with patch("graphs.price_check.db.get_price_history_max", return_value=None):
            assert await _should_alert(item, result) is False


class TestPersistPrices:
    @pytest.mark.asyncio
    async def test_skips_errors(self):
        state = {
            "results": [
                {"item_id": 1, "price": 99.0, "retailer_id": 1, "in_stock": True},
                {"item_id": 2, "error": "timeout"},
            ]
        }
        with patch("graphs.price_check.db.insert_price_history", new_callable=AsyncMock) as mock:
            await persist_prices(state)
            mock.assert_called_once()  # Only called for item 1
            assert mock.call_args[0][0]["item_id"] == 1


class TestFormatPriceAlert:
    def test_basic_alert(self):
        item = {
            "name": "Test Product",
            "retailer_name": "Best Buy",
            "price": 79.99,
            "target_price": 100.0,
            "url": "https://bestbuy.com/test",
            "cashback": {},
        }
        msg = _format_price_alert(item)
        assert "Test Product" in msg
        assert "Best Buy" in msg
        assert "$79.99" in msg

    def test_alert_with_portal_only_cashback(self):
        item = {
            "name": "Test",
            "retailer_name": "Best Buy",
            "price": 100.0,
            "cashback": {
                "best_rate_pct": 5.0,
                "source": "Rakuten",
                "effective_price": 95.0,
            },
        }
        msg = _format_price_alert(item)
        assert "5.0%" in msg
        assert "Rakuten" in msg
        assert "$95.00" in msg

    def test_alert_with_card_and_portal(self):
        item = {
            "name": "Test",
            "retailer_name": "Best Buy",
            "price": 100.0,
            "cashback": {
                "best_rate_pct": 8.0,
                "card": "Chase Freedom Flex",
                "portal": "Rakuten",
                "portal_pct": 3.0,
                "card_bonus_pct": 5.0,
                "source": "Rakuten",
                "effective_price": 92.0,
            },
        }
        msg = _format_price_alert(item)
        assert "Chase Freedom Flex" in msg
        assert "Rakuten" in msg
        assert "8.0%" in msg
        assert "$92.00" in msg


class TestGraphCompilation:
    def test_graph_compiles(self):
        graph = build_price_check_graph()
        compiled = graph.compile()
        assert compiled is not None

    def test_graph_has_all_nodes(self):
        graph = build_price_check_graph()
        compiled = graph.compile()
        node_names = list(compiled.nodes.keys())
        expected = [
            "load_items", "scrape_item", "persist_prices",
            "check_thresholds", "lookup_cashback",
            "format_notifications", "send_notifications",
        ]
        for name in expected:
            assert name in node_names, f"Missing node: {name}"
