"""Tests for database connection and migrations."""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.mark.asyncio
async def test_migrations_create_all_tables(db_conn):
    tables = await db_conn.execute_fetchall(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    names = [t[0] for t in tables]
    assert "retailers" in names
    assert "tracked_items" in names
    assert "price_history" in names
    assert "cashback_rates" in names
    assert "deal_feed_entries" in names
    assert "session_logs" in names


@pytest.mark.asyncio
async def test_view_exists(db_conn):
    views = await db_conn.execute_fetchall(
        "SELECT name FROM sqlite_master WHERE type='view'"
    )
    names = [v[0] for v in views]
    assert "v_latest_prices" in names


@pytest.mark.asyncio
async def test_foreign_keys_enabled(db_conn):
    result = await db_conn.execute_fetchall("PRAGMA foreign_keys")
    assert result[0][0] == 1


@pytest.mark.asyncio
async def test_wal_mode(db_conn):
    result = await db_conn.execute_fetchall("PRAGMA journal_mode")
    assert result[0][0] == "wal"


@pytest.mark.asyncio
async def test_user_version_set(db_conn):
    from lib.db import APP_VERSION
    result = await db_conn.execute_fetchall("PRAGMA user_version")
    assert result[0][0] == APP_VERSION


@pytest.mark.asyncio
async def test_seed_retailers(db_conn):
    from lib.db import seed_retailers

    retailers = [
        {"name": "Test Store", "slug": "test", "base_url": "https://test.com", "scraping_method": "http"},
    ]
    await seed_retailers(db_conn, retailers)

    rows = await db_conn.execute_fetchall("SELECT slug FROM retailers WHERE slug = 'test'")
    assert len(rows) == 1

    # Idempotent: seeding again should not duplicate
    await seed_retailers(db_conn, retailers)
    rows = await db_conn.execute_fetchall("SELECT slug FROM retailers WHERE slug = 'test'")
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_check_constraints(db_conn):
    """Verify CHECK constraints prevent bad data."""
    from lib.db import seed_retailers

    await seed_retailers(db_conn, [
        {"name": "X", "slug": "x", "base_url": "https://x.com", "scraping_method": "api"},
    ])

    # Negative price should fail
    with pytest.raises(Exception):
        await db_conn.execute(
            "INSERT INTO price_history (item_id, retailer_id, price) VALUES (1, 1, -5.0)"
        )
        await db_conn.commit()


@pytest.mark.asyncio
async def test_updated_at_trigger(db_conn):
    from lib.db import seed_retailers

    await seed_retailers(db_conn, [
        {"name": "Y", "slug": "y", "base_url": "https://y.com", "scraping_method": "api"},
    ])

    await db_conn.execute(
        "INSERT INTO tracked_items (name, retailer_id) VALUES ('Test Item', 1)"
    )
    await db_conn.commit()

    rows = await db_conn.execute_fetchall(
        "SELECT created_at, updated_at FROM tracked_items WHERE id = 1"
    )
    original_updated = rows[0]["updated_at"]

    # Small delay to ensure timestamp changes
    import asyncio
    await asyncio.sleep(1.1)

    await db_conn.execute(
        "UPDATE tracked_items SET name = 'Updated Item' WHERE id = 1"
    )
    await db_conn.commit()

    rows = await db_conn.execute_fetchall(
        "SELECT updated_at FROM tracked_items WHERE id = 1"
    )
    assert rows[0]["updated_at"] != original_updated


# ---------------------------------------------------------------------------
# Version 2 migration: product_groups + tracked_items columns
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_v2_product_groups_table(db_conn):
    """Version 2 migration creates product_groups table."""
    tables = await db_conn.execute_fetchall(
        "SELECT name FROM sqlite_master WHERE type='table' AND name = 'product_groups'"
    )
    assert len(tables) == 1


@pytest.mark.asyncio
async def test_v2_tracked_items_has_group_id_and_upc(db_conn):
    """Version 2 adds group_id and upc columns to tracked_items."""
    cols = await db_conn.execute_fetchall("PRAGMA table_info(tracked_items)")
    col_names = [c["name"] for c in cols]
    assert "group_id" in col_names
    assert "upc" in col_names


@pytest.mark.asyncio
async def test_create_product_group(db_conn):
    from lib.db import create_product_group

    gid = await create_product_group("Sony WH-1000XM5", "0195296426481")
    assert gid is not None
    assert gid > 0

    rows = await db_conn.execute_fetchall(
        "SELECT canonical_name, upc FROM product_groups WHERE id = ?", (gid,)
    )
    assert rows[0]["canonical_name"] == "Sony WH-1000XM5"
    assert rows[0]["upc"] == "0195296426481"


@pytest.mark.asyncio
async def test_create_product_group_no_upc(db_conn):
    from lib.db import create_product_group

    gid = await create_product_group("Unknown Product", None)
    rows = await db_conn.execute_fetchall(
        "SELECT upc FROM product_groups WHERE id = ?", (gid,)
    )
    assert rows[0]["upc"] is None


@pytest.mark.asyncio
async def test_get_group_items(db_conn):
    from lib.db import seed_retailers, create_product_group, get_group_items

    await seed_retailers(db_conn, [
        {"name": "Store A", "slug": "a", "base_url": "https://a.com", "scraping_method": "http"},
        {"name": "Store B", "slug": "b", "base_url": "https://b.com", "scraping_method": "http"},
    ])

    gid = await create_product_group("Test Product", "0123456789012")

    # Insert two items in the group, one cancelled
    await db_conn.execute(
        "INSERT INTO tracked_items (name, retailer_id, group_id, upc, status) VALUES (?, 1, ?, ?, 'active')",
        ("Item A", gid, "0123456789012"),
    )
    await db_conn.execute(
        "INSERT INTO tracked_items (name, retailer_id, group_id, upc, status) VALUES (?, 2, ?, ?, 'active')",
        ("Item B", gid, "0123456789012"),
    )
    await db_conn.execute(
        "INSERT INTO tracked_items (name, retailer_id, group_id, upc, status) VALUES (?, 1, ?, ?, 'cancelled')",
        ("Item C", gid, "0123456789012"),
    )
    await db_conn.commit()

    items = await get_group_items(gid)
    assert len(items) == 2  # only active items
    names = {it["name"] for it in items}
    assert names == {"Item A", "Item B"}
