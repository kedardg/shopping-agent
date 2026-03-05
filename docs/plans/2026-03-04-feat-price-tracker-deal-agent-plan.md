---
title: "feat: Personal AI Price Tracker & Deal-Finding Agent"
type: feat
status: active
date: 2026-03-04
origin: docs/brainstorms/2026-03-04-price-tracker-agent-brainstorm.md
---

## Enhancement Summary

**Deepened on:** 2026-03-05
**Sections enhanced:** 12
**Research agents used:** Python code review, Architecture review, Performance review, Security review, Agent architecture review, Data integrity review, Simplicity review, Pattern recognition review, Web scraping best practices research, SQLite async best practices research

### Critical Bugs Found in Original Plan

1. **Price persistence missing from graph** -- `scrape_item` results are never written to `price_history`. The graph goes directly from fan-in to `check_thresholds` without a `persist_prices` node. The core function of the price tracker (building price history) was broken. *(Pattern Recognition reviewer)*
2. **`send_notifications` node missing** -- Graph ends at `format_notifications` but never actually sends messages via Telegram. *(Agent Architecture, Pattern Recognition reviewers)*
3. **PTB dual-dispatch conflict** -- `main.py` registers `CommandHandler` for each command AND routes through `router.py`, causing double handling. *(Pattern Recognition reviewer)*

### Key Improvements

1. Added `persist_prices` and `send_notifications` nodes to price_check_graph
2. Defined `ScrapeItemState` TypedDict for Send targets (LangGraph requirement)
3. Added `fetch_price_safe()` error-handling wrapper -- scrapers MUST NOT raise exceptions (superstep semantics)
4. Fixed PTB entry point to use router-only dispatch (no CommandHandler per command)
5. Replaced global mutable state with `application.bot_data`
6. Added `scrapers/registry.py` with explicit `get_scraper()` implementation
7. Replaced `v_latest_prices` correlated subquery with ROW_NUMBER() window function + covering index
8. Added CHECK constraints, composite indexes, updated_at trigger, and RESTRICT cascade to schema
9. Added PRAGMA enforcement per-connection in `lib/db.py` (not just in migrations)
10. Added `PRAGMA user_version` migration strategy (replaces file-based migrations)
11. Removed redundant shell scripts -- PTB JobQueue handles all scheduling
12. Added security checklist: `.gitignore` before first commit, chat ID allowlist, input validation
13. Recommended Patchright over vanilla Playwright for anti-detection
14. Resolved retry layer: LangGraph `RetryPolicy` only, removed `tenacity` dependency

### New Considerations Discovered

- **LangGraph superstep transactional semantics**: If ANY branch in a `Send` fan-out raises an exception, the ENTIRE superstep errors and ALL results are lost. Scrapers must catch all exceptions internally.
- **feedparser is synchronous**: Must use `asyncio.to_thread()` in async context, or fetch with httpx and parse bytes.
- **SQLite PRAGMA foreign_keys must be set per-connection**, not just in migration SQL. Without it, FK constraints are silently ignored.
- **Memory projection**: ~9.7-10.9GB peak with Ollama + Playwright + bot. Workable on 16GB but tight.
- **RSS conditional GET**: ETag/If-Modified-Since headers can skip unchanged feeds entirely.

---

# Personal AI Price Tracker & Deal-Finding Agent

## Overview

A personal Telegram bot that tracks prices across 9 mainstream US retailers, optimizes cashback stacking across credit cards and shopping portals, and surfaces deals from Reddit, Slickdeals, and RSS feeds. Built as an OpenClaw skill on a Mac Mini M4 (16GB), following the established patterns from the sibling `openclaw-research` system.

The architecture uses a **hybrid router + LangGraph** design: a deterministic `router.py` handles Telegram command dispatch (proven pattern from `openclaw-research`), while LangGraph StateGraphs orchestrate complex multi-step pipelines like parallel retailer scraping and price-alert workflows.

(See brainstorm: `docs/brainstorms/2026-03-04-price-tracker-agent-brainstorm.md`)

---

## Problem Statement

Manually checking prices across retailers, comparing cashback portal rates, and monitoring deal feeds is tedious and error-prone. Existing solutions (Honey, Capital One Shopping, CamelCamelCamel) are browser-only, don't optimize cashback stacking across cards, and don't aggregate deal feeds into a single digest. A personal Telegram bot solves this by running 24/7 on a home server, proactively alerting on price drops with the optimal card+portal combination for each purchase.

---

## Resolved Open Questions from Brainstorm

These were flagged as open during brainstorming. Research during planning resolved them:

### 1. LangGraph Graph Boundaries

**Resolved:** Two LangGraph graphs, everything else stays in the router.

| Component | Orchestration | Why |
|-----------|--------------|-----|
| `/track`, `/list`, `/status`, `/bought`, `/cancel`, `/setthreshold` | Router (direct) | Simple DB queries, no multi-step logic |
| `/addcard` | Router + ConversationHandler | Multi-step but sequential, PTB handles natively |
| `/deals` | Router (trigger) | Fetches cached digest or triggers deal graph |
| Price check cycle (cron) | **LangGraph graph: `price_check_graph`** | Parallel fan-out to retailers, checkpoint recovery, threshold check, cashback lookup, notification |
| Deal aggregation (cron) | **LangGraph graph: `deal_feed_graph`** | Multiple RSS sources, dedup, Ollama classification, digest formatting |

**Why LangGraph for these two flows:**
- **Parallel scraping**: LangGraph's `Send` API fan-out lets each retailer scrape run concurrently with individual `RetryPolicy` per node. If Amazon's scraper fails, Best Buy's results are still checkpointed.
- **Crash recovery**: A 10-minute scraping cycle that crashes at retailer #7 resumes from retailer #7, not #1.
- **Clean separation**: Each retailer scraper is a self-contained node with its own error handling.

#### Research Insights

**Superstep transactional semantics (CRITICAL):** LangGraph's `Send` fan-out uses superstep execution. If ANY branch raises an unhandled exception, the ENTIRE superstep fails and ALL results (including successful scrapes) are lost. This means scrapers **MUST NOT raise exceptions** -- they must catch internally and return error dicts. See the `fetch_price_safe()` wrapper in the Price Check Graph section. *(Architecture, Performance, Agent Architecture reviewers)*

**Simplicity trade-off:** One reviewer argued LangGraph is overkill for this use case and `asyncio.gather` could replace both graphs with ~465 fewer lines of code. However, the checkpointing, crash recovery, and per-node retry policies provide genuine value for a 10-minute scraping cycle that touches 9 external services. The LangGraph choice stands, but should be re-evaluated if the implementation feels overly complex during Phase 1. *(Simplicity reviewer)*

### 2. Chrome Extension Approach for Amazon

**Resolved: NOT viable.** Research found:
- Keepa renders price history on `<canvas>` elements -- no structured data extractable from DOM
- Keepa communicates via WebSocket to `dyn.keepa.com` with deflate-compressed JSON -- `page.route()` cannot intercept WebSocket traffic
- CDP interception of extension service worker targets is not cleanly supported by Playwright
- No public GitHub projects successfully automate Keepa extension data extraction

**Revised Amazon strategy:**
1. **Current prices**: Direct Playwright scraping of Amazon product pages (extract price from rendered DOM). Build own price history over time.
2. **Historical prices (optional)**: Keepa API at minimum tier (~$21/month) for deep history. Defer until system proves its value.

#### Research Insights

**Use Patchright instead of vanilla Playwright for Amazon.** Amazon uses proprietary anti-bot detection (not Cloudflare). [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) is a patched fork of Playwright that fixes critical CDP (Chrome DevTools Protocol) leaks by using isolated ExecutionContexts instead of `Runtime.enable`. It's a drop-in replacement -- just change `from playwright.async_api import async_playwright` to `from patchright.async_api import async_playwright`. *(Web scraping research agent)*

### 3. Ollama Model Selection

**Resolved: Llama 3.1 8B (4-bit quantized, ~4.5GB RAM).** Balances classification quality vs. RAM on Mac Mini with other services running. Phi-3 Mini (3.8B, ~2GB) is the fallback if RAM pressure is an issue. For deal classification tasks (structured extraction from short text), 8B models are more than sufficient.

#### Research Insights

**Memory projection:** Peak memory with all services: Ollama ~4.5GB + Playwright ~1-2GB per context + Python process ~500MB + research bot ~2GB + OS ~2GB = ~10-11GB. This leaves ~5GB headroom on 16GB. Use fresh Playwright browser contexts (not persistent) to avoid memory accumulation. *(Performance reviewer)*

