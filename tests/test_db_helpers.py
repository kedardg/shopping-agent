"""Tests for Phase 3 DB helpers."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from lib import db


class TestGetPriceHistoryForChart:
    @pytest.mark.asyncio
    async def test_returns_ordered_history(self, db_conn):
        # Seed a retailer and item
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('Test', 'test', 'https://test.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id) VALUES ('Widget', 'https://test.com/w', 1)"
        )
        # Insert prices out of order
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price, fetched_at) VALUES (1, 1, 30.0, '2026-03-03T00:00:00Z')"
        )
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price, fetched_at) VALUES (1, 1, 25.0, '2026-03-01T00:00:00Z')"
        )
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price, fetched_at) VALUES (1, 1, 28.0, '2026-03-02T00:00:00Z')"
        )
        await db_conn.commit()

        history = await db.get_price_history_for_chart(1)
        assert len(history) == 3
        # Should be oldest first
        assert history[0]["price"] == 25.0
        assert history[2]["price"] == 30.0

    @pytest.mark.asyncio
    async def test_empty_history(self, db_conn):
        history = await db.get_price_history_for_chart(999)
        assert history == []


class TestGetSavingsSummary:
    @pytest.mark.asyncio
    async def test_returns_bought_items(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('Test', 'test', 'https://test.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id, status) VALUES ('Widget', 'https://test.com/w', 1, 'bought')"
        )
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price) VALUES (1, 1, 50.0)"
        )
        await db_conn.execute(
            "INSERT INTO session_logs (item_id, action, final_price) VALUES (1, 'bought', 35.0)"
        )
        await db_conn.commit()

        summary = await db.get_savings_summary(days=30)
        assert len(summary) == 1
        assert summary[0]["final_price"] == 35.0
        assert summary[0]["max_price"] == 50.0

    @pytest.mark.asyncio
    async def test_empty_when_no_purchases(self, db_conn):
        summary = await db.get_savings_summary(days=7)
        assert summary == []
