---
title: "feat: Cross-Retailer Price Comparison"
type: feat
status: active
date: 2026-03-05
origin: docs/brainstorms/2026-03-05-cross-retailer-price-comparison-brainstorm.md
---

# Cross-Retailer Price Comparison

## Overview

When a user pastes a product URL, the bot immediately tracks it at the source retailer and responds. In the background, it extracts the product's UPC/GTIN from schema.org markup, searches other supported retailers for the same product by UPC, auto-tracks every match, and sends a follow-up comparison table sorted by **effective price after cashback** (portal + card bonus). During regular 3-hour price checks, if the best effective price shifts to a different retailer, the user gets a cross-retailer alert.

(see brainstorm: `docs/brainstorms/2026-03-05-cross-retailer-price-comparison-brainstorm.md`)

## Technical Review Summary

**Reviewed by:** Architecture Strategist, Code Simplicity Reviewer, Performance Oracle

**Key changes from review:**
1. **Use PTB `run_once()` instead of `asyncio.create_task()`** — keeps background work inside PTB's lifecycle, proper shutdown handling
2. **Keep `execute()` signature unchanged** — return metadata `{"trigger_comparison": ...}` instead of passing `bot`; `handle_message()` in main.py schedules the job
3. **Simplify `product_groups` to 3 columns** — drop `brand`, `model`, `best_retailer_id` (all YAGNI)
4. **v1: search 3 retailers only** — Best Buy (API), Target (Redsky), Walmart (`__NEXT_DATA__`). Default `search()` returns `[]` for the rest.
5. **v1: UPC-only matching** — skip name-based fuzzy matching. No `lib/product_match.py`. Name fallback added later.
6. **Single file, not package** — `lib/comparison.py` instead of `comparison/` package (matches existing flat-module pattern)
7. **Browser context semaphore** — add `asyncio.Semaphore(2)` to `BrowserManager` to cap concurrent contexts
8. **Batch DB writes** — `executemany()` + single commit instead of per-row commits
9. **HTTP retailers first** — search HTTP scrapers first (fast), browser scrapers last (slow). Realistic total time: 40-60s, not ~20s.

## Problem Statement / Motivation

Currently each pasted URL tracks a single product at a single retailer. Users who want to compare prices across retailers must manually paste 10 different URLs. This misses the core value proposition: finding the cheapest place to buy after cashback. The cashback optimizer already exists but only applies to the one retailer being tracked.

## Proposed Solution

**UPC-based cross-retailer matching** with background search and follow-up message:

1. Expand `_parse_schema_product()` to extract `gtin*` from schema.org
2. Add `search()` method to 3 scrapers (Best Buy, Target, Walmart) with default no-op on the rest
3. New `product_groups` table linking the same product across retailers
4. Background search triggered via PTB `run_once()` after `_track_item()` completes
5. Follow-up Telegram message with comparison table (effective price after cashback)
6. Enhanced 3-hour price check with "best retailer changed" alerts

## Technical Approach

### Phase 1: Schema + UPC + Data Layer

**Database migration (Version 2)** — `lib/db.py`

```sql
-- New table: product_groups (simplified — 3 columns per review)
CREATE TABLE product_groups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name  TEXT NOT NULL,
    upc             TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_pg_upc ON product_groups(upc) WHERE upc IS NOT NULL;

-- Extend tracked_items
ALTER TABLE tracked_items ADD COLUMN group_id INTEGER REFERENCES product_groups(id);
ALTER TABLE tracked_items ADD COLUMN upc TEXT;
CREATE INDEX idx_items_group ON tracked_items(group_id) WHERE group_id IS NOT NULL;
CREATE INDEX idx_items_upc ON tracked_items(upc) WHERE upc IS NOT NULL;
```

- `tracked_items.group_id` — nullable FK; items not part of a group continue working as before
- `tracked_items.upc` — stored per-item for dedup during cross-retailer search
- No `best_retailer_id` — computed from scrape results in memory during price checks (per simplicity review)

**DB helpers** — only the reused ones go in `lib/db.py`:

