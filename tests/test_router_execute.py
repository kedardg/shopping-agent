"""Tests for router execute() handlers with actual DB integration."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from router import parse, execute
from lib import db


class TestExecuteHelp:
    @pytest.mark.asyncio
    async def test_help_returns_commands(self, db_conn):
        parsed = parse("/help")
        result = await execute(parsed, chat_id=123)
        assert "/track" in result
        assert "/list" in result
        assert "/status" in result
        assert "/addcard" in result

    @pytest.mark.asyncio
    async def test_help_returns_html(self, db_conn):
        parsed = parse("/help")
        result = await execute(parsed, chat_id=123)
        assert "<b>" in result


class TestExecuteList:
    @pytest.mark.asyncio
    async def test_empty_list(self, db_conn):
        parsed = parse("/list")
        result = await execute(parsed, chat_id=123)
        assert "No items" in result

    @pytest.mark.asyncio
    async def test_list_with_items(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('Test', 'test', 'https://test.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id, status) VALUES ('Widget', 'https://test.com/w', 1, 'active')"
        )
        await db_conn.commit()
        parsed = parse("/list")
        result = await execute(parsed, chat_id=123)
        assert "Widget" in result
        assert "Test" in result

    @pytest.mark.asyncio
    async def test_list_excludes_cancelled(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('R', 'r', 'https://r.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id, status) VALUES ('Active', 'https://r.com/a', 1, 'active')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id, status) VALUES ('Gone', 'https://r.com/g', 1, 'cancelled')"
        )
        await db_conn.commit()
        parsed = parse("/list")
        result = await execute(parsed, chat_id=123)
        assert "Active" in result
        assert "Gone" not in result


class TestExecuteStatus:
    @pytest.mark.asyncio
    async def test_status_missing_id(self, db_conn):
        parsed = parse("/status")
        result = await execute(parsed, chat_id=123)
        assert "Usage" in result

    @pytest.mark.asyncio
    async def test_status_not_found(self, db_conn):
        parsed = parse("/status 999")
        result = await execute(parsed, chat_id=123)
        assert "not found" in result

    @pytest.mark.asyncio
    async def test_status_with_item(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('Test', 'test', 'https://test.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id) VALUES ('Widget', 'https://test.com/w', 1)"
        )
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price) VALUES (1, 1, 49.99)"
        )
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price) VALUES (1, 1, 45.00)"
        )
        await db_conn.commit()
        parsed = parse("/status 1")
        result = await execute(parsed, chat_id=123)
        # May return str or dict (with chart)
        text = result["text"] if isinstance(result, dict) else result
        assert "Widget" in text
        assert "49.99" in text or "$49.99" in text
        assert "2 data points" in text

    @pytest.mark.asyncio
    async def test_status_non_numeric(self, db_conn):
        parsed = parse("/status abc")
        result = await execute(parsed, chat_id=123)
        assert "Usage" in result


class TestExecuteBought:
    @pytest.mark.asyncio
    async def test_bought_marks_item(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('R', 'r', 'https://r.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id) VALUES ('Item', 'https://r.com/i', 1)"
        )
        await db_conn.commit()
        parsed = parse("/bought 1 29.99")
        result = await execute(parsed, chat_id=123)
        assert "bought" in result.lower()
        assert "$29.99" in result

        # Verify DB state
        rows = await db_conn.execute_fetchall(
            "SELECT status FROM tracked_items WHERE id = 1"
        )
        assert rows[0]["status"] == "bought"

        logs = await db_conn.execute_fetchall(
            "SELECT action, final_price FROM session_logs WHERE item_id = 1"
        )
        assert logs[0]["action"] == "bought"
        assert logs[0]["final_price"] == 29.99

    @pytest.mark.asyncio
    async def test_bought_missing_id(self, db_conn):
        parsed = parse("/bought")
        result = await execute(parsed, chat_id=123)
        assert "Usage" in result

    @pytest.mark.asyncio
    async def test_bought_not_found(self, db_conn):
        parsed = parse("/bought 999")
        result = await execute(parsed, chat_id=123)
        assert "not found" in result

    @pytest.mark.asyncio
    async def test_bought_already_bought(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('R', 'r', 'https://r.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id, status) VALUES ('Item', 'https://r.com/i', 1, 'bought')"
        )
        await db_conn.commit()
        parsed = parse("/bought 1")
        result = await execute(parsed, chat_id=123)
        assert "already" in result.lower()


class TestExecuteCancel:
    @pytest.mark.asyncio
    async def test_cancel_stops_tracking(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('R', 'r', 'https://r.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id) VALUES ('Item', 'https://r.com/i', 1)"
        )
        await db_conn.commit()
        parsed = parse("/cancel 1")
        result = await execute(parsed, chat_id=123)
        assert "Stopped" in result

        rows = await db_conn.execute_fetchall(
            "SELECT status FROM tracked_items WHERE id = 1"
        )
        assert rows[0]["status"] == "cancelled"

    @pytest.mark.asyncio
    async def test_cancel_missing_id(self, db_conn):
        parsed = parse("/cancel")
        result = await execute(parsed, chat_id=123)
        assert "Usage" in result

    @pytest.mark.asyncio
    async def test_cancel_not_found(self, db_conn):
        parsed = parse("/cancel 999")
        result = await execute(parsed, chat_id=123)
        assert "not found" in result


class TestExecuteSetThreshold:
    @pytest.mark.asyncio
    async def test_set_threshold(self, db_conn):
        await db_conn.execute(
            "INSERT INTO retailers (name, slug, base_url) VALUES ('R', 'r', 'https://r.com')"
        )
        await db_conn.execute(
            "INSERT INTO tracked_items (name, url, retailer_id) VALUES ('Item', 'https://r.com/i', 1)"
        )
        await db_conn.commit()
        parsed = parse("/setthreshold 1 15%")
        result = await execute(parsed, chat_id=123)
        assert "15" in result

        rows = await db_conn.execute_fetchall(
            "SELECT threshold_pct FROM tracked_items WHERE id = 1"
        )
        assert rows[0]["threshold_pct"] == 15.0

    @pytest.mark.asyncio
    async def test_set_threshold_invalid_pct(self, db_conn):
        parsed = parse("/setthreshold 1 abc")
        result = await execute(parsed, chat_id=123)
        assert "number" in result.lower()

    @pytest.mark.asyncio
    async def test_set_threshold_out_of_range(self, db_conn):
        parsed = parse("/setthreshold 1 0")
        result = await execute(parsed, chat_id=123)
        assert "between" in result.lower()

    @pytest.mark.asyncio
    async def test_set_threshold_missing_args(self, db_conn):
        parsed = parse("/setthreshold")
        result = await execute(parsed, chat_id=123)
        assert "Usage" in result


class TestExecuteDeals:
    @pytest.mark.asyncio
    async def test_deals_empty(self, db_conn):
        parsed = parse("/deals")
        result = await execute(parsed, chat_id=123)
        assert "No deals" in result

    @pytest.mark.asyncio
    async def test_deals_with_entries(self, db_conn):
        await db_conn.execute(
            """INSERT INTO deal_feed_entries (source, title, url, price, score, fetched_at)
               VALUES ('slickdeals', 'Great Deal', 'https://example.com/deal', 29.99, 80.0,
                       strftime('%Y-%m-%dT%H:%M:%SZ','now'))"""
        )
        await db_conn.commit()
        parsed = parse("/deals")
        result = await execute(parsed, chat_id=123)
        assert "Great Deal" in result
        assert "Top Deals" in result


class TestExecuteUnknown:
    @pytest.mark.asyncio
    async def test_unknown_command(self, db_conn):
        parsed = parse("/foobar")
        result = await execute(parsed, chat_id=123)
        assert "Unknown" in result
        assert "/help" in result