### 4. Target Redsky API Key

**Unresolved: try-and-fallback.** The key `9f36aeafbe60771e321a7cc95a78140772ab3e96` may or may not still work. Implementation should try Redsky first, fall back to `TGT_DATA` HTML extraction, then fall back to RedCircle API ($15/month) if both fail.

---

## Technical Approach

### Architecture

```
User (Telegram)
  |
  +-- all messages --> main.py handle_message() --> router.parse()
  |     --> {handled: true} --> reply with response
  |     --> {handled: false} --> "Try /help"
  |
  +-- /addcard --> PTB ConversationHandler (multi-step, bypasses router)
  |
Cron (PTB JobQueue, every 3 hours):
  price_check_graph --> fan-out to retailer scrapers --> persist prices
    --> threshold check --> cashback lookup --> format alerts
    --> send via Telegram
  |
Cron (PTB JobQueue, daily 2 PM PST):
  deal_feed_graph --> RSS feeds + Woot API --> dedup --> Ollama classify
    --> format digest --> send via Telegram
  |
Cron (PTB JobQueue, daily 6 AM UTC):
  cashback_refresh --> Cashback Monitor (Playwright) + Rakuten --> SQLite
```

#### Research Insights

**Removed shell script wrappers.** The original plan had `scripts/price_pipeline.sh`, `scripts/deal_pipeline.sh`, and `scripts/cashback_refresh.sh` as cron wrappers. These are redundant -- PTB's built-in JobQueue already handles scheduling, runs in the same async event loop, and has direct access to `context.bot` for sending messages. Shell scripts would require a separate Python invocation and lose access to the bot's event loop. *(Simplicity, Architecture reviewers)*

**Single dispatch path.** All Telegram messages flow through one `MessageHandler` that calls `router.parse()`. No `CommandHandler` registrations per command (which would conflict with the router). Only exception: `ConversationHandler` for `/addcard` which PTB handles natively. *(Pattern Recognition reviewer)*

### Repository Structure

```
openclaw-shopping/
+-- CLAUDE.md                       # Project reference (adapt from openclaw-research)
+-- router.py                       # Deterministic Telegram command router
+-- main.py                         # Telegram bot entry point (PTB Application)
|
+-- graphs/                         # LangGraph state graphs
|   +-- price_check.py              # Parallel retailer scraping + alerts
|   +-- deal_feed.py                # RSS aggregation + classification
|   +-- state.py                    # Shared TypedDict state definitions
|
+-- scrapers/                       # Per-retailer scraping modules
|   +-- base.py                     # Abstract base scraper (HTTP-only)
|   +-- browser.py                  # Browser-based scraper base (Patchright)
|   +-- registry.py                 # get_scraper() dispatch + lifecycle
|   +-- bestbuy.py                  # Best Buy Developer API
|   +-- woot.py                     # Woot Developer API
|   +-- amazon.py                   # Patchright DOM extraction
|   +-- walmart.py                  # __NEXT_DATA__ extraction
|   +-- target.py                   # Redsky API + TGT_DATA fallback
|   +-- ulta.py                     # httpx + BeautifulSoup
|   +-- newegg.py                   # Patchright + anti-bot
|   +-- costco.py                   # Third-party API (Phase 3)
|   +-- samsclub.py                 # Third-party API (Phase 3)
|
+-- cashback/                       # Cashback optimization
|   +-- monitor_scraper.py          # Cashback Monitor Patchright scraper
|   +-- optimizer.py                # Effective price calculator
|   +-- rakuten.py                  # Rakuten rate scraper
|
+-- deals/                          # Deal feed aggregation
|   +-- rss_fetcher.py              # feedparser-based RSS polling
|   +-- classifier.py               # Ollama deal classification
|   +-- dedup.py                    # URL-based deduplication
|
+-- lib/                            # Shared utilities (adapted from openclaw-research)
|   +-- __init__.py                 # Re-exports
|   +-- file_utils.py               # Atomic JSON I/O with file locking
|   +-- url_utils.py                # Product URL parsing + retailer detection
|   +-- db.py                       # SQLite connection + PRAGMA + migration manager
|   +-- log_utils.py                # Structured JSON logging
|   +-- telegram_utils.py           # Message formatting, splitting, inline keyboards
|
+-- config/                         # Configuration
|   +-- retailers.json              # Retailer definitions + API config + MCC category
|   +-- credit_cards.json           # User's credit card profiles (GITIGNORED)
|   +-- feeds.json                  # RSS feed URLs + subreddits
|
+-- data/                           # Runtime data (gitignored)
|   +-- shopping.db                 # SQLite database
|   +-- checkpoints.db              # LangGraph checkpoint store
|   +-- backups/                    # Weekly VACUUM INTO snapshots
|
+-- scripts/                        # Maintenance scripts
|   +-- db_maintenance.sh           # Weekly VACUUM + ANALYZE + prune
|
+-- skills/                         # OpenClaw skill definitions
|   +-- shopping-tracker/           # Main shopping skill
|       +-- SKILL.md
|
+-- tests/                          # Test suite
|   +-- conftest.py                 # Shared fixtures
|   +-- test_router.py
|   +-- test_scrapers/
|   +-- test_cashback.py
|   +-- test_deals.py
|   +-- test_db.py
|
+-- docs/                           # Documentation
|   +-- brainstorms/
|   +-- plans/
|
+-- .env                            # Environment variables (gitignored)
+-- .env.example                    # Template
+-- requirements.txt                # Python dependencies
+-- pyproject.toml                  # pytest config
+-- .gitignore                      # MUST be created before first commit
```

#### Research Insights

**Changes from original structure:**
- **Added `scrapers/registry.py`**: The original plan called `get_scraper()` but never defined it. This module provides the explicit registry mapping retailer slugs to scraper classes, plus lifecycle management (init/close). *(Pattern Recognition reviewer)*
- **Added `scrapers/browser.py`**: Separate base class for Patchright-based scrapers (Amazon, Newegg). These don't need an httpx client. The original `BaseScraper` gave every scraper an httpx client regardless. *(Pattern Recognition reviewer)*
- **Removed `templates/` directory**: Premature for Phase 1. F-strings in `telegram_utils.py` suffice. Add templates only if message formatting becomes complex. *(Simplicity reviewer)*
- **Removed `config/categories.json`**: Redundant. Each retailer's MCC category is already in `config/retailers.json` as `mcc_category`. *(Simplicity reviewer)*
- **Removed shell scripts** except `db_maintenance.sh`: PTB JobQueue handles price check, deal feed, and cashback refresh scheduling. Only weekly maintenance needs a shell script (run by system cron). *(Simplicity, Architecture reviewers)*
- **Added `config/credit_cards.json` to gitignore**: Contains personal financial data. *(Security reviewer)*

### Database Schema

SQLite with WAL mode. Enhanced from brainstorm with CHECK constraints, composite indexes, and window-function view.

