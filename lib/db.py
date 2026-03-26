"""SQLite connection manager with PRAGMA enforcement and user_version migrations."""

import os
import aiosqlite

_conn: aiosqlite.Connection | None = None

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "shopping.db")


async def get_connection(db_path: str | None = None) -> aiosqlite.Connection:
    """Get or create the shared aiosqlite connection.

    PRAGMAs are set per-connection (especially foreign_keys which is OFF by default).
    """
    global _conn
    if _conn is None:
        path = db_path or DB_PATH
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _conn = await aiosqlite.connect(path)
        _conn.row_factory = aiosqlite.Row
        # PRAGMAs must be set per-connection, not in migration SQL
        await _conn.execute("PRAGMA journal_mode = WAL")
        await _conn.execute("PRAGMA synchronous = NORMAL")
        await _conn.execute("PRAGMA busy_timeout = 5000")
        await _conn.execute("PRAGMA cache_size = -32000")      # 32 MB
        await _conn.execute("PRAGMA mmap_size = 268435456")     # 256 MB
        await _conn.execute("PRAGMA temp_store = MEMORY")
        await _conn.execute("PRAGMA foreign_keys = ON")
    return _conn


async def close_connection() -> None:
    """Close the shared connection."""
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


# ---------------------------------------------------------------------------
# Migration system using PRAGMA user_version
# ---------------------------------------------------------------------------

MIGRATIONS: list[list[str]] = [
    # Version 1: Initial schema
    [
        # -- Retailers --
        """CREATE TABLE retailers (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL UNIQUE,
            slug            TEXT NOT NULL UNIQUE,
            base_url        TEXT NOT NULL,
            scraping_method TEXT NOT NULL DEFAULT 'api'
                            CHECK(scraping_method IN ('api','http','playwright')),
            created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""",

        # -- Tracked items --
        """CREATE TABLE tracked_items (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            url             TEXT,
            product_id      TEXT,
            retailer_id     INTEGER NOT NULL REFERENCES retailers(id),
            target_price    REAL CHECK(target_price IS NULL OR target_price > 0),
            threshold_pct   REAL NOT NULL DEFAULT 10.0
                            CHECK(threshold_pct > 0 AND threshold_pct <= 100),
            status          TEXT NOT NULL DEFAULT 'active'
                            CHECK(status IN ('active','paused','bought','cancelled')),
            category        TEXT,
            notes           TEXT,
            created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""",
        "CREATE INDEX idx_items_status ON tracked_items(status)",
        "CREATE INDEX idx_items_retailer ON tracked_items(retailer_id)",

        # Trigger: auto-update updated_at
        """CREATE TRIGGER trg_items_updated_at
        AFTER UPDATE ON tracked_items
        FOR EACH ROW
        BEGIN
            UPDATE tracked_items SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')
            WHERE id = OLD.id;
        END""",

        # -- Price history --
        """CREATE TABLE price_history (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id         INTEGER NOT NULL REFERENCES tracked_items(id) ON DELETE RESTRICT,
            retailer_id     INTEGER NOT NULL REFERENCES retailers(id),
            price           REAL NOT NULL CHECK(price >= 0),
            currency        TEXT NOT NULL DEFAULT 'USD',
            in_stock        INTEGER NOT NULL DEFAULT 1,
            sale_price      REAL CHECK(sale_price IS NULL OR sale_price >= 0),
            fetched_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""",
        "CREATE INDEX idx_ph_item_time ON price_history(item_id, fetched_at DESC)",
        # Covering index for window-function view
        """CREATE INDEX idx_ph_covering ON price_history(
            item_id, retailer_id, fetched_at DESC,
            price, in_stock, sale_price
        )""",

        # -- Cashback rates --
        """CREATE TABLE cashback_rates (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            retailer_name   TEXT NOT NULL,
            source          TEXT NOT NULL,
            rate_pct        REAL NOT NULL CHECK(rate_pct >= 0 AND rate_pct <= 100),
            rate_type       TEXT NOT NULL DEFAULT 'cashback'
                            CHECK(rate_type IN ('cashback','points_per_dollar','fixed')),
            last_updated    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            UNIQUE(retailer_name, source)
        )""",

        # -- Deal feed entries --
        """CREATE TABLE deal_feed_entries (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            source          TEXT NOT NULL,
            title           TEXT NOT NULL,
            url             TEXT NOT NULL UNIQUE,
            price           REAL CHECK(price IS NULL OR price >= 0),
            original_price  REAL CHECK(original_price IS NULL OR original_price >= 0),
            discount_pct    REAL CHECK(discount_pct IS NULL OR (discount_pct >= 0 AND discount_pct <= 100)),
            category        TEXT,
            score           REAL DEFAULT 0,
            extra_data      JSON,
            posted_at       TEXT,
            fetched_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
            sent_to_user    INTEGER NOT NULL DEFAULT 0
        )""",
        "CREATE INDEX idx_deals_unsent ON deal_feed_entries(sent_to_user) WHERE sent_to_user = 0",

        # -- Session logs --
        """CREATE TABLE session_logs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id         INTEGER NOT NULL REFERENCES tracked_items(id),
            action          TEXT NOT NULL CHECK(action IN ('bought','cancelled','note')),
            final_price     REAL CHECK(final_price IS NULL OR final_price >= 0),
            cashback_earned REAL CHECK(cashback_earned IS NULL OR cashback_earned >= 0),
            cashback_source TEXT,
            card_used       TEXT,
            notes           TEXT,
            timestamp       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""",

        # -- Latest price view (ROW_NUMBER window function) --
        """CREATE VIEW v_latest_prices AS
        SELECT
            item_id, price, in_stock, sale_price, fetched_at,
            name, target_price, threshold_pct, status,
            retailer_name, retailer_slug
        FROM (
            SELECT
                ph.item_id, ph.price, ph.in_stock, ph.sale_price, ph.fetched_at,
                ti.name, ti.target_price, ti.threshold_pct, ti.status,
                r.name  AS retailer_name,
                r.slug  AS retailer_slug,
                ROW_NUMBER() OVER (
                    PARTITION BY ph.item_id, ph.retailer_id
                    ORDER BY ph.fetched_at DESC
                ) AS rn
            FROM price_history ph
            JOIN tracked_items ti ON ph.item_id = ti.id
            JOIN retailers r ON ph.retailer_id = r.id
        )
        WHERE rn = 1""",
    ],

    # Version 2: Cross-retailer price comparison (product groups)
    [
        """CREATE TABLE product_groups (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_name  TEXT NOT NULL,
            upc             TEXT,
            created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
        )""",
        "CREATE INDEX idx_pg_upc ON product_groups(upc) WHERE upc IS NOT NULL",

        "ALTER TABLE tracked_items ADD COLUMN group_id INTEGER REFERENCES product_groups(id)",
        "ALTER TABLE tracked_items ADD COLUMN upc TEXT",
        "CREATE INDEX idx_items_group ON tracked_items(group_id) WHERE group_id IS NOT NULL",
        "CREATE INDEX idx_items_upc ON tracked_items(upc) WHERE upc IS NOT NULL",
    ],
]