```python
async def create_product_group(name: str, upc: str | None) -> int
async def get_group_items(group_id: int) -> list[dict]
```

Single-use queries (dedup check, group cancel) stay inline in their handlers, matching existing codebase pattern.

**Expand `_parse_schema_product()`** — `scrapers/base.py:57`

Add UPC extraction to existing function (no separate `extract_product_identifiers()` needed — per review):

```python
def _parse_schema_product(obj: dict, item: dict) -> dict | None:
    # ... existing price extraction ...

    # Product identifiers (new)
    upc = (obj.get("gtin13") or obj.get("gtin12") or obj.get("gtin")
           or obj.get("gtin8") or obj.get("gtin14"))

    return {
        # existing fields...
        "upc": _normalize_upc(upc) if upc else None,
    }
```

**UPC normalization** — `scrapers/base.py`

```python
def _normalize_upc(raw: str) -> str:
    """Normalize UPC to 13-digit EAN-13 format (pad UPC-12 with leading zero)."""
    digits = re.sub(r'\D', '', str(raw))
    if len(digits) == 12:
        digits = '0' + digits  # UPC-A -> EAN-13
    return digits
```

**Skip browser scraper UPC extraction in v1** — Amazon/Newegg won't extract UPC. If the source item is from Amazon/Newegg and has no UPC from schema.org, the cross-retailer search simply skips (UPC-only for v1). Name-based fallback added later.

**Update `_track_item()`** — store UPC on `tracked_items` when available from scrape result.

**Tasks:**
- [ ] Add Version 2 migration to `MIGRATIONS` list in `lib/db.py`
- [ ] Add `create_product_group()` and `get_group_items()` to `lib/db.py`
- [ ] Update `get_active_items()` to include `group_id` and `upc` columns
- [ ] Expand `_parse_schema_product()` to return `upc` field
- [ ] Add `_normalize_upc()` helper
- [ ] Update `_track_item()` to store UPC when available
- [ ] Tests: migration v1->v2 upgrade, UPC extraction, UPC normalization

### Phase 2: Search + Comparison

**Add `search()` to base classes** — `scrapers/base.py`, `scrapers/browser.py`

```python
class BaseScraper(ABC):
    async def search(self, query: str, search_type: str = "name") -> list[dict]:
        """Search retailer for a product by UPC or name.

        Returns:
            [{"name": str, "url": str, "price": float|None,
              "product_id": str, "upc": str|None, "in_stock": bool}]
        """
        return []  # Default: retailer doesn't support search
```

**v1 search implementations (3 scrapers only):**

| Retailer | Search Mechanism | Complexity |
|---|---|---|
| Best Buy | API: `/v1/products(upc={upc})` or `(search={name})` | Low |
| Target | Redsky: `/product_search_v2?keyword={query}` | Medium |
| Walmart | HTTP: `walmart.com/search?q={query}` + parse `__NEXT_DATA__` | Medium |