```sql
-- Applied via lib/db.py PRAGMA user_version migration system (see Research Insights below)

-- PRAGMAs (set per-connection in lib/db.py, NOT here)
-- PRAGMA journal_mode = WAL;
-- PRAGMA foreign_keys = ON;
-- etc.

CREATE TABLE retailers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    slug            TEXT NOT NULL UNIQUE,
    base_url        TEXT NOT NULL,
    scraping_method TEXT NOT NULL DEFAULT 'api'
                    CHECK(scraping_method IN ('api','http','playwright')),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

CREATE TABLE tracked_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    url             TEXT,
    product_id      TEXT,  -- ASIN, SKU, TCIN, etc.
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
);
CREATE INDEX idx_items_status ON tracked_items(status);
CREATE INDEX idx_items_retailer ON tracked_items(retailer_id);

-- Trigger to auto-update updated_at
CREATE TRIGGER trg_items_updated_at
AFTER UPDATE ON tracked_items
FOR EACH ROW
BEGIN
    UPDATE tracked_items SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')
    WHERE id = OLD.id;
END;

CREATE TABLE price_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES tracked_items(id) ON DELETE RESTRICT,
    retailer_id     INTEGER NOT NULL REFERENCES retailers(id),
    price           REAL NOT NULL CHECK(price >= 0),
    currency        TEXT NOT NULL DEFAULT 'USD',
    in_stock        INTEGER NOT NULL DEFAULT 1,
    sale_price      REAL CHECK(sale_price IS NULL OR sale_price >= 0),
    fetched_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_ph_item_time ON price_history(item_id, fetched_at DESC);
-- Composite index for latest-price queries and covering index for window function
CREATE INDEX idx_ph_covering ON price_history(
    item_id, retailer_id, fetched_at DESC,
    price, in_stock, sale_price
);

CREATE TABLE cashback_rates (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    retailer_name   TEXT NOT NULL,
    source          TEXT NOT NULL,
    rate_pct        REAL NOT NULL CHECK(rate_pct >= 0 AND rate_pct <= 100),
    rate_type       TEXT NOT NULL DEFAULT 'cashback'
                    CHECK(rate_type IN ('cashback','points_per_dollar','fixed')),
    last_updated    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    UNIQUE(retailer_name, source)
);

CREATE TABLE deal_feed_entries (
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
);
CREATE INDEX idx_deals_unsent ON deal_feed_entries(sent_to_user) WHERE sent_to_user = 0;

CREATE TABLE session_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id         INTEGER NOT NULL REFERENCES tracked_items(id),
    action          TEXT NOT NULL CHECK(action IN ('bought','cancelled','note')),
    final_price     REAL CHECK(final_price IS NULL OR final_price >= 0),
    cashback_earned REAL CHECK(cashback_earned IS NULL OR cashback_earned >= 0),
    cashback_source TEXT,
    card_used       TEXT,
    notes           TEXT,
    timestamp       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- Latest price per item using window function (replaces correlated subquery)
CREATE VIEW v_latest_prices AS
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
WHERE rn = 1;
```

Credit card profiles stored in `config/credit_cards.json` (gitignored):

```json
[
  {
    "card_name": "Chase Sapphire Preferred",
    "issuer": "chase",
    "base_earn_rate": 1.0,
    "category_bonuses": {"dining": 3.0, "travel": 2.0, "streaming": 3.0},
    "portal_name": "chase_shopping",
    "point_value_cents": 1.25,
    "notes": "Transfer partners for higher value"
  }
]
```

Retailer definitions in `config/retailers.json`:

```json
[
  {
    "name": "Best Buy",
    "slug": "bestbuy",
    "base_url": "https://www.bestbuy.com",
    "scraping_method": "api",
    "url_patterns": ["bestbuy.com/site/"],
    "product_id_regex": "skuId=(\\d+)",
    "mcc_category": "electronics",
    "api_config": {
      "base_url": "https://api.bestbuy.com/v1",
      "rate_limit_per_sec": 5
    }
  },
  {
    "name": "Amazon",
    "slug": "amazon",
    "base_url": "https://www.amazon.com",
    "scraping_method": "playwright",
    "url_patterns": ["amazon.com/dp/", "amazon.com/gp/product/"],
    "product_id_regex": "/(?:dp|gp/product)/([A-Z0-9]{10})",
    "mcc_category": "general"
  }
]
```

#### Research Insights

**Schema changes from original:**
- **`ON DELETE RESTRICT`** on `price_history.item_id` (was CASCADE). CASCADE allows accidental bulk data loss -- deleting a tracked_item would silently destroy all price history. RESTRICT forces explicit cleanup. *(Data Integrity reviewer)*
- **CHECK constraints** on all price/percentage columns. Prevents negative prices and >100% percentages from corrupted scraper data. *(Data Integrity reviewer)*
- **`rate_type` NOT NULL DEFAULT** (was nullable). The CHECK constraint already requires a value, so nullable was contradictory. *(Data Integrity reviewer)*
- **`session_logs.item_id` NOT NULL** (was nullable). Orphaned session logs have no value. *(Data Integrity reviewer)*
- **`updated_at` trigger** on `tracked_items`. Without this, `updated_at` never changes after INSERT. *(Data Integrity reviewer)*
- **`v_latest_prices` rewritten** with `ROW_NUMBER()` window function. The original correlated subquery runs a sub-SELECT for every row in price_history. The window function scans the covering index once. At 150K rows, this is the difference between <1ms and potentially seconds. *(Data Integrity, Performance reviewers; SQLite research agent)*
- **Covering index** `idx_ph_covering` includes projected columns (price, in_stock, sale_price) so the window function never touches the table itself. *(SQLite research agent)*

**Migration strategy -- `PRAGMA user_version`:**

```python
# lib/db.py -- Migration system (no Alembic needed)

MIGRATIONS: list[list[str]] = [
    # Version 1: Initial schema (all CREATE TABLE/INDEX/VIEW/TRIGGER statements above)
    [ "...", ],
    # Version 2: Future migration example
    # [ "ALTER TABLE tracked_items ADD COLUMN image_url TEXT", ],
]

APP_VERSION = len(MIGRATIONS)

async def run_migrations(conn: aiosqlite.Connection) -> None:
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
```

This is simpler than file-based migrations and sufficient for a single-user SQLite app. *(SQLite research agent)*

**PRAGMA enforcement -- per-connection in `lib/db.py`:**

```python
# lib/db.py -- Connection manager

_conn: aiosqlite.Connection | None = None

async def get_connection() -> aiosqlite.Connection:
    global _conn
    if _conn is None:
        _conn = await aiosqlite.connect("data/shopping.db")
        _conn.row_factory = aiosqlite.Row
        await _conn.execute("PRAGMA journal_mode = WAL")
        await _conn.execute("PRAGMA synchronous = NORMAL")
        await _conn.execute("PRAGMA busy_timeout = 5000")
        await _conn.execute("PRAGMA cache_size = -32000")    # 32 MB
        await _conn.execute("PRAGMA mmap_size = 268435456")  # 256 MB
        await _conn.execute("PRAGMA temp_store = MEMORY")
        await _conn.execute("PRAGMA foreign_keys = ON")
    return _conn

async def close_connection() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None
```

`PRAGMA foreign_keys` is **OFF by default** in SQLite and must be set per-connection, not just in migration SQL. Without this, FK constraints are silently ignored. `busy_timeout = 5000` prevents `SQLITE_BUSY` errors when the price check cron writes while a Telegram command reads. *(Data Integrity reviewer; SQLite research agent)*

### LangGraph: Price Check Graph

```python
# graphs/state.py -- Shared state definitions

import operator
from typing import Annotated, TypedDict

class ScrapeItemState(TypedDict):
    """State schema for Send targets. Must match what scrape_item expects."""
    item: dict
    results: Annotated[list[dict], operator.add]

class PriceCheckState(TypedDict):
    items: list[dict]                                    # tracked items from DB
    results: Annotated[list[dict], operator.add]         # scraped prices (fan-in)
    alerts: list[dict]                                   # items that triggered threshold
    cashback: list[dict]                                 # optimal card+portal per alert
    notifications: list[str]                             # formatted messages to send
    chat_id: int                                         # Telegram chat ID
```

```python
# graphs/price_check.py

from langgraph.graph import StateGraph, START, END
from langgraph.types import Send, RetryPolicy
from graphs.state import PriceCheckState, ScrapeItemState
from scrapers.registry import get_scraper

async def load_active_items(state: PriceCheckState) -> dict:
    """Load all active tracked items from SQLite."""
    items = await db.get_active_items()
    return {"items": items}

def fan_out_to_scrapers(state: PriceCheckState):
    """Create a Send for each item -> routes to the correct retailer scraper."""
    return [
        Send("scrape_item", ScrapeItemState(item=item, results=[]))
        for item in state["items"]
    ]

async def scrape_item(state: ScrapeItemState) -> dict:
    """Dispatch to the correct retailer scraper. NEVER raises -- returns error dict."""
    item = state["item"]
    scraper = get_scraper(item["retailer_slug"])
    result = await scraper.fetch_price_safe(item)  # catches all exceptions
    return {"results": [result]}

async def persist_prices(state: PriceCheckState) -> dict:
    """Write scraped prices to price_history. Runs BEFORE threshold check."""
    for result in state["results"]:
        if not result.get("error"):
            await db.insert_price_history(result)
    return {}

async def check_thresholds(state: PriceCheckState) -> dict:
    """Compare new prices against targets, identify alerts."""
    alerts = []
    items_by_id = {i["id"]: i for i in state["items"]}
    for result in state["results"]:
        if result.get("error"):
            continue
        item = items_by_id.get(result["item_id"])
        if item and should_alert(item, result):
            alerts.append({**result, **item})
    return {"alerts": alerts}

async def lookup_cashback(state: PriceCheckState) -> dict:
    """For each alert, find optimal card + portal combination."""
    cashback = []
    for alert in state["alerts"]:
        combo = await optimizer.calculate_effective_price(
            alert["price"], alert["retailer_name"]
        )
        cashback.append({**alert, "cashback": combo})
    return {"cashback": cashback}

async def format_notifications(state: PriceCheckState) -> dict:
    """Format price drop alerts with cashback info for Telegram."""
    notifications = [format_price_alert(item) for item in state["cashback"]]
    return {"notifications": notifications}

async def send_notifications(state: PriceCheckState) -> dict:
    """Send formatted alerts via Telegram Bot API."""
    bot = get_bot()  # from application.bot_data
    for msg in state["notifications"]:
        await bot.send_message(chat_id=state["chat_id"], text=msg, parse_mode="HTML")
    return {}

# Build graph
builder = StateGraph(PriceCheckState)
builder.add_node("load_items", load_active_items)
builder.add_node("scrape_item", scrape_item,
                 retry_policy=RetryPolicy(max_attempts=3, backoff_factor=2.0))
builder.add_node("persist_prices", persist_prices)
builder.add_node("check_thresholds", check_thresholds)
builder.add_node("lookup_cashback", lookup_cashback)
builder.add_node("format_notifications", format_notifications)
builder.add_node("send_notifications", send_notifications)

builder.add_edge(START, "load_items")
builder.add_conditional_edges("load_items", fan_out_to_scrapers, ["scrape_item"])
builder.add_edge("scrape_item", "persist_prices")
builder.add_edge("persist_prices", "check_thresholds")
builder.add_edge("check_thresholds", "lookup_cashback")
builder.add_edge("lookup_cashback", "format_notifications")
builder.add_edge("format_notifications", "send_notifications")
builder.add_edge("send_notifications", END)
```