APP_VERSION = len(MIGRATIONS)


async def run_migrations(conn: aiosqlite.Connection) -> None:
    """Apply pending migrations using PRAGMA user_version."""
    row = await conn.execute_fetchall("PRAGMA user_version")
    current = row[0][0]
    if current >= APP_VERSION:
        return
    await conn.execute("BEGIN EXCLUSIVE")
    try:
        for stmts in MIGRATIONS[current:]:
            for stmt in stmts:
                await conn.execute(stmt)
        await conn.execute(f"PRAGMA user_version = {APP_VERSION}")
        await conn.commit()
    except Exception:
        await conn.rollback()
        raise


async def seed_retailers(conn: aiosqlite.Connection, retailers: list[dict]) -> None:
    """Insert retailer records from config/retailers.json if not already present."""
    for r in retailers:
        await conn.execute(
            "INSERT OR IGNORE INTO retailers (name, slug, base_url, scraping_method) VALUES (?, ?, ?, ?)",
            (r["name"], r["slug"], r["base_url"], r["scraping_method"]),
        )
    await conn.commit()


# ---------------------------------------------------------------------------
# Query helpers used by graphs and router
# ---------------------------------------------------------------------------

async def get_active_items() -> list[dict]:
    """Load all active tracked items with retailer info."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT ti.id, ti.name, ti.url, ti.product_id, ti.target_price,
                  ti.threshold_pct, ti.retailer_id, ti.group_id, ti.upc,
                  r.slug as retailer_slug, r.name as retailer_name
           FROM tracked_items ti
           JOIN retailers r ON ti.retailer_id = r.id
           WHERE ti.status = 'active'"""
    )
    return [dict(r) for r in rows]


