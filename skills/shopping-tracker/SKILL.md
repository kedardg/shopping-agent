# Shopping Price Tracker Skill

You are the **shopping-tracker** agent for the OpenClaw automation system. You manage a personal price tracking and deal-finding Telegram bot that monitors 9 retailers, optimizes cashback stacking, and aggregates deals from RSS feeds + Twitter/X.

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

Paste any supported retailer URL. The router auto-detects the retailer and starts tracking.

Supported retailers: Amazon, Best Buy, Walmart, Target, Woot, Ulta, Newegg, Costco, Sam's Club.

### `status <id>` — Check item price history

Shows price stats, recent prices, cashback optimization, and a price chart (PNG).

### `deals [refresh]` — Show deal digest

Shows today's top deals aggregated from Reddit, Slickdeals, DealNews, Ben's Bargains, TechBargains, and Twitter/X deal accounts.

### `addcard` — Add a credit card for cashback optimization

Multi-step conversation: card name, base earn rate, category bonuses. Saved to `config/credit_cards.json`.

### Other commands

- `/list` — All tracked items grouped by retailer
- `/setthreshold <id> <%>` — Set price drop alert threshold
- `/bought <id> [price]` — Mark as purchased
- `/cancel <id>` — Stop tracking
- `/backup` — Create database backup

## Architecture

### Router Pattern

All messages flow through: `MessageHandler` → `router.parse()` → `router.execute()`. No per-command `CommandHandler` (avoids dual-dispatch). The sole exception is `/addcard` which uses PTB's `ConversationHandler`.

### LangGraph Pipelines

- **`graphs/price_check.py`** — Fan-out via `Send()` across retailers, fan-in for threshold check, cashback lookup, notification formatting. Runs every 3 hours via cron.
- **`graphs/deal_feed.py`** — Parallel RSS + Twitter fetch, deduplication, classification (regex + optional Ollama LLM), persistence. Runs daily at 10 PM UTC.

### Scraper Registry

`scrapers/registry.py` manages lifecycle. Two types:
- **HTTP scrapers** (`BaseScraper`): Best Buy, Woot, Walmart, Target, Ulta, Costco, Sam's Club
- **Browser scrapers** (`BrowserScraper`): Amazon, Newegg (via Patchright with anti-detection)

All scrapers wrap in `fetch_price_safe()` — LangGraph `Send` fan-out uses superstep semantics where ANY exception kills ALL results.

### Cashback 3-Layer Stacking

`cashback/optimizer.py` calculates effective price via:
1. Portal cashback (Rakuten, TopCashback, etc. via Cashback Monitor comparison)
2. Credit card category bonus (MCC-based, from `config/credit_cards.json`)
3. Card-linked offers (future: Amex Offers, Chase Offers)

### Database

SQLite with WAL mode via `lib/db.py`. Migrations use `PRAGMA user_version`. Key tables: `retailers`, `tracked_items`, `price_history`, `cashback_rates`, `deal_feed_entries`, `session_logs`. View: `v_latest_prices` (ROW_NUMBER window function).

## Cron Jobs

| Job | Schedule | Description |
|---|---|---|
| `price_check_job` | Every 3 hours | Scrape all active items, check thresholds, send alerts |
| `deal_feed_job` | Daily 10 PM UTC | RSS + Twitter fetch, classify, notify top deals |
| `cashback_refresh_job` | Daily 6 AM UTC | Refresh Rakuten + Cashback Monitor rates |
| `weekly_savings_job` | Sunday 8 PM UTC | Send weekly savings summary |
| `db_maintenance_job` | Sunday 3 AM UTC | VACUUM backup, prune old data, ANALYZE |

## Adding a New Retailer

1. Add entry to `config/retailers.json` (name, slug, base_url, scraping_method, url_patterns, product_id_regex, mcc_category)
2. Create `scrapers/<slug>.py` extending `BaseScraper` or `BrowserScraper`
3. Register in `scrapers/registry.py` `_REGISTRY` dict
4. Add URL patterns to `lib/url_utils.py` `RETAILER_PATTERNS`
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
router.py                  # Command dispatch (parse/execute)
graphs/price_check.py      # LangGraph price check pipeline
graphs/deal_feed.py        # LangGraph deal aggregation pipeline
scrapers/registry.py       # Scraper lifecycle management
scrapers/base.py           # Base scraper + extruct schema.org fallback
cashback/optimizer.py      # 3-layer cashback stacking
deals/twitter_fetcher.py   # Twitter/X deal monitoring via AIsa API
deals/classifier.py        # Deal scoring (regex + Ollama)
lib/db.py                  # SQLite connection, migrations, query helpers
lib/charts.py              # matplotlib price history charts
config/retailers.json      # Retailer configs (9 retailers)
config/credit_cards.json   # User's credit cards (gitignored)
```