#### Research Insights

**Critical fixes from original:**

1. **Added `ScrapeItemState` TypedDict.** LangGraph's `Send` targets must have a state schema that matches the receiving node. The original passed a bare `dict` which violates LangGraph's type expectations. *(Agent Architecture reviewer)*

2. **Added `persist_prices` node.** The original graph went from scrape_item fan-in directly to check_thresholds. **Prices were never written to the database.** The core function of a price tracker -- building price history -- was missing. *(Pattern Recognition reviewer)*

3. **Added `send_notifications` node.** The original ended at `format_notifications` but never actually sent the messages. *(Agent Architecture, Pattern Recognition reviewers)*

4. **`fetch_price_safe()` error wrapper.** Due to LangGraph superstep transactional semantics, if any Send branch raises, ALL results are lost. The scraper must catch all exceptions internally:

```python
# scrapers/base.py
async def fetch_price_safe(self, item: dict) -> dict:
    """Wrapper that guarantees no exception escapes."""
    try:
        return await self.fetch_price(item)
    except Exception as e:
        logger.error(f"Scraper error for {item.get('name')}: {e}")
        return {"item_id": item["id"], "error": str(e)}
```

5. **Fixed `check_thresholds`**: Original used `next(i for i in state["items"] if ...)` which raises `StopIteration` if no match. Replaced with dict lookup `items_by_id.get()`. *(Python reviewer)*

6. **Retry layer: LangGraph `RetryPolicy` only.** The original plan imported `tenacity` in `BaseScraper` AND used `RetryPolicy` on graph nodes -- two conflicting retry layers. Use `RetryPolicy` for graph-level retries (handles node crashes, reconnection). Don't retry inside scrapers -- let the graph handle it. *(Python, Agent Architecture, Pattern Recognition reviewers)*

**Thread ID strategy for checkpoint recovery:**

```python
# Invoke with deterministic thread_id for crash recovery
from datetime import datetime

thread_id = f"price_check_{datetime.utcnow().strftime('%Y%m%d_%H')}"
config = {"configurable": {"thread_id": thread_id}, "max_concurrency": 3}
await price_graph.ainvoke(initial_state, config)
```

Using a time-bucketed `thread_id` (per-hour) means: if the 3-hour cron job crashes at retailer #7, the next run (same hour) resumes from the checkpoint. A new hour starts a fresh run. `max_concurrency=3` limits parallel Send branches to prevent overwhelming the Mac Mini. *(Agent Architecture reviewer)*

### LangGraph: Deal Feed Graph

```python
# graphs/deal_feed.py

class DealFeedState(TypedDict):
    raw_entries: Annotated[list[dict], operator.add]  # from all RSS sources
    new_entries: list[dict]                            # after dedup
    classified: list[dict]                             # after Ollama
    digest: str                                        # formatted message
    chat_id: int

async def fetch_reddit(state) -> dict:
    entries = await rss_fetcher.fetch("reddit_combined")
    return {"raw_entries": entries}

async def fetch_slickdeals(state) -> dict:
    entries = await rss_fetcher.fetch("slickdeals_frontpage")
    entries += await rss_fetcher.fetch("slickdeals_popular")
    return {"raw_entries": entries}

async def fetch_other_feeds(state) -> dict:
    entries = []
    for feed in ["dealnews", "bens_bargains", "techbargains"]:
        entries += await rss_fetcher.fetch(feed)
    return {"raw_entries": entries}

async def deduplicate(state) -> dict:
    new = await dedup.filter_new(state["raw_entries"])
    return {"new_entries": new}

async def classify_deals(state) -> dict:
    classified = await classifier.classify_batch(state["new_entries"])
    return {"classified": classified}

async def format_digest(state) -> dict:
    top_deals = sorted(state["classified"], key=lambda d: d["score"], reverse=True)[:10]
    digest = format_deal_digest(top_deals)
    return {"digest": digest}

async def send_digest(state) -> dict:
    bot = get_bot()
    if state["digest"]:
        await bot.send_message(chat_id=state["chat_id"], text=state["digest"], parse_mode="HTML")
    return {}

builder = StateGraph(DealFeedState)
builder.add_node("fetch_reddit", fetch_reddit)
builder.add_node("fetch_slickdeals", fetch_slickdeals)
builder.add_node("fetch_other_feeds", fetch_other_feeds)
builder.add_node("deduplicate", deduplicate)
builder.add_node("classify_deals", classify_deals)
builder.add_node("format_digest", format_digest)
builder.add_node("send_digest", send_digest)

# Fan-out: fetch all sources in parallel
builder.add_edge(START, "fetch_reddit")
builder.add_edge(START, "fetch_slickdeals")
builder.add_edge(START, "fetch_other_feeds")

# Fan-in: all feeds merge into dedup
builder.add_edge("fetch_reddit", "deduplicate")
builder.add_edge("fetch_slickdeals", "deduplicate")
builder.add_edge("fetch_other_feeds", "deduplicate")

builder.add_edge("deduplicate", "classify_deals")
builder.add_edge("classify_deals", "format_digest")
builder.add_edge("format_digest", "send_digest")
builder.add_edge("send_digest", END)
```

#### Research Insights

**feedparser is synchronous.** `feedparser.parse(content)` is CPU-bound (XML parsing). In async context, wrap with `asyncio.to_thread()`. Never pass a URL to `feedparser.parse()` -- it uses blocking urllib internally. Instead, fetch with httpx async, then parse the bytes:

```python
# deals/rss_fetcher.py
async def fetch(feed_name: str) -> list[dict]:
    url = feeds_config[feed_name]["url"]
    headers = {}
    # Conditional GET: skip unchanged feeds
    if feed_name in _etags:
        headers["If-None-Match"] = _etags[feed_name]
    if feed_name in _last_modified:
        headers["If-Modified-Since"] = _last_modified[feed_name]

    response = await client.get(url, headers=headers)
    if response.status_code == 304:
        return []  # Feed unchanged since last fetch

    _etags[feed_name] = response.headers.get("ETag")
    _last_modified[feed_name] = response.headers.get("Last-Modified")

    # Parse in thread pool (feedparser is synchronous)
    feed = await asyncio.to_thread(feedparser.parse, response.content)
    return [extract_entry(e) for e in feed.entries]
```

ETag/If-Modified-Since conditional GET is critical for polling efficiency. If the feed hasn't changed, the server returns 304 and we skip parsing entirely. *(Performance reviewer; Web scraping research agent)*

### Router Pattern

Adapted from `openclaw-research/router.py`. Split into parse (sync) + execute (async):

