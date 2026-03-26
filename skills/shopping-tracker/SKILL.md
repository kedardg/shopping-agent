# Shopping Price Tracker Skill

You are the **shopping-tracker** agent for the OpenClaw automation system. You manage a personal price tracking and deal-finding Telegram bot that monitors 10 retailers, optimizes cashback stacking, runs cross-retailer price comparisons, and aggregates deals from RSS feeds + Twitter/X.

## Environment

```bash
cd /Volumes/ext/projects/openclaw-shopping
source .venv/bin/activate
```

Required environment variables (from `.env`):
- `TELEGRAM_BOT_TOKEN` — Bot token from @BotFather
- `OWNER_CHAT_ID` — Your Telegram numeric chat ID
- `BESTBUY_API_KEY` — Best Buy Developer API key
- `AISA_API_KEY` — AIsa API key for Twitter deal monitoring (optional)

## Commands

### `track <url>` — Track a product by URL

Paste any supported retailer URL. The router auto-detects the retailer and starts tracking. If a UPC is extracted from the product page, automatically triggers cross-retailer search to find the same product at other stores.

Supported retailers: Amazon, Best Buy, Walmart, Target, Woot, Ulta, Newegg, Costco, Sam's Club, Micro Center.

### `compare <id>` — Cross-retailer price comparison

Shows all retailers carrying the same product (linked via product group), sorted by effective price after cashback. Only available for items with a UPC that matched at other retailers.

### `status <id>` — Check item price history

Shows price stats, recent prices, cashback optimization, product group info, and a price chart (PNG).

### `deals [refresh]` — Show deal digest

Shows today's top deals (score >= 15) aggregated from Reddit, Slickdeals, DealNews, Ben's Bargains, TechBargains, The Verge Deals, and Twitter/X deal accounts. Junk entries (credit card promos, surveys, sweepstakes) are auto-filtered.

### `addcard` — Add a credit card for cashback optimization

Multi-step conversation: card name, base earn rate, category bonuses. Saved to `config/credit_cards.json`.

### Other commands

