# OpenClaw Shopping - Price Tracker & Deal Agent

## Quick Reference

- **Python**: 3.12+ (venv managed by uv)
- **Activate**: `source .venv/bin/activate`
- **Run bot**: `python main.py` (needs TELEGRAM_BOT_TOKEN and OWNER_CHAT_ID in .env)
- **Run tests**: `pytest`
- **Install deps**: `uv pip install -e ".[dev]"`

## Architecture

**Hybrid router + LangGraph design:**
- `router.py` — Deterministic command dispatch (parse/execute split)
- `graphs/price_check.py` — LangGraph StateGraph for parallel retailer scraping
- `graphs/deal_feed.py` — LangGraph StateGraph for RSS aggregation + classification
- `main.py` — PTB Application, single MessageHandler, cron via JobQueue

**Key pattern:** All Telegram messages flow through one `MessageHandler` → `router.parse()` → `router.execute()`. No `CommandHandler` per command (avoids dual-dispatch).

## Database

- SQLite + WAL mode via `lib/db.py`
- Migrations: `PRAGMA user_version` system (no Alembic)
- PRAGMAs set per-connection (foreign_keys is OFF by default!)
- `v_latest_prices` view uses ROW_NUMBER() window function

## Scrapers

- `scrapers/base.py` — HTTP-only scrapers (Best Buy, Woot, Walmart, Target, Ulta)
- `scrapers/browser.py` — Patchright-based scrapers (Amazon, Newegg)
- `scrapers/registry.py` — get_scraper() dispatch + lifecycle
- **All scrapers use `fetch_price_safe()` wrapper** — LangGraph Send fan-out kills ALL results if any branch raises

## Key Conventions

- Parameterized SQL queries only (no f-strings in SQL)
- `application.bot_data` for shared state (no globals)
- `asyncio.to_thread()` for sync libs (feedparser)
- Patchright (not Playwright) for browser scraping
- Config in `config/*.json`, secrets in `.env`
- `data/` directory is gitignored (SQLite DBs, backups)

## Project Structure

```
router.py          # Command dispatch
main.py            # Bot entry point
graphs/            # LangGraph state graphs
scrapers/          # Per-retailer scraping
cashback/          # Cashback optimization
deals/             # Deal feed aggregation
lib/               # Shared utilities (db, file_utils, url_utils, etc.)
config/            # JSON config files
data/              # Runtime data (gitignored)
tests/             # Test suite
```
