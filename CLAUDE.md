# OpenClaw Shopping - Price Tracker & Deal Agent

## Quick Reference

- **Python**: 3.12+ (venv managed by uv)
- **Activate**: `source .venv/bin/activate`
- **Run bot**: `python main.py` (needs TELEGRAM_BOT_TOKEN and OWNER_CHAT_ID in .env)
- **Run tests**: `pytest tests/ -v`
- **Install deps**: `uv pip install -e ".[dev]"`

## Architecture

**Hybrid router + LangGraph design:**
- `router.py` — Deterministic command dispatch (parse/execute split, sync parse + async execute)
- `graphs/price_check.py` — LangGraph StateGraph: fan-out scraping via `Send()`, threshold check, cashback lookup, group shift detection, notification formatting
- `graphs/deal_feed.py` — LangGraph StateGraph: parallel RSS + Twitter fetch, dedup, classify (regex + Ollama), persist
- `main.py` — PTB Application, single MessageHandler, /addcard ConversationHandler, 5 cron jobs. Uses python-dotenv for `.env` loading.

**Key pattern:** All Telegram messages flow through one `MessageHandler` → `router.parse()` → `router.execute()`. No `CommandHandler` per command (avoids dual-dispatch). The sole exception is `/addcard` which uses PTB's `ConversationHandler`.

## Database

- SQLite + WAL mode via `lib/db.py`
- Migrations: `PRAGMA user_version` system (no Alembic), currently at version 2
- PRAGMAs set per-connection (foreign_keys is OFF by default!)
- `v_latest_prices` view uses ROW_NUMBER() window function
- Tables: `retailers`, `tracked_items`, `price_history`, `cashback_rates`, `deal_feed_entries`, `session_logs`, `product_groups`
- `session_logs` uses `timestamp` column (not `created_at`)
- `tracked_items` has `group_id` (FK to `product_groups`) and `upc` columns (added in v2)
- `product_groups` links items across retailers by UPC; `create_product_group()` deduplicates by UPC

## Scrapers (10 retailers)

**HTTP scrapers** (`BaseScraper` in `scrapers/base.py`):
- Best Buy (API), Woot (API), Walmart (__NEXT_DATA__), Target (Redsky API), Ulta (JSON-LD + BS4), Costco (extruct + BS4), Sam's Club (__NEXT_DATA__), Micro Center (JSON-LD)

**Browser scrapers** (`BrowserScraper` in `scrapers/browser.py`):
- Amazon, Newegg — via Patchright (NOT vanilla Playwright) with anti-detection
- `BrowserManager` uses `asyncio.Semaphore(2)` to cap concurrent browser contexts

**Registry**: `scrapers/registry.py` — `get_scraper()` dispatch + shared httpx/browser lifecycle

**Critical**: All scrapers use `fetch_price_safe()` wrapper — LangGraph `Send` fan-out uses superstep semantics: if ANY branch raises, ALL results are lost.

**Fallback**: `extract_schema_org_price()` in `scrapers/base.py` uses extruct for JSON-LD/Microdata/RDFa extraction as universal fallback. Also extracts UPC from GTIN fields.

**Search**: Best Buy, Walmart, Target scrapers implement `search(query, search_type="upc")` for cross-retailer product lookup. Other scrapers return `[]` by default.

## Cross-Retailer Comparison

- `lib/comparison.py` — Orchestrates cross-retailer search and comparison
- **Trigger**: When a new item is tracked and a UPC is extracted, `run_comparison()` is scheduled as a background PTB job
- **Search order**: HTTP scrapers first (fast), browser scrapers last (slow), 2s delay between each, 15s timeout per retailer
- **Product groups**: Matched items are linked via `product_groups` table, tracked in parallel
- **Group shift alerts**: `check_group_shifts` node in price check pipeline detects when best effective price moves to a different retailer
- **Buy cascade**: `/bought <id>` auto-cancels other items in the same product group
- **UPC backfill**: `persist_prices` node backfills UPCs on existing items when scrapers return them
- `_comparison_lock` (asyncio.Lock) ensures only one comparison runs at a time

## Cashback

