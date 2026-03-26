"""Cross-retailer product search and comparison."""

import asyncio
import logging

from scrapers.registry import get_scraper, has_scraper
from cashback.optimizer import calculate_effective_price
from lib import db
from lib.telegram_utils import format_comparison_table, format_cashback_short

log = logging.getLogger(__name__)

# Only one comparison runs at a time (per performance review)
_comparison_lock = asyncio.Lock()

# HTTP scrapers first (fast), browser scrapers last (slow)
_HTTP_SLUGS = ["bestbuy", "walmart", "target", "ulta", "costco",
               "samsclub", "microcenter"]
_BROWSER_SLUGS = ["amazon", "newegg"]
_SEARCH_ORDER = _HTTP_SLUGS + _BROWSER_SLUGS


async def cross_retailer_search(
    source_retailer_slug: str,
    upc: str,
) -> list[dict]:
    """Search other retailers for the same product by UPC.

    Sequential with 2s delays. HTTP retailers first, browser retailers last.
    Returns list of matches with retailer info.
    """
    matches = []

    for slug in _SEARCH_ORDER:
        if slug == source_retailer_slug or slug == "woot":
            continue
        if not has_scraper(slug):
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
        conn = await db.get_connection()

        # 1. Load source item
        rows = await conn.execute_fetchall(
            """SELECT ti.id, ti.name, ti.url, ti.product_id, ti.upc,
                      ti.retailer_id, r.slug as retailer_slug, r.name as retailer_name
               FROM tracked_items ti
               JOIN retailers r ON ti.retailer_id = r.id
               WHERE ti.id = ?""",
            (item_id,),
        )
        if not rows:
            log.error("Comparison: item %d not found", item_id)
            return

        source = dict(rows[0])
        upc = source.get("upc")
        if not upc:
            log.info("Comparison: item %d has no UPC, skipping (v1 is UPC-only)", item_id)
            return

        # 2. Create product group and link source item
        group_id = await db.create_product_group(source["name"], upc)
        await conn.execute(
            "UPDATE tracked_items SET group_id = ? WHERE id = ?",
            (group_id, item_id),
        )
        await conn.commit()

        # 3. Search other retailers
        matches = await cross_retailer_search(source["retailer_slug"], upc)
        if not matches:
            log.info("Comparison: no matches found for UPC %s", upc)
            return

        # 4. Create tracked items for matches (dedup + batch)
        new_items = []
        for match in matches:
            # Dedup: skip if URL already tracked
            existing = await conn.execute_fetchall(
                "SELECT id FROM tracked_items WHERE url = ? AND status = 'active'",
                (match["url"],),
            )
            if existing:
                continue

            # Get retailer_id
            r_row = await conn.execute_fetchall(
                "SELECT id FROM retailers WHERE slug = ?",
                (match["retailer_slug"],),
            )
            if not r_row:
                continue
            retailer_id = r_row[0][0]

            cursor = await conn.execute(
                """INSERT INTO tracked_items
                   (name, url, product_id, retailer_id, group_id, upc)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (match["name"], match["url"], match["product_id"],
                 retailer_id, group_id, upc),
            )
            new_item_id = cursor.lastrowid

            # Insert initial price if available
            if match.get("price") is not None:
                await conn.execute(
                    """INSERT INTO price_history
                       (item_id, retailer_id, price, in_stock, sale_price)
                       VALUES (?, ?, ?, ?, ?)""",
                    (new_item_id, retailer_id, match["price"],
                     1 if match.get("in_stock", True) else 0,
                     match.get("sale_price")),
                )

            new_items.append({
                "item_id": new_item_id,
                "name": match["name"],
                "url": match["url"],
                "price": match.get("price"),
                "in_stock": match.get("in_stock", True),
                "retailer_name": match["retailer_name"],
                "retailer_slug": match["retailer_slug"],
            })

        await conn.commit()

        if not new_items:
            log.info("Comparison: all matches already tracked")
            return

        # 5. Build comparison data with effective prices
        comparison = []

        # Include source item
        source_price_rows = await conn.execute_fetchall(
            "SELECT price FROM price_history WHERE item_id = ? ORDER BY fetched_at DESC LIMIT 1",
            (item_id,),
        )
        source_price = source_price_rows[0]["price"] if source_price_rows else None
        if source_price:
            effective = await calculate_effective_price(source_price, source["retailer_name"])
            comparison.append({
                "retailer_name": source["retailer_name"],
                "price": source_price,
                "effective_price": effective["effective_price"] if effective else source_price,
                "cashback_summary": format_cashback_short(effective) if effective else "",
                "in_stock": True,
            })

        # Include new matches
        for item in new_items:
            if item["price"] is None:
                continue
            effective = await calculate_effective_price(item["price"], item["retailer_name"])
            comparison.append({
                "retailer_name": item["retailer_name"],
                "price": item["price"],
                "effective_price": effective["effective_price"] if effective else item["price"],
                "cashback_summary": format_cashback_short(effective) if effective else "",
                "in_stock": item.get("in_stock", True),
            })

        # 6. Format and send comparison message
        if comparison:
            message = format_comparison_table(source["name"], comparison)
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            except Exception as e:
                log.error("Failed to send comparison message: %s", e)


def format_cashback_short(effective: dict | None) -> str:
    """Format cashback info as a short summary string."""
    if not effective or effective["total_return_pct"] == 0:
        return ""
    parts = []
    if effective.get("portal"):
        parts.append(f"{effective['portal_pct']}% {effective['portal']}")
    parts.append(effective["card"])
    return " + ".join(parts)