```python
# router.py -- Deterministic command dispatch

from lib.url_utils import detect_retailer

def parse(message: str) -> dict:
    """Parse message into command + args. Sync, no DB access."""
    msg = message.strip()

    # URL detection: add to tracking
    retailer = detect_retailer(msg)
    if retailer:
        return {"handled": True, "command": "track_url", "url": msg, "retailer": retailer}

    # Command parsing
    if not msg.startswith("/"):
        return {"handled": False, "reason": "not_command", "text": msg}

    parts = msg.split(maxsplit=1)
    cmd = parts[0].lower()
    args = parts[1] if len(parts) > 1 else ""

    known = {"/track", "/list", "/status", "/bought", "/cancel",
             "/setthreshold", "/deals", "/help", "/backup"}

    if cmd in known:
        return {"handled": True, "command": cmd.lstrip("/"), "args": args}

    return {"handled": True, "command": "unknown", "args": cmd}


async def execute(parsed: dict, chat_id: int) -> str:
    """Execute a parsed command. Async, has DB access."""
    cmd = parsed.get("command", "")
    args = parsed.get("args", "")

    handlers = {
        "track": handle_track,
        "track_url": handle_track_url,
        "list": handle_list,
        "status": handle_status,
        "bought": handle_bought,
        "cancel": handle_cancel,
        "setthreshold": handle_setthreshold,
        "deals": handle_deals,
        "help": handle_help,
        "backup": handle_backup,
        "unknown": handle_unknown,
    }

    handler = handlers.get(cmd, handle_unknown)
    return await handler(args, chat_id)
```

#### Research Insights

**Split parse/execute pattern.** The original `route()` was fully synchronous but needed async DB access for handlers like `/list` and `/status`. This creates an impedance mismatch. Splitting into `parse()` (sync, fast, testable) and `execute()` (async, DB access) resolves this cleanly. The router's parse step can still be tested synchronously without mocking DB connections. *(Python, Architecture, Pattern Recognition reviewers)*

### Telegram Bot Entry Point

```python
# main.py -- Telegram bot with PTB v22+

import os
from datetime import time, timezone
from telegram.ext import (
    ApplicationBuilder, MessageHandler, ConversationHandler,
    CallbackQueryHandler, filters
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from lib.db import get_connection, close_connection, run_migrations
from router import parse, execute

OWNER_CHAT_ID = int(os.environ["OWNER_CHAT_ID"])

async def post_init(application):
    # Initialize app DB
    conn = await get_connection()
    await run_migrations(conn)

    # Initialize LangGraph checkpointer via async context manager
    checkpointer = AsyncSqliteSaver.from_conn_string("data/checkpoints.db")
    await checkpointer.__aenter__()
    await checkpointer.setup()

    # Store in bot_data (not global state)
    application.bot_data["checkpointer"] = checkpointer
    application.bot_data["price_graph"] = build_price_check_graph().compile(
        checkpointer=checkpointer
    )
    application.bot_data["deal_graph"] = build_deal_feed_graph().compile(
        checkpointer=checkpointer
    )

    # Register cron jobs via PTB JobQueue (no shell scripts needed)
    jq = application.job_queue
    jq.run_repeating(price_check_job, interval=3*3600, first=10, name="price_check")
    jq.run_daily(deal_aggregation_job, time=time(hour=22, minute=0, tzinfo=timezone.utc),
                 name="deal_feed")
    jq.run_daily(cashback_refresh_job, time=time(hour=6, minute=0, tzinfo=timezone.utc),
                 name="cashback_refresh")

async def post_shutdown(application):
    checkpointer = application.bot_data.get("checkpointer")
    if checkpointer:
        await checkpointer.__aexit__(None, None, None)
    await close_connection()

async def handle_message(update, context):
    """Single entry point for all messages. Chat ID allowlist enforced."""
    if update.effective_chat.id != OWNER_CHAT_ID:
        return  # Silently ignore unauthorized users

    parsed = parse(update.message.text)

    if not parsed["handled"]:
        await update.message.reply_text(
            "I handle commands like /track, /list, /deals. Try /help"
        )
        return

    # Acknowledge, then process
    response = await execute(parsed, update.effective_chat.id)
    await update.message.reply_text(response, parse_mode="HTML")

def main():
    app = (ApplicationBuilder()
           .token(os.environ["TELEGRAM_BOT_TOKEN"])
           .post_init(post_init)
           .post_shutdown(post_shutdown)
           .build())

    # ConversationHandler for /addcard (multi-step, bypasses router)
    app.add_handler(build_addcard_conversation_handler())

    # All other messages go through the router
    app.add_handler(MessageHandler(filters.ALL, handle_message))

    app.run_polling()
```

#### Research Insights

**Critical fixes from original:**

1. **Removed all `CommandHandler` registrations.** The original registered `CommandHandler("track", handle_track_command)` etc. AND routed through `router.py` -- double dispatch. Now only `MessageHandler(filters.ALL, handle_message)` routes everything through the router. Exception: `ConversationHandler` for `/addcard` which PTB needs to manage the multi-step flow. *(Pattern Recognition reviewer)*

2. **Replaced global mutable state.** The original used `global checkpointer, price_graph, deal_graph` at module level. Now stored in `application.bot_data` which is PTB's recommended approach for shared state. *(Python, Pattern Recognition reviewers)*

3. **Added chat ID allowlist.** Single-user bot -- only `OWNER_CHAT_ID` from env can interact. Without this, anyone who discovers the bot token can use it. *(Security reviewer)*

4. **Checkpointer lifecycle.** The original called `await checkpointer.__aenter__()` directly. While `async with` would be cleaner, the PTB lifecycle (post_init/post_shutdown) doesn't allow it. The `__aenter__`/`__aexit__` pattern in post_init/post_shutdown is acceptable here. *(Python reviewer)*

**Long-running graph execution:** The price_check_graph can run for several minutes. Run it in a background task so it doesn't block the Telegram bot's message handling:

```python
async def price_check_job(context):
    """Cron job: run price check graph in background."""
    graph = context.application.bot_data["price_graph"]
    thread_id = f"price_check_{datetime.utcnow().strftime('%Y%m%d_%H')}"
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": 3}
    try:
        await graph.ainvoke(
            {"items": [], "results": [], "alerts": [], "cashback": [],
             "notifications": [], "chat_id": OWNER_CHAT_ID},
            config
        )
    except Exception as e:
        await context.bot.send_message(
            chat_id=OWNER_CHAT_ID,
            text=f"Price check failed: {e}"
        )
```

*(Architecture reviewer)*

### Scraper Base Classes

```python
# scrapers/base.py -- HTTP-only scrapers (Best Buy, Woot, Walmart, Target, Ulta)

from abc import ABC, abstractmethod
import httpx

class BaseScraper(ABC):
    def __init__(self, retailer_config: dict, client: httpx.AsyncClient):
        self.config = retailer_config
        self.client = client  # Shared client, managed externally

    @abstractmethod
    async def fetch_price(self, item: dict) -> dict:
        """Return {"item_id": int, "price": float, "in_stock": bool, "sale_price": float|None}
        or {"item_id": int, "error": str} on failure."""
        ...

    async def fetch_price_safe(self, item: dict) -> dict:
        """Wrapper that guarantees no exception escapes (superstep safety)."""
        try:
            return await self.fetch_price(item)
        except Exception as e:
            return {"item_id": item["id"], "error": str(e)}

    @abstractmethod
    def extract_product_id(self, url: str) -> str | None:
        """Extract retailer-specific product ID from URL."""
        ...
```

```python
# scrapers/browser.py -- Patchright-based scrapers (Amazon, Newegg)

from abc import ABC, abstractmethod

class BrowserScraper(ABC):
    def __init__(self, retailer_config: dict, browser_manager):
        self.config = retailer_config
        self.browser_manager = browser_manager  # Shared BrowserManager singleton

    @abstractmethod
    async def fetch_price(self, item: dict) -> dict:
        ...

    async def fetch_price_safe(self, item: dict) -> dict:
        try:
            return await self.fetch_price(item)
        except Exception as e:
            return {"item_id": item["id"], "error": str(e)}

    @abstractmethod
    def extract_product_id(self, url: str) -> str | None:
        ...
```