- `cashback/optimizer.py` — 3-layer stacking: portal + card category bonus + card-linked offers
- `cashback/rakuten.py` — Direct Rakuten rate scraper
- `cashback/monitor_scraper.py` — Cashback Monitor comparison table (captures all portals including Capital One Shopping, TopCashback, etc.)
- `config/credit_cards.json` — User's cards (gitignored, added via /addcard)
- MCC categories from `config/retailers.json` → `mcc_category` field

## Deal Feed

- `deals/rss_fetcher.py` — Reddit, Slickdeals, DealNews, Ben's Bargains, TechBargains, The Verge Deals
- `deals/twitter_fetcher.py` — Twitter/X via AIsa API (~$0.0004/query), monitors @waborose, @IGNDeals, etc.
- `deals/classifier.py` — Regex scoring + optional Ollama LLM (60/40 blend). `_JUNK_KEYWORDS` filter removes credit card promos, surveys, sweepstakes, etc. (score 0.0)
- `deals/dedup.py` — URL dedup against DB
- `/deals` shows entries with `score >= 15` only (quality threshold)

## Cron Jobs

| Job | Schedule | Purpose |
|---|---|---|
| `price_check_job` | Every 3h | Scrape prices, backfill UPCs, check thresholds, detect group shifts, alert |
| `deal_feed_job` | Daily 10 PM UTC | Fetch + classify + notify deals |
| `cashback_refresh_job` | Daily 6 AM UTC | Refresh Rakuten + Cashback Monitor rates |
| `weekly_savings_job` | Sunday 8 PM UTC | Weekly savings summary |
| `db_maintenance_job` | Sunday 3 AM UTC | VACUUM backup, prune, ANALYZE |

## Key Conventions

- Parameterized SQL queries only (no f-strings in SQL)
- `html.escape()` on all external data in Telegram HTML messages (product names, deal titles, URLs)
- `application.bot_data` for shared state (no globals)
- `asyncio.to_thread()` for sync libs (feedparser)
- Patchright (not Playwright) for browser scraping
- Config in `config/*.json`, secrets in `.env`
- `data/` directory is gitignored (SQLite DBs, backups)
- `config/credit_cards.json` is gitignored (personal card data)
- Test fixtures in `tests/conftest.py` (in-memory SQLite with `db_conn` fixture)
- `format_cashback_short()` lives in `lib/telegram_utils.py` (public API, used by both `router.py` and `lib/comparison.py`)
- URL detection in `lib/url_utils.py` uses substring matching (not glob/regex), so `url_patterns` in `retailers.json` must be literal substrings

## Project Structure

```
main.py                    # Bot entry point, cron jobs, /addcard
router.py                  # Command dispatch (parse/execute), /compare handler
graphs/
  price_check.py           # LangGraph price check pipeline (includes check_group_shifts)
  deal_feed.py             # LangGraph deal aggregation pipeline
  state.py                 # TypedDict state definitions
scrapers/
  base.py                  # BaseScraper + extruct schema.org fallback + UPC extraction
  browser.py               # BrowserScraper + BrowserManager (Patchright, semaphore-guarded)
  registry.py              # Scraper dispatch + lifecycle
  amazon.py, bestbuy.py, costco.py, microcenter.py, newegg.py,
  samsclub.py, target.py, ulta.py, walmart.py, woot.py
cashback/
  optimizer.py             # 3-layer cashback stacking
  rakuten.py               # Rakuten rate scraper
  monitor_scraper.py       # Cashback Monitor comparison scraper
deals/
  rss_fetcher.py           # RSS feed aggregation
  twitter_fetcher.py       # Twitter/X via AIsa API
  classifier.py            # Deal scoring (regex + Ollama) + junk keyword filter
  dedup.py                 # URL deduplication
lib/
  db.py                    # SQLite connection, migrations (v2), queries
  comparison.py            # Cross-retailer search orchestration
  charts.py                # matplotlib price charts (PNG)
  file_utils.py            # JSON loading
  url_utils.py             # Retailer URL detection (substring matching)
  telegram_utils.py        # Message formatting, splitting, format_cashback_short
  log_utils.py             # Logging setup
config/
  retailers.json           # 10 retailer configs
  credit_cards.json        # User's cards (gitignored)
data/                      # Runtime data (gitignored)
skills/shopping-tracker/   # OpenClaw skill definition
tests/                     # 262 tests
```