async def create_product_group(name: str, upc: str | None) -> int:
    """Create or reuse a product group by UPC and return its ID."""
    conn = await get_connection()
    if upc:
        existing = await conn.execute_fetchall(
            "SELECT id FROM product_groups WHERE upc = ?", (upc,)
        )
        if existing:
            return existing[0][0]
    cursor = await conn.execute(
        "INSERT INTO product_groups (canonical_name, upc) VALUES (?, ?)",
        (name, upc),
    )
    await conn.commit()
    return cursor.lastrowid


async def get_group_items(group_id: int) -> list[dict]:
    """Load all active tracked items in a product group with retailer info."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT ti.id, ti.name, ti.url, ti.product_id, ti.retailer_id,
                  ti.group_id, ti.upc, ti.status,
                  r.slug as retailer_slug, r.name as retailer_name
           FROM tracked_items ti
           JOIN retailers r ON ti.retailer_id = r.id
           WHERE ti.group_id = ? AND ti.status = 'active'""",
        (group_id,),
    )
    return [dict(r) for r in rows]


async def insert_price_history(result: dict) -> None:
    """Insert a single price history record from scraper output."""
    conn = await get_connection()
    await conn.execute(
        """INSERT INTO price_history (item_id, retailer_id, price, in_stock, sale_price)
           VALUES (?, ?, ?, ?, ?)""",
        (
            result["item_id"],
            result.get("retailer_id"),
            result["price"],
            1 if result.get("in_stock", True) else 0,
            result.get("sale_price"),
        ),
    )
    await conn.commit()


async def get_price_history_max(item_id: int) -> float | None:
    """Get historical max price for threshold comparison."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        "SELECT MAX(price) as max_price FROM price_history WHERE item_id = ?",
        (item_id,),
    )
    if rows and rows[0]["max_price"] is not None:
        return float(rows[0]["max_price"])
    return None


async def get_cashback_rates(retailer_name: str) -> list[dict]:
    """Get all cashback rates for a retailer."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        "SELECT source, rate_pct, rate_type FROM cashback_rates WHERE retailer_name = ?",
        (retailer_name,),
    )
    return [dict(r) for r in rows]


async def get_price_history_for_chart(item_id: int, limit: int = 100) -> list[dict]:
    """Get price history for chart generation, oldest first."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT price, fetched_at FROM price_history
           WHERE item_id = ? ORDER BY fetched_at ASC LIMIT ?""",
        (item_id, limit),
    )
    return [dict(r) for r in rows]


async def get_savings_summary(days: int = 7) -> list[dict]:
    """Get bought items with savings for weekly summary."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT sl.item_id, sl.final_price, sl.timestamp,
                  ti.name, r.name as retailer_name,
                  (SELECT MAX(price) FROM price_history WHERE item_id = sl.item_id) as max_price,
                  (SELECT MIN(price) FROM price_history WHERE item_id = sl.item_id) as min_price
           FROM session_logs sl
           JOIN tracked_items ti ON sl.item_id = ti.id
           JOIN retailers r ON ti.retailer_id = r.id
           WHERE sl.action = 'bought'
             AND sl.timestamp >= datetime('now', ?)
           ORDER BY sl.timestamp DESC""",
        (f"-{days} days",),
    )
    return [dict(r) for r in rows]


async def upsert_cashback_rate(
    retailer_name: str, source: str, rate_pct: float, rate_type: str = "cashback"
) -> None:
    """Insert or update a cashback rate (UPSERT on retailer_name + source)."""
    conn = await get_connection()
    await conn.execute(
        """INSERT INTO cashback_rates (retailer_name, source, rate_pct, rate_type, last_updated)
           VALUES (?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ','now'))
           ON CONFLICT(retailer_name, source) DO UPDATE SET
               rate_pct = excluded.rate_pct,
               rate_type = excluded.rate_type,
               last_updated = excluded.last_updated""",
        (retailer_name, source, rate_pct, rate_type),
    )
    await conn.commit()