```python
# scrapers/registry.py -- Scraper dispatch + lifecycle management

import httpx
from scrapers.bestbuy import BestBuyScraper
from scrapers.woot import WootScraper
from scrapers.amazon import AmazonScraper
from scrapers.walmart import WalmartScraper
from scrapers.target import TargetScraper

_scrapers: dict[str, BaseScraper | BrowserScraper] = {}
_client: httpx.AsyncClient | None = None
_browser_manager = None

async def init_scrapers(retailers_config: list[dict]) -> None:
    """Initialize all scrapers. Call from post_init."""
    global _client, _browser_manager
    _client = httpx.AsyncClient(
        timeout=30.0,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)..."},
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
    )

    registry = {
        "bestbuy": BestBuyScraper,
        "woot": WootScraper,
        "walmart": WalmartScraper,
        "target": TargetScraper,
        # Phase 2+
        # "amazon": AmazonScraper,
        # "ulta": UltaScraper,
    }

    for config in retailers_config:
        slug = config["slug"]
        cls = registry.get(slug)
        if cls and issubclass(cls, BrowserScraper):
            if _browser_manager is None:
                _browser_manager = await BrowserManager.create()
            _scrapers[slug] = cls(config, _browser_manager)
        elif cls:
            _scrapers[slug] = cls(config, _client)

def get_scraper(retailer_slug: str) -> BaseScraper | BrowserScraper:
    """Get scraper by retailer slug. Raises KeyError if not registered."""
    return _scrapers[retailer_slug]

async def close_scrapers() -> None:
    """Cleanup. Call from post_shutdown."""
    if _client:
        await _client.aclose()
    if _browser_manager:
        await _browser_manager.close()
```

#### Research Insights

**Changes from original:**

1. **Split base classes.** `BaseScraper` is for HTTP-only scrapers (Best Buy, Woot, Walmart, Target, Ulta). `BrowserScraper` is for Patchright-based scrapers (Amazon, Newegg). The original gave every scraper an httpx client, even Playwright-based ones that don't use it. *(Pattern Recognition reviewer)*

2. **Shared httpx.AsyncClient.** The original created one `httpx.AsyncClient` per scraper instance (resource leak risk). Now a single client is shared across all HTTP scrapers, managed by the registry. *(Python, Performance reviewers)*

3. **`BrowserManager` singleton.** Patchright browser contexts are expensive (1-2GB RAM each). A `BrowserManager` creates one browser instance and vends fresh contexts per scrape, closing them after use. This prevents memory accumulation from persistent contexts. *(Architecture, Performance reviewers)*

4. **`fetch_price_safe()` on both base classes.** Guarantees no exception escapes to LangGraph's superstep. *(Architecture, Performance, Agent Architecture reviewers)*

5. **Removed `tenacity` dependency.** Retries are handled by LangGraph's `RetryPolicy` on the `scrape_item` node. No dual retry layer. *(Python, Agent Architecture, Pattern Recognition reviewers)*

6. **Use Patchright instead of Playwright.** Drop-in replacement with better anti-detection (fixes CDP leaks). `pip install patchright` then `from patchright.async_api import async_playwright`. *(Web scraping research agent)*

### Cashback Optimizer

```python
# cashback/optimizer.py

from lib.file_utils import load_json

async def calculate_effective_price(
    item_price: float, retailer_name: str
) -> dict | None:
    """Stack: portal cashback + card category bonus + card-linked offers.
    Returns optimal card + portal combo, or None if no cards configured."""

    portal_rates = await db.get_cashback_rates(retailer_name)
    cards = load_json("config/credit_cards.json")
    if not cards:
        return None

    retailer_category = get_retailer_mcc_category(retailer_name)

    best = None
    for card in cards:
        # Layer 1: Best portal (pick highest between third-party and card's own portal)
        card_portal_rate = get_card_portal_rate(card, retailer_name)
        third_party_best = max((r["rate_pct"] for r in portal_rates), default=0)
        portal_rate = max(card_portal_rate, third_party_best)
        portal_source = (card["portal_name"] if card_portal_rate > third_party_best
                        else portal_rates[0]["source"] if portal_rates else None)

        # Layer 2: Card category bonus
        bonus = card["category_bonuses"].get(retailer_category, card["base_earn_rate"])
        card_return_pct = bonus * card["point_value_cents"] / 100

        # Layer 3: Card-linked offers (independent of portal)
        linked_pct = 0  # TODO: scrape Amex Offers, Chase Offers

        total_return = portal_rate + card_return_pct + linked_pct
        effective = item_price * (1 - total_return / 100)

        if best is None or effective < best["effective_price"]:
            best = {
                "card": card["card_name"],
                "portal": portal_source,
                "portal_pct": portal_rate,
                "card_bonus_pct": card_return_pct,
                "linked_offer_pct": linked_pct,
                "total_return_pct": total_return,
                "effective_price": round(effective, 2),
            }
    return best
```

#### Research Insights

**Fix from original:** `calculate_effective_price` could return `None` if `cards` list was empty (no cards configured yet). The original had no guard. Now returns `None` explicitly and callers must handle it. *(Python reviewer)*

---

## System-Wide Impact

### Interaction Graph

```
Telegram message → handle_message() → router.parse()
                  → {handled: true} → router.execute() → reply
                  → {handled: false} → "Try /help"

Cron (3h) → price_check_job → price_check_graph.ainvoke()
  → load_items (SQLite read)
  → fan-out: Send per item → scrape_item (httpx/patchright per retailer)
  → fan-in: persist_prices (SQLite write: price_history)
  → check_thresholds (SQLite read: price_history for historical high)
  → lookup_cashback (SQLite read: cashback_rates + JSON: credit_cards)
  → format_notifications → send_notifications (Telegram Bot API)

Cron (daily) → deal_feed_graph.ainvoke()
  → parallel RSS fetches (httpx + feedparser in thread pool)
  → dedup (SQLite: deal_feed_entries unique URL constraint)
  → classify (Ollama HTTP API at localhost:11434)
  → format_digest → send_digest (Telegram Bot API)

Cron (daily) → cashback_refresh_job → cashback/monitor_scraper.py
  → Patchright loads cashbackmonitor.com → parse rates → SQLite upsert
```

### Error Propagation

- **Scraper failures**: Caught per-item in `fetch_price_safe()`. Returns `{"error": "..."}` in results. `persist_prices` skips errored items. `check_thresholds` skips errored items. Other items still process normally.
- **LangGraph node failures**: `RetryPolicy(max_attempts=3)` handles transient errors at the graph level. After 3 failures, the graph raises. Checkpoint preserves successful node results for resume via `thread_id`.
- **SQLite failures**: WAL mode handles concurrent reads. Single-writer (only one graph runs at a time via cron). `busy_timeout=5000` retries on lock contention.
- **Telegram API failures**: PTB handles retries natively. Messages queued if bot is rate-limited.
- **Ollama failures**: If local Ollama is down, deal classification falls back to regex-based extraction (price + percentage from title text).
- **Scraper error notification**: If >50% of scrapers fail in a single cycle, send an error summary to OWNER_CHAT_ID.

### State Lifecycle Risks

- **Partial price check**: If scraping crashes mid-cycle, checkpointer preserves completed scrapes. Resume via same `thread_id` skips completed items.
- **Deal dedup race**: Two deal_feed_graph runs could insert duplicates if overlapping. Mitigated by UNIQUE constraint on `deal_feed_entries.url` -- second insert silently fails (INSERT OR IGNORE).
- **Stale cashback rates**: If Cashback Monitor scraper fails, rates stay at last-known values. `last_updated` field lets UI flag stale data.
- **Price history accumulation**: ON DELETE RESTRICT prevents accidental bulk deletion. Weekly maintenance script prunes entries older than 1 year.

### Integration Test Scenarios

1. **Full price check cycle**: Track 3 items across Best Buy, Walmart, Target. Run price_check_graph. Verify: all 3 prices in price_history, threshold check runs, cashback calculated, notifications sent.
2. **Scraper failure recovery**: Mock Amazon scraper to raise an exception. Verify: `fetch_price_safe` catches it, Best Buy still succeeds, error dict in results, persist_prices skips the error.
3. **Deal feed dedup**: Run deal_feed_graph twice with overlapping RSS data. Verify: no duplicate entries in deal_feed_entries.
4. **Cashback stacking**: Set up 2 credit cards with different category bonuses. Track an item at Best Buy (electronics MCC). Verify: optimizer picks the card with electronics bonus.
5. **Router command dispatch**: Send "/track https://www.bestbuy.com/site/product/1234567". Verify: item added to tracked_items, initial price fetched, response contains price.

---

## Acceptance Criteria

### Functional Requirements