All other scrapers (Amazon, Newegg, Costco, Sam's Club, Micro Center, Ulta) return `[]` from the default `search()`. Woot excluded entirely. Add more scrapers incrementally after v1 proves the pattern works.

**Browser context semaphore** — `scrapers/browser.py` (per performance review)

```python
class BrowserManager:
    _MAX_CONCURRENT_CONTEXTS = 2

    def __init__(self, browser, playwright):
        self._browser = browser
        self._playwright = playwright
        self._semaphore = asyncio.Semaphore(self._MAX_CONCURRENT_CONTEXTS)
```

**Orchestration** — `lib/comparison.py` (single file, not a package)

```python
"""Cross-retailer product search and comparison."""

import asyncio
import logging
from scrapers.registry import get_scraper, get_all_slugs
from cashback.optimizer import calculate_effective_price
from lib import db

log = logging.getLogger(__name__)

# Only one comparison runs at a time (per performance review)
_comparison_lock = asyncio.Lock()

async def cross_retailer_search(
    source_retailer_slug: str,
    upc: str,
) -> list[dict]:
    """Search other retailers for the same product by UPC.

    Sequential with 2s delays. HTTP retailers first, browser retailers last.
    Returns list of matches with retailer info.
    """
    matches = []
    # HTTP scrapers first (fast), browser scrapers last (slow)
    http_slugs = ["bestbuy", "walmart", "target", "ulta", "costco",
                  "samsclub", "microcenter"]
    browser_slugs = ["amazon", "newegg"]
    all_slugs = http_slugs + browser_slugs

    for slug in all_slugs:
        if slug == source_retailer_slug or slug == "woot":
            continue

        scraper = get_scraper(slug)
        try:
            results = await asyncio.wait_for(
                scraper.search(upc, search_type="upc"),
                timeout=15.0,
            )
            for r in results:
                r["retailer_slug"] = slug
                r["retailer_name"] = scraper.name
            matches.extend(results)
        except asyncio.TimeoutError:
            log.warning("Search timeout for %s", slug)
        except Exception as e:
            log.warning("Search failed for %s: %s", slug, e)

        await asyncio.sleep(2)

    return matches


async def run_comparison(item_id: int, bot, chat_id: int) -> None:
    """Background task: cross-retailer search + comparison.

    Called via PTB run_once() from handle_message().
    """
    async with _comparison_lock:
        # 1. Load source item from DB
        # 2. Read UPC from tracked_items (stored during initial scrape)
        # 3. If no UPC, skip (v1 is UPC-only)
        # 4. Create product_group, link source item
        # 5. Run cross_retailer_search(source_slug, upc)
        # 6. For each match: dedup check, create tracked_item, scrape initial price
        # 7. Batch insert price_history
        # 8. For each retailer: calculate_effective_price()
        # 9. Format comparison table
        # 10. bot.send_message(chat_id, comparison_table)
```

**Comparison formatting** — `lib/telegram_utils.py`

```python
def format_comparison_table(
    product_name: str,
    results: list[dict],  # each has retailer, price, cashback info, url, in_stock
) -> str:
    """Format cross-retailer comparison as Telegram HTML.

    Example output:
    <b>Sony WH-1000XM5</b> found at 4 retailers:

    Best Price After Cashback:
      1. Walmart   $269 -> $263.22 (2.0% Rakuten + Citi)
      2. Best Buy  $279 -> $265.05 (5.0% Rakuten + Chase)
      3. Target    $298 -> $289.06 (3.0% Rakuten + Target)

    Now tracking at all 4 retailers.
    """
```

**Tasks:**
- [ ] Add `search()` default to `BaseScraper` and `BrowserScraper`
- [ ] Implement `BestBuyScraper.search()` (API — start here, easiest)
- [ ] Implement `TargetScraper.search()` (Redsky API)
- [ ] Implement `WalmartScraper.search()` (HTTP + `__NEXT_DATA__`)
- [ ] Add `asyncio.Semaphore` to `BrowserManager`
- [ ] Create `lib/comparison.py` with `cross_retailer_search()` and `run_comparison()`
- [ ] Create `format_comparison_table()` in `lib/telegram_utils.py`
- [ ] Tests: each search implementation (mock HTTP), comparison orchestration, formatting

### Phase 3: Integration + Alerts

**Router changes** — `router.py`

Keep `execute()` signature unchanged. Instead, return metadata for background job:

```python
async def _track_item(url: str, retailer: dict) -> str | dict:
    # ... existing logic (insert item, scrape price) ...

    # NEW: if scrape succeeded and UPC available, signal for comparison
    response = "\n".join(lines)
    if result and not result.get("error") and upc:
        return {
            "text": response,
            "trigger_comparison": {"item_id": item_id},
        }
    return response
```

**Bot integration** — `main.py`

```python
async def handle_message(update, context):
    # ... existing parse + execute ...

    # Schedule background comparison if signaled
    if isinstance(result, dict) and result.get("trigger_comparison"):
        data = result["trigger_comparison"]
        context.job_queue.run_once(
            comparison_job, when=0,
            data={"item_id": data["item_id"], "chat_id": chat_id},
        )
        result = result["text"]  # Send the text part immediately

    # ... existing send_message ...


async def comparison_job(context):
    """PTB job: run cross-retailer comparison in background."""
    from lib.comparison import run_comparison
    data = context.job.data
    try:
        await run_comparison(data["item_id"], context.bot, data["chat_id"])
    except Exception as e:
        log.error("Cross-retailer comparison failed: %s", e)
```

**`/compare` command** — new handler in `router.py`:

```python
async def handle_compare(parsed: dict, chat_id: int) -> str:
    """Re-generate comparison table for a tracked item's product group."""
    # Look up item -> find group_id -> load all group items
    # -> calculate effective prices -> format table
```

**`/bought` cascade** — inline SQL in `handle_bought()`:

```python
# After marking item as bought, auto-cancel group members
group_row = await conn.execute_fetchall(
    "SELECT group_id FROM tracked_items WHERE id = ?", (item_id,)
)
if group_row and group_row[0]["group_id"]:
    group_id = group_row[0]["group_id"]
    result = await conn.execute(
        "UPDATE tracked_items SET status = 'cancelled' WHERE group_id = ? AND id != ? AND status = 'active'",
        (group_id, item_id),
    )
    cancelled_count = result.rowcount
```

**Enhanced price check** — `graphs/price_check.py`

Add group-aware best-price detection after `lookup_cashback`, as a new node:

```python
async def check_group_shifts(state: PriceCheckState) -> dict:
    """For items with group_id, check if best effective price shifted."""
    # Group cashback results by group_id
    # For each group: find retailer with lowest effective_price
    # Compare to previous cycle (from most recent price_history)
    # If changed: add to alerts
```

Place this node between `lookup_cashback` and `format_notifications` in the graph.

**Tasks:**
- [ ] Modify `_track_item()` to return comparison metadata when UPC available
- [ ] Add `comparison_job()` to `main.py`, wire up in `handle_message()`
- [ ] Add `/compare` command (handler + `KNOWN_COMMANDS`)
- [ ] Update `handle_bought()` with inline group cascade
- [ ] Update `handle_list()` with group indicators
- [ ] Update `handle_status()` with group info
- [ ] Update `handle_help()` with new commands
- [ ] Add `check_group_shifts` node to price check graph
- [ ] Update `_format_price_alert()` for "best retailer changed" alerts
- [ ] Tests: `/compare`, `/bought` cascade, group alerts, full integration

## Acceptance Criteria

- [ ] Pasting a product URL immediately responds and triggers background cross-retailer search
- [ ] UPC extracted from schema.org JSON-LD (gtin13/gtin12/gtin/gtin8/gtin14)
- [ ] UPC-only matching for v1 (no name-based fuzzy matching)
- [ ] Follow-up message shows comparison table sorted by effective price after cashback
- [ ] Effective price uses existing 3-layer cashback optimizer
- [ ] Product group created and all matches linked via `group_id`
- [ ] `/compare <id>` regenerates comparison table
- [ ] `/bought <id>` auto-cancels other items in the same product group
- [ ] 3-hour price check detects "best retailer changed" and sends cross-retailer alert
- [ ] `/list` shows group indicators, `/status` shows group membership
- [ ] Background search uses PTB `run_once()` (proper lifecycle management)
- [ ] Browser context semaphore limits concurrent Patchright contexts to 2
- [ ] Only one comparison runs at a time (`_comparison_lock`)
- [ ] Woot excluded from cross-retailer search
- [ ] All existing 219 tests continue to pass
- [ ] New tests cover: UPC extraction/normalization, search methods, comparison formatting, group lifecycle

## Dependencies & Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Retailer search pages change layout | Medium | Medium | Each search method has extruct fallback; failures logged, not fatal |
| UPC not available in schema.org for some retailers | Medium | Medium | v1 skips items without UPC; name fallback added in v2 |
| Background task memory pressure (browser contexts) | High | High | Semaphore caps at 2 concurrent contexts; comparison lock prevents overlapping searches |
| Rate limiting during search phase | Medium | Low | 2s delays between retailers; per-retailer 15s timeout |
| Price check item multiplication (20 items -> 80+) | Medium | Medium | v1 starts with 3 searchable retailers; monitor item count growth |
| Total search time exceeds user expectation | Medium | Low | HTTP retailers searched first (~15s); realistic total 40-60s |

## v1 Scope vs Future

| v1 (this plan) | v2 (future) |
|---|---|
| UPC-only matching | Add name-based fuzzy matching fallback |
| 3 searchable retailers (Best Buy, Target, Walmart) | Add Costco, Sam's Club, Micro Center, Ulta search |
| Skip Amazon/Newegg search | Add Patchright-based search for Amazon/Newegg |
| Skip browser scraper UPC extraction | Add UPC extraction from Amazon/Newegg page content |
| Single comparison message | Progressive: partial results (HTTP), then update (browser) |
| Flat priority (all items checked every 3h) | Tiered priority: primary items every 3h, group members less often |

## Decisions from Brainstorm

Carried forward from `docs/brainstorms/2026-03-05-cross-retailer-price-comparison-brainstorm.md`:

1. **UPC-first matching** — Extract UPC from schema.org, search by UPC. (v1: UPC-only, no name fallback)
2. **Auto-track all matches** — Don't ask user to confirm. User can `/cancel`.
3. **Respond fast, follow up later** — Immediate single-retailer tracking. Background search via PTB `run_once()`.
4. **Sequential search with delays** — 2s between retailers. HTTP retailers first (~15s), browser retailers last.
5. **Effective price comparison** — Sort by effective price after best cashback stacking.
6. **Product groups table** — Links same product across retailers.
7. **Cross-retailer alerts** — During 3-hour price checks, alert when best effective price shifts.

## Sources & References

### Origin

- **Brainstorm document:** [docs/brainstorms/2026-03-05-cross-retailer-price-comparison-brainstorm.md](docs/brainstorms/2026-03-05-cross-retailer-price-comparison-brainstorm.md)

### Internal References

- Schema.org extraction: `scrapers/base.py:57` (`_parse_schema_product`)
- Cashback optimizer: `cashback/optimizer.py:63` (`calculate_effective_price`)
- Router track flow: `router.py:121` (`_track_item`)
- Price check graph: `graphs/price_check.py:88` (`check_thresholds`)
- LangGraph state: `graphs/state.py:19` (`PriceCheckState`)
- Database migrations: `lib/db.py:45` (`MIGRATIONS`)
- Scraper registry: `scrapers/registry.py` (`get_all_slugs`, `get_scraper`)
- Message formatting: `lib/telegram_utils.py` (`format_price`)
- PTB JobQueue pattern: `main.py:73` (existing cron jobs)

### Technical Reviews Applied

- **Architecture:** PTB `run_once()` over `asyncio.create_task()`, keep router signature clean
- **Simplicity:** 3 phases instead of 8, 3 scrapers instead of 9, UPC-only matching, flat file not package
- **Performance:** Browser semaphore, comparison lock, batch DB writes, HTTP-first search order

```mermaid
erDiagram
    product_groups {
        int id PK
        text canonical_name
        text upc
        text created_at
    }

    tracked_items {
        int id PK
        text name
        text url
        text product_id
        int retailer_id FK
        int group_id FK
        text upc
        real target_price
        real threshold_pct
        text status
        text category
        text created_at
        text updated_at
    }

    retailers {
        int id PK
        text name
        text slug
        text base_url
        text scraping_method
    }

    price_history {
        int id PK
        int item_id FK
        int retailer_id FK
        real price
        int in_stock
        real sale_price
        text fetched_at
    }

    cashback_rates {
        int id PK
        text retailer_name
        text source
        real rate_pct
        text rate_type
    }

    product_groups ||--o{ tracked_items : "group_id"
    retailers ||--o{ tracked_items : "retailer_id"
    tracked_items ||--o{ price_history : "item_id"
    retailers ||--o{ price_history : "retailer_id"
```
