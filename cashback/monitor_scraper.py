"""Cashback Monitor scraper -- Patchright loads cashbackmonitor.com.

Searches retailer name, parses comparison table, extracts rates per portal.
Stores results via db.upsert_cashback_rate().
"""

import logging

from scrapers.browser import BrowserManager
from lib import db

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.cashbackmonitor.com/cashback-store/"


async def scrape_retailer_rates(
    retailer_name: str, browser_manager: BrowserManager
) -> list[dict]:
    """Scrape cashback rates for a single retailer from Cashback Monitor.

    Returns list of {"source": str, "rate_pct": float, "rate_type": str}.
    """
    # Convert retailer name to URL slug (e.g., "Best Buy" -> "best-buy")
    slug = retailer_name.lower().replace(" ", "-").replace("'", "")
    url = f"{SEARCH_URL}{slug}/"

    context = await browser_manager.new_context()
    try:
        page = await context.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)

        # Wait for rate table to appear
        try:
            await page.wait_for_selector("table.rate-table, .store-rates", timeout=10000)
        except Exception:
            log.debug("No rate table found for %s at %s", retailer_name, url)
            return []

        # Extract rates from the comparison table
        rates = await page.evaluate("""() => {
            const rows = document.querySelectorAll(
                'table.rate-table tbody tr, .store-rates .rate-row'
            );
            const results = [];
            for (const row of rows) {
                const portalEl = row.querySelector('td:first-child a, .portal-name');
                const rateEl = row.querySelector('td.rate, .rate-value');
                if (portalEl && rateEl) {
                    const portal = portalEl.textContent.trim();
                    const rateText = rateEl.textContent.trim();
                    // Parse "5.0%" or "$5 per $100" or "5x points"
                    const pctMatch = rateText.match(/(\\d+\\.?\\d*)\\s*%/);
                    if (pctMatch) {
                        results.push({
                            source: portal,
                            rate_pct: parseFloat(pctMatch[1]),
                            rate_type: 'cashback',
                        });
                    }
                }
            }
            return results;
        }""")

        log.info("Found %d cashback rates for %s", len(rates), retailer_name)
        return rates

    except Exception as e:
        log.warning("Failed to scrape Cashback Monitor for %s: %s", retailer_name, e)
        return []
    finally:
        await context.close()


async def refresh_all_rates(
    retailer_names: list[str], browser_manager: BrowserManager
) -> int:
    """Scrape rates for all retailers and persist to DB.

    Returns total number of rates upserted.
    """
    total = 0
    for name in retailer_names:
        rates = await scrape_retailer_rates(name, browser_manager)
        for rate in rates:
            await db.upsert_cashback_rate(name, rate["source"], rate["rate_pct"], rate["rate_type"])
            total += 1
    log.info("Refreshed cashback rates: %d total across %d retailers", total, len(retailer_names))
    return total