- [ ] `/track <url>` adds item, scrapes initial price, responds with price card
- [ ] `/list` shows all active items grouped by retailer with latest price
- [ ] `/status <item>` shows price history (min/max/avg), cashback breakdown, effective price
- [ ] `/deals` shows today's deal digest (top 10 by relevance score)
- [ ] `/bought <item>` archives item, logs to session_logs
- [ ] `/cancel <item>` archives item
- [ ] `/setthreshold <item> <%>` updates price drop threshold
- [ ] `/addcard` starts multi-step card configuration flow
- [ ] Price check cron runs every 3 hours, persists prices, sends alerts on drops exceeding threshold
- [ ] Deal digest cron runs daily at 2 PM PST
- [ ] Cashback rates refresh daily from Cashback Monitor
- [ ] Messages exceeding 4096 chars split at newline boundaries

### Non-Functional Requirements

- [ ] Single Python process on Mac Mini M4 (16GB shared with research bot + Ollama)
- [ ] Price check cycle completes in <10 minutes for 50 items
- [ ] Ollama classification <2 seconds per deal entry
- [ ] SQLite DB handles 1 year of price history (~150K rows) without degradation
- [ ] Graceful degradation: if one retailer scraper fails, others still run

### Security Requirements

- [ ] `.gitignore` created before first commit (includes .env, data/, config/credit_cards.json)
- [ ] Chat ID allowlist: only OWNER_CHAT_ID can interact with bot
- [ ] No SQL injection: all queries use parameterized statements
- [ ] Input validation on all command arguments (URL format, numeric thresholds)
- [ ] Playwright/Patchright sessions use fresh contexts (no session leakage)
- [ ] Ollama binds to localhost only

### Quality Gates

- [ ] Tests for router command parsing (all commands)
- [ ] Tests for each scraper's `extract_product_id` and response parsing
- [ ] Tests for cashback optimizer with multiple card configurations
- [ ] Tests for deal deduplication
- [ ] Integration test for full price check pipeline with mocked scrapers
- [ ] `EXPLAIN QUERY PLAN` on v_latest_prices confirms covering index usage

---

## Implementation Phases

### Phase 1: Foundation + Free Retailers (Weeks 1-3)

**Goal:** Working bot that tracks Best Buy + Woot prices, surfaces RSS deals, sends alerts.

#### Week 1: Project Skeleton + DB + Router

- [ ] Create `.gitignore` FIRST (before any other file): `.env`, `data/`, `config/credit_cards.json`, `*.db`, `__pycache__/`
- [ ] Initialize project structure (see Repository Structure above)
- [ ] Copy + adapt `lib/file_utils.py` from openclaw-research (atomic JSON I/O)
- [ ] Implement `lib/db.py` -- single aiosqlite connection, PRAGMAs per-connection, `PRAGMA user_version` migration system
- [ ] Define migrations in `lib/db.py` MIGRATIONS list (all tables, indexes, triggers, view)
- [ ] Create `config/retailers.json` with Best Buy and Woot definitions
- [ ] Create `config/feeds.json` with RSS feed URLs
- [ ] Create `.env.example` with `TELEGRAM_BOT_TOKEN=`, `OWNER_CHAT_ID=`, `BESTBUY_API_KEY=`
- [ ] Implement `router.py` with parse/execute split (all commands)
- [ ] Implement `main.py` -- PTB Application with polling, post_init, single MessageHandler
- [ ] Register new Telegram bot via BotFather, store token in `.env`
- [ ] Verify: bot responds to `/help` via Telegram

**Key files:** `lib/db.py`, `router.py`, `main.py`, `config/retailers.json`, `.gitignore`

#### Week 2: Scrapers + Price Pipeline

- [ ] Implement `scrapers/base.py` -- abstract base with `fetch_price_safe()` wrapper
- [ ] Implement `scrapers/registry.py` -- get_scraper(), init_scrapers(), close_scrapers()
- [ ] Implement `scrapers/bestbuy.py` -- Best Buy Developer API (register for API key)
  - `fetch_price(item)` using `GET /v1/products/{sku}.json?apiKey=KEY`
  - `extract_product_id(url)` via regex on SKU/product path
- [ ] Implement `scrapers/woot.py` -- Woot Developer API
  - `fetch_price(item)` using `GET /feed/{category}` matching product
- [ ] Implement `graphs/state.py` -- PriceCheckState, ScrapeItemState TypedDicts
- [ ] Implement `graphs/price_check.py` -- LangGraph StateGraph
  - `load_items` -> `fan_out_to_scrapers` (Send) -> `scrape_item` -> `persist_prices` -> `check_thresholds` -> `format_notifications` -> `send_notifications`
  - Compile with `AsyncSqliteSaver` (separate checkpoints.db)
- [ ] Implement threshold checking: alert if price < target_price OR drop > threshold_pct from historical high
- [ ] Wire price_check_graph into PTB JobQueue (run_repeating, 3 hours)
- [ ] Implement `/track <url>` end-to-end: parse URL -> detect retailer -> add to tracked_items -> scrape initial price -> respond
- [ ] Implement `lib/url_utils.py` -- `detect_retailer(url)` matching against retailers.json url_patterns
- [ ] Implement `/list` and `/status` commands with formatted output

**Key files:** `scrapers/bestbuy.py`, `scrapers/woot.py`, `scrapers/registry.py`, `graphs/price_check.py`

#### Week 3: Deal Feed + Polish

- [ ] Implement `deals/rss_fetcher.py` -- httpx async fetch + feedparser in `asyncio.to_thread()` + ETag/If-Modified-Since caching
- [ ] Implement `deals/dedup.py` -- URL normalization + INSERT OR IGNORE on UNIQUE constraint
- [ ] Implement `graphs/deal_feed.py` -- parallel RSS fetch -> dedup -> format digest -> send
- [ ] Wire deal_feed_graph into PTB JobQueue (run_daily, 2 PM PST / 10 PM UTC)
- [ ] Implement `/deals` command -- show today's cached digest or trigger fresh fetch
- [ ] Implement `/bought` and `/cancel` commands with session logging
- [ ] Implement message splitting for >4096 char responses in `lib/telegram_utils.py`
- [ ] Write tests for router parse(), scrapers, dedup
- [ ] Create initial CLAUDE.md with quick reference

**Key files:** `deals/rss_fetcher.py`, `graphs/deal_feed.py`, `tests/`

**Phase 1 deliverable:** Bot tracks Best Buy + Woot prices, persists price history, surfaces deals from 6+ RSS sources, sends alerts on price drops. $0/month recurring cost.

### Phase 2: Multi-Retailer + Cashback (Weeks 4-6)

**Goal:** Add Amazon, Target, Walmart. Cashback optimization. Ollama deal classification.

#### Week 4: Retailer Expansion

