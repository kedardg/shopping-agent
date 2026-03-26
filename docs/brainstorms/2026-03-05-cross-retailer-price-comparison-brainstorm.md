# Brainstorm: Cross-Retailer Price Comparison

**Date:** 2026-03-05
**Status:** Draft

## What We're Building

When a user pastes a product URL from any retailer, the bot should automatically find the same product at all other supported retailers and start tracking it everywhere. The user gets a unified view of prices across 10 retailers — including **effective price after cashback** (portal + card bonus) — with a single paste.

**Example flow:**
1. User pastes `https://www.amazon.com/dp/B09V3KXJPB`
2. Bot immediately responds: "Tracking Sony WH-1000XM5 on Amazon at $278. Searching other retailers..."
3. Bot extracts UPC/GTIN from the Amazon page's schema.org JSON-LD
4. Bot searches all other 9 retailers for that UPC (or product name as fallback)
5. Bot auto-creates tracked items for each match, linked to same product group
6. Bot sends follow-up message:

```
Found Sony WH-1000XM5 at 5 other retailers:

Best Price After Cashback:
  1. Costco    $269 -> $261.53 (2.8% via Rakuten + Citi Double Cash)
  2. Amazon    $278 -> $270.26 (2.8% via Rakuten + Chase Freedom)
  3. Walmart   $279 -> $273.42 (2.0% via Rakuten + Citi Double Cash)
  4. Target    $298 -> $289.06 (3.0% via Rakuten + Target RedCard)
  5. Best Buy  $299 -> $284.05 (5.0% via Rakuten + Chase Freedom)
  6. Micro Ctr $289 -> $283.22 (2.0% via TopCashback + Citi)

Now tracking at all 6 retailers. /cancel <id> to remove any.
```

7. Every 3-hour price check compares across all retailers and sends "best deal" alert with effective price

## Why This Approach

**UPC extraction from schema.org + name-search fallback:**
- Schema.org Product markup commonly includes `gtin13`, `gtin14`, `mpn`, and `brand` fields that we currently ignore in `extract_schema_org_price()`
- UPC/GTIN is a universal product identifier — exact match across retailers
- When UPC isn't available (some pages don't embed it), searching by cleaned product name is a reasonable fallback
- Completely free — no external API costs
- Builds on existing extruct infrastructure

**Cashback-aware comparison:**
- The 3-layer cashback optimizer already exists (`cashback/optimizer.py`)
- Rakuten rates + Cashback Monitor rates already scraped into DB
- Credit card category bonuses already configured
- Just need to run `calculate_effective_price()` for each retailer match and sort by effective price

**Rejected alternatives:**
- Google Shopping API (Serper.dev): Costs money, external dependency
- External UPC databases (upcitemdb): Rate-limited, biased toward food/household

## Key Decisions

1. **Search all 10 retailers** — Costco and Sam's Club sell electronics too, so category filtering isn't needed

2. **UPC-first, name-fallback** — Extract UPC/GTIN from schema.org JSON-LD on the original product page. If not available, search by cleaned product name.

3. **Auto-track all matches** — Don't ask the user to confirm. Auto-create tracked items for every retailer where a match is found. User can `/cancel` any they don't want.

4. **Respond fast, follow up later** — Immediately confirm tracking at the original retailer. Cross-retailer search happens in background, results sent as a follow-up message with cashback comparison.

5. **Product group concept** — A new `product_groups` table links the same product across retailers. This enables:
   - Cross-retailer price comparison in `/status`
   - "Best price" alerts that say which retailer has the lowest effective price
   - Unified savings tracking

6. **Effective price comparison** — The follow-up message shows prices sorted by effective price (after best cashback stacking), not just sticker price. A $299 product with 5% cashback beats a $289 product with 0% cashback.

7. **Search mechanism per retailer** — Each retailer needs a `search()` method:
   - **Best Buy**: API search endpoint (`/v1/products(search=...)`)
   - **Amazon**: Site search URL → Patchright scrape results page
   - **Walmart**: Site search URL → parse `__NEXT_DATA__` from results
   - **Target**: Redsky search API
   - **Others**: `{base_url}/search?q={query}` → extruct/BS4 parse

8. **Matching confidence** — UPC match = 100% confidence (auto-track). Name match uses fuzzy title comparison to avoid false positives (e.g., matching a phone case instead of the phone).

9. **Cross-retailer alerts** — During regular 3-hour price checks, if a product group has a new lowest effective price at a different retailer, alert: "Best Buy now has Sony WH-1000XM5 for $264 effective (was $284) — $16 less than your Amazon price"

10. **Sequential search with small delays** — Search retailers one at a time with 1-2s delays to avoid rate limiting. The whole process takes ~15-20s in background, acceptable for a follow-up message.

## Schema Changes

### New: `product_groups` table
```sql
CREATE TABLE product_groups (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    upc         TEXT,
    brand       TEXT,
    model       TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
```

### Modified: `tracked_items`
- Add `group_id INTEGER REFERENCES product_groups(id)` — nullable, links items that are the same product
- Add `upc TEXT` — universal product code extracted from page

### Modified: scraper output
- Extract and return `upc`, `brand`, `model` from schema.org data when available
- Add `search()` method to BaseScraper for searching by UPC or name

## Data Flow

```
User pastes URL
  -> router.parse() detects retailer
  -> _track_item() creates tracked_item, scrapes initial price
  -> IMMEDIATELY respond: "Tracking {name} on {retailer} at {price}"
  -> BACKGROUND: _cross_retailer_search(item)
     -> Extract UPC/brand/model from page (schema.org or scraper)
     -> Create product_group
     -> For each other retailer:
        -> search(upc) or search(name)
        -> If match found with sufficient confidence:
           -> Create tracked_item linked to same product_group
           -> Scrape initial price
     -> For each matched retailer:
        -> calculate_effective_price() for cashback comparison
     -> Sort by effective price
     -> Send follow-up Telegram message with comparison table
```

### Price Check Enhancement

```
Existing 3-hour price check:
  -> load_items (already loads all active items)
  -> scrape all items (already fans out)
  -> NEW: For items with group_id, aggregate by group
  -> NEW: Find best effective price across group
  -> NEW: If best retailer changed, include in alert:
     "Best deal shifted: {retailer} now has lowest effective price"
```

## Resolved Questions

1. **Async or sync?** → Respond fast, search in background, send follow-up message.

2. **Rate limits?** → Sequential search with 1-2s delays between retailers. Total ~15-20s is fine for a background task.

3. **Name matching threshold?** → Start with simple approach: clean both titles (lowercase, strip "- " suffixes, remove brand prefix), then check if core model identifier appears in both. Can tighten later if false positives appear.

4. **Cross-retailer alerts?** → Yes. Include "best effective price" comparison in regular price drop alerts when product has a group.