- `/list` — All tracked items grouped by retailer (shows [G#] for items in product groups)
- `/setthreshold <id> <%>` — Set price drop alert threshold
- `/bought <id> [price]` — Mark as purchased (auto-cancels other retailers in same product group)
- `/cancel <id>` — Stop tracking
- `/backup` — Create database backup

## Architecture

### Router Pattern

All messages flow through: `MessageHandler` → `router.parse()` → `router.execute()`. No per-command `CommandHandler` (avoids dual-dispatch). The sole exception is `/addcard` which uses PTB's `ConversationHandler`.

### LangGraph Pipelines

- **`graphs/price_check.py`** — Fan-out via `Send()` across retailers, fan-in for threshold check, cashback lookup, group shift detection, notification formatting. Runs every 3 hours via cron. Also backfills UPCs on existing items.
- **`graphs/deal_feed.py`** — Parallel RSS + Twitter fetch, deduplication, classification (regex + optional Ollama LLM), persistence. Runs daily at 10 PM UTC.

### Scraper Registry

`scrapers/registry.py` manages lifecycle. Two types:
- **HTTP scrapers** (`BaseScraper`): Best Buy, Woot, Walmart, Target, Ulta, Costco, Sam's Club, Micro Center
- **Browser scrapers** (`BrowserScraper`): Amazon, Newegg (via Patchright with anti-detection, semaphore-limited to 2 concurrent contexts)

All scrapers wrap in `fetch_price_safe()` — LangGraph `Send` fan-out uses superstep semantics where ANY exception kills ALL results.

**Search**: Best Buy, Walmart, Target implement `search(query, search_type="upc")` for cross-retailer product lookup. Other scrapers return `[]` by default.

### Cross-Retailer Comparison

`lib/comparison.py` orchestrates cross-retailer search:
1. When a new item is tracked with a UPC, `run_comparison()` is scheduled as a background PTB job
2. Searches other retailers sequentially (HTTP first, browser last, 2s delay, 15s timeout each)
3. Creates `product_groups` entry, links matched items via `group_id`
4. Calculates effective prices with cashback, sends formatted comparison table
5. Price check pipeline detects group shift alerts when best deal moves to a different retailer
6. `_comparison_lock` (asyncio.Lock) ensures only one comparison runs at a time

### Cashback 3-Layer Stacking

`cashback/optimizer.py` calculates effective price via:
1. Portal cashback (Rakuten, TopCashback, etc. via Cashback Monitor comparison)
2. Credit card category bonus (MCC-based, from `config/credit_cards.json`)
3. Card-linked offers (future: Amex Offers, Chase Offers)

### Database

SQLite with WAL mode via `lib/db.py`. Migrations use `PRAGMA user_version` (currently v2). Tables: `retailers`, `tracked_items`, `price_history`, `cashback_rates`, `deal_feed_entries`, `session_logs`, `product_groups`. View: `v_latest_prices` (ROW_NUMBER window function). `tracked_items` has `group_id` (FK to `product_groups`) and `upc` columns. `create_product_group()` deduplicates by UPC.

### Security

- `html.escape()` on all external data in Telegram HTML messages
- Parameterized SQL only (no f-strings in SQL)
- Browser semaphore uses try/except to prevent leaks on context creation failure

## Cron Jobs

| Job | Schedule | Description |
|---|---|---|
| `price_check_job` | Every 3 hours | Scrape prices, backfill UPCs, check thresholds, detect group shifts, alert |
| `deal_feed_job` | Daily 10 PM UTC | RSS + Twitter fetch, classify, notify top deals |
| `cashback_refresh_job` | Daily 6 AM UTC | Refresh Rakuten + Cashback Monitor rates |
| `weekly_savings_job` | Sunday 8 PM UTC | Send weekly savings summary |
| `db_maintenance_job` | Sunday 3 AM UTC | VACUUM backup, prune old data, ANALYZE |

## Adding a New Retailer

1. Add entry to `config/retailers.json` (name, slug, base_url, scraping_method, url_patterns, product_id_regex, mcc_category). Note: `url_patterns` uses substring matching (not glob/regex).
2. Create `scrapers/<slug>.py` extending `BaseScraper` or `BrowserScraper`
3. Optionally implement `search(query, search_type="upc")` for cross-retailer comparison
4. Register in `scrapers/registry.py` `_REGISTRY` dict
5. Add tests in `tests/test_scrapers/test_<slug>.py`

## Adding a New Deal Source

1. Add feed config to `deals/rss_fetcher.py` `_FEEDS` dict (if RSS)
2. Or create a new fetcher module in `deals/` (like `twitter_fetcher.py`)
3. Add node to `graphs/deal_feed.py` and wire edges
4. Add tests

## Running

```bash
# Start bot
python main.py

# Run tests
pytest tests/ -v

# Install/update deps
uv pip install -e ".[dev]"
```

## Key Files

```
main.py                    # Bot entry point, cron jobs, /addcard handler
router.py                  # Command dispatch (parse/execute), /compare handler
graphs/price_check.py      # LangGraph price check (includes check_group_shifts, UPC backfill)
graphs/deal_feed.py        # LangGraph deal aggregation pipeline
scrapers/registry.py       # Scraper lifecycle management
scrapers/base.py           # Base scraper + extruct schema.org fallback + UPC extraction
scrapers/browser.py        # BrowserScraper + BrowserManager (semaphore-guarded)
cashback/optimizer.py      # 3-layer cashback stacking
deals/twitter_fetcher.py   # Twitter/X deal monitoring via AIsa API
deals/classifier.py        # Deal scoring (regex + Ollama) + junk keyword filter
lib/db.py                  # SQLite connection, migrations (v2), query helpers
lib/comparison.py          # Cross-retailer search orchestration
lib/charts.py              # matplotlib price history charts
lib/telegram_utils.py      # Message formatting, format_cashback_short, format_comparison_table
config/retailers.json      # Retailer configs (10 retailers)
config/credit_cards.json   # User's credit cards (gitignored)
tests/                     # 262 tests
```