- [ ] Implement `scrapers/browser.py` -- BrowserScraper base class + BrowserManager singleton
- [ ] Implement `scrapers/amazon.py` -- Patchright DOM extraction
  - Launch fresh context, navigate to product page, extract price from `#priceblock_ourprice` or `span.a-price-whole`
  - Handle CAPTCHA detection (return error dict, don't block)
  - Per-domain rate limit: 5s between requests
- [ ] Implement `scrapers/walmart.py` -- `__NEXT_DATA__` JSON extraction via httpx
  - `GET /ip/PRODUCT-ID` with proper User-Agent
  - Parse `__NEXT_DATA__` script tag for pricing
- [ ] Implement `scrapers/target.py` -- Redsky API with TGT_DATA fallback
  - Try Redsky first, catch 403/404, fall back to HTML extraction
- [ ] Update `config/retailers.json` with Amazon, Walmart, Target
- [ ] Register new scrapers in `scrapers/registry.py`
- [ ] Add retailer scrapers to price_check_graph dispatch

**Key files:** `scrapers/amazon.py`, `scrapers/walmart.py`, `scrapers/target.py`, `scrapers/browser.py`

#### Week 5: Cashback System

- [ ] Implement `cashback/monitor_scraper.py` -- Patchright loads cashbackmonitor.com
  - Search retailer name, parse comparison table, extract rates per portal
  - Store in cashback_rates table (UPSERT on retailer_name + source)
- [ ] Implement `cashback/rakuten.py` -- httpx scrape of rakuten.com/stores
- [ ] Implement `cashback/optimizer.py` -- effective price calculator (3-layer stacking)
- [ ] Create `config/credit_cards.json` with user's card profiles (gitignored)
- [ ] Implement `/addcard` command with PTB ConversationHandler (multi-step flow)
- [ ] Wire cashback lookup into price_check_graph (already in graph definition)
- [ ] Add effective price to `/status` output
- [ ] Wire cashback_refresh_job into PTB JobQueue (daily 6 AM UTC)

**Key files:** `cashback/monitor_scraper.py`, `cashback/optimizer.py`, `config/credit_cards.json`

#### Week 6: Ollama + Polish

- [ ] Install Ollama on Mac Mini, pull llama3.1:8b-instruct-q4_0
- [ ] Implement `deals/classifier.py` -- Ollama HTTP API at localhost:11434
  - Structured extraction prompt: product name, brand, price, original_price, discount_pct, category, relevance_score
  - Fallback to regex if Ollama unavailable
- [ ] Wire classifier into deal_feed_graph (after dedup, before format)
- [ ] Implement `/setthreshold` command
- [ ] Add inline keyboards to price alerts: [Mark Bought] [View History] [Refresh]
- [ ] Implement callback query handlers for inline keyboard actions
- [ ] Add error notifications to owner chat when scrapers fail (>50% failure rate)
- [ ] Write tests for cashback optimizer, classifier

**Key files:** `deals/classifier.py`, inline keyboard handlers in `main.py`

**Phase 2 deliverable:** 5 retailers tracked, cashback optimization, LLM-filtered deal digest. ~$0-21/month (Keepa optional).

### Phase 3: Full Coverage + OpenClaw (Weeks 7-10)

**Goal:** Remaining retailers, OpenClaw skill, visualizations, polish.

#### Weeks 7-8: Additional Retailers

- [ ] Implement `scrapers/ulta.py` -- httpx + BeautifulSoup
- [ ] Implement `scrapers/newegg.py` -- Patchright with anti-bot handling
  - User-agent rotation, random delays (3-10s), viewport randomization
- [ ] Evaluate Costco/Sam's Club: if needed, implement via ScraperAPI or dedicated third-party API
- [ ] Add `extruct`-based schema.org fallback to `scrapers/base.py` for unknown retailers
- [ ] Add Serper.dev Google Shopping as catch-all price comparison for `/compare` command

#### Weeks 9-10: OpenClaw + Polish

- [ ] Create `skills/shopping-tracker/SKILL.md` following openclaw-research patterns
  - Entry condition: Telegram messages routed to shopping bot
  - Router-first, LLM-delegation for complex queries
  - Progress message format matching research system
- [ ] Register cron jobs with OpenClaw: `openclaw cron add --name "price-check" ...`
- [ ] Implement price history visualization with matplotlib
  - Generate chart as PNG, send via Telegram as photo
  - Add to `/status` command output
- [ ] Implement weekly savings summary (aggregate session_logs)
- [ ] Create `scripts/db_maintenance.sh` -- weekly VACUUM INTO backup, ANALYZE, prune price_history > 1 year, prune deal_feed_entries > 90 days
- [ ] Write comprehensive CLAUDE.md
- [ ] Final test pass: all scrapers, cashback, deals, router

**Phase 3 deliverable:** Full 9-retailer coverage, OpenClaw integration, charts, savings tracking.

---

## Dependencies & Prerequisites

### API Keys / Accounts Required

| Service | Phase | Action |
|---------|-------|--------|
| Telegram BotFather | Phase 1 | Create bot, get token |
| Best Buy Developer API | Phase 1 | Register at developer.bestbuy.com (free) |
| Woot Developer API | Phase 1 | Request via Woot forums (free) |
| Ollama | Phase 2 | Install on Mac Mini, pull llama3.1:8b model |
| Keepa API (optional) | Phase 2 | Register at keepa.com (~$21/month minimum) |

### System Requirements

- Mac Mini M4, 16GB RAM (already in place)
- Python 3.12+
- Chrome/Chromium (already installed for research system's Playwright)
- Ollama (install in Phase 2)
- ~2GB disk for SQLite data over 1 year

### Python Dependencies

```
# requirements.txt
langgraph>=1.0
langgraph-checkpoint-sqlite>=3.0
python-telegram-bot[job-queue]>=22.0
httpx
beautifulsoup4
lxml
patchright                          # Playwright fork with anti-detection (replaces playwright)
feedparser
ollama                              # Python client for local Ollama
aiosqlite
extruct                             # schema.org extraction fallback
```

#### Research Insights

**Removed `tenacity`** from requirements. Retries handled by LangGraph's `RetryPolicy`. *(Python, Agent Architecture reviewers)*

**`patchright` replaces `playwright`** as a drop-in with better anti-detection. Same API, just different import. *(Web scraping research agent)*

---

## Risk Analysis & Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Walmart `__NEXT_DATA__` breaks | Medium | Medium | extruct fallback, then BlueCart API ($15/mo) |
| Target Redsky API key invalidated | Medium | Low | TGT_DATA HTML extraction fallback, then RedCircle ($15/mo) |
| Amazon anti-bot blocks Patchright | High | Medium | Rate limit (5s delays), rotate user-agents. Keepa API as fallback. |
| Cashback Monitor site structure changes | Low | High | Manual JSON config fallback. No alternative aggregator exists. |
| Ollama OOM on Mac Mini with other services | Low | Low | Switch to Phi-3 Mini (2GB) or fall back to regex classification |
| LangGraph checkpoint DB grows large | Low | Low | Periodic cleanup of old thread checkpoints via db_maintenance.sh |
| SQLite FK constraints silently ignored | Medium | High | **Mitigated:** PRAGMA foreign_keys=ON set per-connection in lib/db.py |
| Price data loss on tracked_item deletion | Medium | High | **Mitigated:** ON DELETE RESTRICT prevents cascade |
| Unauthorized bot access | Medium | Medium | **Mitigated:** OWNER_CHAT_ID allowlist in handle_message |
| Keepa extension approach | N/A | N/A | **CANCELLED** -- research proved infeasible (canvas + WebSocket) |

---

## Estimated Costs

| Phase | Monthly Cost | Notes |
|-------|-------------|-------|
| Phase 1 | **$0** | Free APIs + RSS only |
| Phase 2 | **$0-21** | $21 if adding Keepa for Amazon history |
| Phase 3 | **$0-64** | +$15 if Target Redsky breaks, +$15 if Walmart breaks, +$49 ScraperAPI for Newegg |
| Steady state | **~$5-25** | Electricity + optional Keepa |

---

## Sources & References

### Origin

- **Brainstorm document:** [docs/brainstorms/2026-03-04-price-tracker-agent-brainstorm.md](docs/brainstorms/2026-03-04-price-tracker-agent-brainstorm.md)
  - Key decisions carried forward: hybrid router + LangGraph architecture, SQLite + JSON persistence, local Ollama, separate Telegram bot, OpenClaw skill integration
  - Amazon Chrome extension approach cancelled based on planning research

### Internal References

- Router pattern: `/Volumes/ext/projects/openclaw-research/router.py`
- Skill structure: `/Volumes/ext/projects/openclaw-research/skills/research-ingest/SKILL.md`
- Atomic JSON I/O: `/Volumes/ext/projects/openclaw-research/lib/file_utils.py`
- CLAUDE.md template: `/Volumes/ext/projects/openclaw-research/CLAUDE.md`

### External References

- LangGraph StateGraph + SQLite checkpointing: [LangChain docs](https://docs.langchain.com/oss/python/langgraph/persistence)
- LangGraph parallel execution (Send API): [LangChain docs](https://docs.langchain.com/oss/python/langgraph/use-graph-api)
- LangGraph RetryPolicy: [LangChain docs](https://docs.langchain.com/oss/python/langgraph/use-graph-api)
- python-telegram-bot v22+: [PTB docs](https://docs.python-telegram-bot.org/)
- Best Buy Developer API: [developer.bestbuy.com](https://developer.bestbuy.com)
- Keepa Python library: [github.com/akaszynski/keepa](https://github.com/akaszynski/keepa)
- Patchright (Playwright anti-detection fork): [github.com/Kaliiiiiiiiii-Vinyzu/patchright-python](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
- Cashback stacking rules: Brainstorm Section 10
- SQLite WAL mode: [sqlite.org/wal.html](https://sqlite.org/wal.html)
- SQLite recommended PRAGMAs: [highperformancesqlite.com](https://highperformancesqlite.com/articles/sqlite-recommended-pragmas)
- SQLite window functions: [sqlite.org/windowfunctions.html](https://sqlite.org/windowfunctions.html)
- feedparser documentation: [feedparser.readthedocs.io](https://feedparser.readthedocs.io/en/stable/)

### Deepening Research Artifacts

- Web scraping best practices: `docs/scraping-best-practices-2025.md`
- SQLite async patterns: Inline in this plan (from SQLite research agent)
