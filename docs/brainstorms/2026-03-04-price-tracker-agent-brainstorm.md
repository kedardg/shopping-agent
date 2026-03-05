# Brainstorm: Personal AI Price Tracker & Deal-Finding Agent

**Date:** 2026-03-04
**Status:** Brainstorm complete, ready for planning

## What We're Building

A personal Telegram bot that tracks prices across mainstream US retailers (Amazon, Best Buy, Target, Walmart, Ulta, Newegg, Costco, Sam's Club, Woot), optimizes cashback stacking across credit cards and shopping portals, and surfaces deals from Reddit, Slickdeals, and RSS feeds. Runs as an OpenClaw skill on a Mac Mini M4 (16GB) alongside the existing openclaw-research system.

Four core subsystems:
1. **Price tracking** -- scrape/API-poll retailer prices every 3 hours, alert on drops
2. **Cashback optimization** -- calculate effective price using portal + card + linked offers
3. **Deal feed aggregation** -- RSS/API deal sources, deduplicated, LLM-classified via local Ollama
4. **Telegram interface** -- commands for tracking, listing, status, deal digests

## Why This Approach

### Hybrid Router + LangGraph Architecture

The existing openclaw-research system uses a deterministic `router.py` for Telegram command dispatch -- proven, fast, and reliable. The shopping bot adopts the same pattern for command ingress. However, multi-step pipelines (scrape all retailers in parallel -> check thresholds -> lookup cashback -> format alerts -> send notifications) benefit from LangGraph's stateful orchestration, crash recovery via checkpointing, and parallel node execution.

**Decision:** Router handles Telegram command dispatch. LangGraph subgraphs handle complex pipeline orchestration. Exact graph boundaries to be decided during planning.

### OpenClaw Skill Integration

Follows the `skills/` directory pattern from openclaw-research. Shopping becomes another skill the OpenClaw brain can invoke. Separate Telegram bot token and process, but integrated into the same OpenClaw gateway on the Mac Mini.

### SQLite + JSON Config Persistence

- **SQLite (WAL mode)** for time-series data: price_history, deal_feed_entries, session_logs, cashback_rates
- **JSON config files** for static/editable config: retailer definitions, credit card profiles, category mappings, feed URLs

This matches the research system's JSON config pattern while using SQLite where relational queries are essential. DuckDB is a future option if price_history exceeds ~10M rows and aggregate queries slow down.

### Local Ollama for Deal Classification

Mac Mini M4 with 16GB RAM runs Ollama natively. Zero recurring LLM cost. Llama 3.x (or similar) handles deal classification -- extracting product name, price, discount percentage, category, and relevance score from RSS entries. ~200 tokens per deal, ~100-200 deals/day.

### Separate Telegram Bot

New BotFather token, independent process. Clean separation from the research bot. No coupling between systems.

## Key Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Architecture | Hybrid router + LangGraph | Router for commands (proven), LangGraph for multi-step pipelines (crash recovery, parallelism) |
| Telegram | Separate bot | No coupling with research system |
| Persistence | SQLite + JSON configs | SQLite for time-series, JSON for editable config |
| LLM | Local Ollama on Mac Mini | Zero cost, 16GB RAM sufficient |
| Deployment | Mac Mini M4 (16GB) | Already runs research bot, Playwright, Chrome |
| Cashback data | Playwright scraping of Cashback Monitor | Covers 43 portals from one source |
| Retailers | All mainstream US retailers | Amazon, Best Buy, Target, Walmart, Ulta, Newegg, Costco, Sam's Club, Woot |
| OpenClaw | Skill integration | Follow research system's skills/ pattern |
| DB scaling | DuckDB if needed | Only if price_history exceeds ~10M rows |
| MVP scope | Full system (all phases) | User wants complete implementation, not minimal validation |

## Retailer Data Access Strategy

### Tier 1 -- Free Official APIs ($0/month)
- **Best Buy**: Developer API (5 req/sec, full product data)
- **Woot**: Developer API (1 req/sec, 1000/day, daily deals)

### Tier 2 -- Free Undocumented Endpoints ($0/month, fragile)
- **Walmart**: `__NEXT_DATA__` extraction from product pages (no headless browser needed)
- **Target**: Redsky internal API + TGT_DATA extraction

### Amazon Strategy (phased)
- **Primary (free, experimental)**: Load Keepa extension in Playwright persistent context, extract price history via DOM or network interception. Research feasibility during planning.
- **Fallback (paid)**: Keepa API (~$21-54/month) if extension approach is not viable.

### Tier 3 -- Paid Third-Party APIs (fallback)
- **Target fallback**: RedCircle API ($15/month) if Redsky breaks
- **Walmart fallback**: BlueCart API ($15/month)

### Tier 4 -- Scraping
- **Ulta**: httpx + BeautifulSoup (clean HTML, no login required)
- **Newegg**: Playwright + anti-bot handling (reCAPTCHA, proxies)
- **Costco/Sam's Club**: Third-party API ($49-99/month) or ScraperAPI

### Fallback Layer
- **Serper.dev**: 2,500 free Google Shopping queries/month
- **extruct**: schema.org JSON-LD extraction as universal fallback
- **Affiliate network APIs**: CJ Affiliate, Connexity (free with publisher account)

## Cashback Optimization Design

Three independent reward layers that always stack:
1. **Shopping portal** (pick highest): Rakuten, TopCashback, Chase Shopping, Citi, Discover
2. **Credit card category bonus**: Based on retailer MCC code
3. **Card-linked offers**: Amex Offers, Chase Offers (statement credits, independent of portal)

Cardinal rule: you cannot double-portal. One click-through portal per purchase.

Data source: Cashback Monitor (cashbackmonitor.com) via Playwright scraping. Aggregates 43 portals. Supplemented by direct Rakuten scraping for intraday rate changes.

## Deal Feed Sources (All Free)

| Source | Method | Refresh |
|--------|--------|---------|
| Reddit (6+ subs) | RSS | 30 min |
| Slickdeals (frontpage + popular) | RSS | 30 min |
| DealNews | RSS | Hourly |
| Woot | Official API | 3 hours |
| Ben's Bargains | RSS | Hourly |
| TechBargains | RSS | Hourly |

Twitter/X excluded ($200/month minimum API). Alternatives: IFTTT webhooks, RSS.app, self-hosted XRSS.

## Database Schema Highlights

- **retailers** -- registry with scraping method and API config
- **tracked_items** -- products with target price, threshold %, status
- **price_history** -- append-only snapshots indexed by (item, time)
- **cashback_rates** -- portal rates, unique by (retailer, source)
- **credit_cards** -- JSON category_bonuses field for MCC mapping
- **deal_feed_entries** -- deduped by URL, LLM relevance score
- **session_logs** -- purchase/cancellation tracking
- **v_latest_prices** -- convenience view for current prices

## Cron Schedule

| Job | Schedule | Description |
|-----|----------|-------------|
| Price check | Every 3 hours | Scrape all active items, threshold check, alert |
| Deal aggregation | Daily 2 PM PST | RSS fetch, dedup, Ollama classify, digest |
| Cashback refresh | Daily 6 AM UTC | Scrape Cashback Monitor + Rakuten |
| DB maintenance | Weekly Sunday 3 AM | VACUUM, prune old price_history |

## Phased Implementation

### Phase 1 -- Foundation + Free Retailers (Weeks 1-3)
- Project structure, SQLite schema, JSON configs
- Telegram bot (separate token) with python-telegram-bot v22+
- Deterministic router for command dispatch
- Best Buy API + Woot API scrapers
- RSS deal feed aggregation (Reddit, Slickdeals, DealNews, etc.)
- 3-hour price check cron, daily deal digest cron
- Core commands: /track, /list, /status, /deals, /bought, /cancel

### Phase 2 -- Paid APIs + Cashback (Weeks 4-6)
- Keepa API (Amazon), free endpoints for Target + Walmart
- Cashback Monitor Playwright scraper
- Credit card configuration (/addcard)
- Cashback optimization engine
- Ollama deal classification pipeline
- Inline keyboards, /setthreshold

### Phase 3 -- Full Coverage + Polish (Weeks 7-10)
- Ulta scraper, Newegg (Playwright), Costco/Sam's Club evaluation
- OpenClaw skill wrapper
- Price history visualization (matplotlib charts)
- Weekly savings summary
- DB maintenance automation

## Estimated Costs

| Item | Monthly Cost |
|------|-------------|
| Amazon (extension or Keepa) | $0-54 |
| VPS / Mac Mini electricity | ~$5 |
| LLM (local Ollama) | $0 |
| **Phase 1 total** | **~$5** |
| **Full build total** | **~$75-90** |

Optional: RedCircle ($15), BlueCart ($15), ScraperAPI ($49), residential proxies ($10).

## Risks

1. **Scraper fragility**: Walmart `__NEXT_DATA__` and Target Redsky can break without notice. Mitigation: extruct/schema.org fallback, Serper.dev catch-all.
2. **Cashback Monitor dependency**: Single point of failure for portal rates. No equivalent alternative aggregator.
3. **Rate limiting**: Per-domain rate limiters with 2s+ delays. API-based retailers are safe.
4. **Amazon cost**: If the Chrome extension approach fails, Keepa at ~$21-54/month becomes the single largest cost driver.
5. **3-hour poll cycle**: Flash sales under 3 hours may be missed. Acceptable for personal use.

## Resolved Questions

1. **Shared code**: Copy and adapt utilities from openclaw-research into own lib/. Independent evolution, no cross-project dependency.
2. **Amazon pricing**: Explore Chrome extension approach -- load Keepa or similar extension in Playwright persistent context, extract price history data via DOM injection or network interception. Research feasibility during planning before committing to paid Keepa API.

## Open Questions (To Resolve During Planning)

1. **LangGraph graph boundaries**: Which specific flows need LangGraph subgraphs vs. simple async function chains? Candidates: multi-retailer price scraping cycle, deal feed pipeline.
2. **Ollama model selection**: Which model balances deal classification quality vs. RAM usage on the Mac Mini? Llama 3.1 8B vs. Phi-3 vs. Mistral 7B.
3. **Chrome extension extraction feasibility**: Can Playwright load price-tracking extensions (Keepa, CamelCamelCamel) and extract their data? Does it work headless or need headed mode? Can we intercept extension API calls via `page.route()` or CDP network interception?
4. **Target Redsky API key**: Is the static key `9f36aeafbe60771e321a7cc95a78140772ab3e96` still valid as of March 2026?
5. **Keepa API fallback tier**: If Chrome extension approach fails, start with minimum ~$21/month or practical ~$54/month?
