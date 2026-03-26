"""Deterministic Telegram command router.

Adapted from openclaw-research/router.py. Split into:
- parse() -- sync, no DB access, easily testable
- execute() -- async, DB access via handlers
"""

import html
import logging

from lib.url_utils import detect_retailer, extract_product_id
from lib.db import get_connection, seed_retailers, insert_price_history
from lib.file_utils import load_json
from lib.telegram_utils import (
    format_cashback_short,
    format_comparison_table,
    format_price,
    format_price_card,
)
from scrapers.registry import get_scraper, has_scraper
from cashback.optimizer import calculate_effective_price
from lib.charts import generate_price_chart
from lib.db import get_price_history_for_chart

log = logging.getLogger(__name__)

KNOWN_COMMANDS = {
    "/track", "/list", "/status", "/bought", "/cancel",
    "/setthreshold", "/deals", "/compare", "/help", "/backup",
}


def parse(message: str) -> dict:
    """Parse message into command + args. Sync, no DB access."""
    msg = message.strip()

    # URL detection: add to tracking
    retailer = detect_retailer(msg)
    if retailer:
        return {
            "handled": True,
            "command": "track_url",
            "url": msg,
            "retailer": retailer,
        }

    # Command parsing
    if not msg.startswith("/"):
        return {"handled": False, "reason": "not_command", "text": msg}

    parts = msg.split(maxsplit=1)
    cmd = parts[0].lower()
    args = parts[1] if len(parts) > 1 else ""

    if cmd in KNOWN_COMMANDS:
        return {"handled": True, "command": cmd.lstrip("/"), "args": args}

    return {"handled": True, "command": "unknown", "args": cmd}


async def execute(parsed: dict, chat_id: int) -> str | dict:
    """Execute a parsed command. Async, has DB access.

    Returns str for simple text responses, or dict with
    {"text": str, "chart_png": bytes} when a chart is available.
    """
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
        "compare": handle_compare,
        "help": handle_help,
        "backup": handle_backup,
        "unknown": handle_unknown,
    }

    handler = handlers.get(cmd, handle_unknown)
    return await handler(parsed, chat_id)


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

async def handle_help(parsed: dict, chat_id: int) -> str:
    return (
        "<b>Price Tracker Commands</b>\n\n"
        "/track &lt;url&gt; - Track a product by URL\n"
        "/list - Show all tracked items\n"
        "/status &lt;id&gt; - Price history + cashback for an item\n"
        "/compare &lt;id&gt; - Cross-retailer price comparison\n"
        "/setthreshold &lt;id&gt; &lt;%&gt; - Set price drop alert threshold\n"
        "/bought &lt;id&gt; [price] - Mark item as purchased\n"
        "/cancel &lt;id&gt; - Stop tracking an item\n"
        "/addcard - Add a credit card for cashback optimization\n"
        "/deals - Today's deal digest\n"
        "/backup - Create database backup"
    )


async def handle_track(parsed: dict, chat_id: int) -> str:
    """Track a product by URL (from /track <url> command)."""
    url = parsed.get("args", "").strip()
    if not url:
        return "Usage: /track &lt;product URL&gt;"

    retailer = detect_retailer(url)
    if not retailer:
        return "Could not detect retailer from URL. Supported: Best Buy, Woot, Amazon, Walmart, Target, Ulta, Newegg, Costco, Sam's Club, Micro Center"

    return await _track_item(url, retailer)


async def handle_track_url(parsed: dict, chat_id: int) -> str:
    """Track a product from a bare URL (auto-detected by parse)."""
    url = parsed.get("url", "")
    retailer = parsed.get("retailer", {})
    return await _track_item(url, retailer)


async def _track_item(url: str, retailer: dict) -> str | dict:
    """Shared logic for tracking an item.

    Returns str for simple text, or dict with trigger_comparison metadata
    when a UPC was extracted (signals handle_message to schedule comparison).
    """
    product_id = extract_product_id(url, retailer)
    name = product_id or url.split("/")[-1][:60]

    conn = await get_connection()
    # Get retailer ID
    row = await conn.execute_fetchall(
        "SELECT id FROM retailers WHERE slug = ?", (retailer["slug"],)
    )
    if not row:
        return f"Retailer '{retailer['name']}' not found in database. Run migrations first."
    retailer_id = row[0][0]

    # Check for duplicate
    existing = await conn.execute_fetchall(
        "SELECT id FROM tracked_items WHERE url = ? AND status = 'active'", (url,)
    )
    if existing:
        return f"Already tracking this item (ID: {existing[0][0]})"

    # Insert
    cursor = await conn.execute(
        "INSERT INTO tracked_items (name, url, product_id, retailer_id) VALUES (?, ?, ?, ?)",
        (name, url, product_id, retailer_id),
    )
    await conn.commit()
    item_id = cursor.lastrowid

    lines = [
        f"Now tracking: <b>{html.escape(name)}</b>",
        f"Retailer: {html.escape(retailer['name'])}",
        f"ID: {item_id}",
        f"Threshold: 10% (change with /setthreshold {item_id} &lt;%&gt;)",
    ]

    # Initial price scrape
    upc = None
    slug = retailer["slug"]
    if has_scraper(slug):
        scraper = get_scraper(slug)
        item_dict = {
            "id": item_id, "name": name, "url": url,
            "product_id": product_id, "retailer_id": retailer_id,
        }
        result = await scraper.fetch_price_safe(item_dict)
        if result.get("error"):
            lines.append(f"\nInitial scrape failed: {result['error']}")
        else:
            await insert_price_history(result)
            lines.append(f"\nCurrent price: {format_price(result.get('price'))}")
            if result.get("sale_price"):
                lines.append(f"Sale: {format_price(result['sale_price'])}")
            # Update item name and UPC if scraper returned them
            scraped_name = result.get("name")
            upc = result.get("upc")
            if scraped_name and scraped_name != product_id:
                await conn.execute(
                    "UPDATE tracked_items SET name = ? WHERE id = ?",
                    (scraped_name, item_id),
                )
                lines[0] = f"Now tracking: <b>{html.escape(scraped_name)}</b>"
            if upc:
                await conn.execute(
                    "UPDATE tracked_items SET upc = ? WHERE id = ?",
                    (upc, item_id),
                )
            if scraped_name or upc:
                await conn.commit()
    else:
        lines.append(f"\nNo scraper available for {retailer['name']} yet (Phase 2+)")

    response = "\n".join(lines)

    # Signal for background cross-retailer comparison if UPC available
    if upc:
        lines.append("\nSearching other retailers...")
        return {
            "text": "\n".join(lines),
            "trigger_comparison": {"item_id": item_id},
        }

    return response


async def handle_list(parsed: dict, chat_id: int) -> str:
    """List all active tracked items grouped by retailer."""
    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT ti.id, ti.name, ti.target_price, ti.threshold_pct,
                  ti.group_id,
                  r.name as retailer_name, r.slug as retailer_slug,
                  vlp.price, vlp.sale_price, vlp.in_stock
           FROM tracked_items ti
           JOIN retailers r ON ti.retailer_id = r.id
           LEFT JOIN v_latest_prices vlp ON vlp.item_id = ti.id
           WHERE ti.status = 'active'
           ORDER BY r.name, ti.name"""
    )
    if not rows:
        return "No items being tracked. Use /track &lt;url&gt; to add one."

    lines = ["<b>Tracked Items</b>\n"]
    current_retailer = None
    for row in rows:
        if row["retailer_name"] != current_retailer:
            current_retailer = row["retailer_name"]
            lines.append(f"\n<b>{html.escape(current_retailer)}</b>")
        price_str = format_price(row["price"]) if row["price"] is not None else "no price yet"
        stock = "" if row["in_stock"] is None else (" (OOS)" if not row["in_stock"] else "")
        target = f" | target {format_price(row['target_price'])}" if row["target_price"] else ""
        group = f" [G{row['group_id']}]" if row["group_id"] else ""
        lines.append(f"  [{row['id']}] {html.escape(row['name'])} - {price_str}{stock}{target}{group}")

    return "\n".join(lines)


async def handle_status(parsed: dict, chat_id: int) -> str:
    """Show price history and details for a specific item."""
    args = parsed.get("args", "").strip()
    if not args or not args.isdigit():
        return "Usage: /status &lt;item ID&gt;"

    item_id = int(args)
    conn = await get_connection()

    # Get item info
    item_rows = await conn.execute_fetchall(
        """SELECT ti.*, r.name as retailer_name, r.slug as retailer_slug
           FROM tracked_items ti JOIN retailers r ON ti.retailer_id = r.id
           WHERE ti.id = ?""",
        (item_id,),
    )
    if not item_rows:
        return f"Item {item_id} not found."

    item = item_rows[0]

    # Get price stats
    stats = await conn.execute_fetchall(
        """SELECT MIN(price) as min_price, MAX(price) as max_price,
                  AVG(price) as avg_price, COUNT(*) as total
           FROM price_history WHERE item_id = ?""",
        (item_id,),
    )

    lines = [
        f"<b>{html.escape(item['name'])}</b>",
        f"Retailer: {html.escape(item['retailer_name'])}",
        f"Status: {item['status']}",
        f"Threshold: {item['threshold_pct']}%",
    ]
    if item["target_price"]:
        lines.append(f"Target: {format_price(item['target_price'])}")
    if item["url"]:
        lines.append(f"URL: {item['url']}")
    if item["group_id"]:
        lines.append(f"Product group: G{item['group_id']} (/compare {item_id})")

    s = stats[0]
    if s["total"] > 0:
        lines.append(f"\n<b>Price History</b> ({s['total']} data points)")
        lines.append(f"  Min: {format_price(s['min_price'])}")
        lines.append(f"  Max: {format_price(s['max_price'])}")
        lines.append(f"  Avg: {format_price(s['avg_price'])}")

    # Latest 5 prices
    recent = await conn.execute_fetchall(
        "SELECT price, fetched_at FROM price_history WHERE item_id = ? ORDER BY fetched_at DESC LIMIT 5",
        (item_id,),
    )
    if recent:
        lines.append("\nRecent prices:")
        for r in recent:
            lines.append(f"  {format_price(r['price'])} @ {r['fetched_at']}")

    # Effective price with cashback optimization
    latest_price = recent[0]["price"] if recent else None
    if latest_price and latest_price > 0:
        optimized = await calculate_effective_price(latest_price, item["retailer_name"])
        if optimized:
            lines.append(f"\n<b>Best Cashback</b>")
            lines.append(f"  Card: {optimized['card']}")
            if optimized.get("portal"):
                lines.append(f"  Portal: {optimized['portal']} ({optimized['portal_pct']}%)")
            lines.append(f"  Card bonus: {optimized['card_bonus_pct']}%")
            lines.append(f"  Total return: {optimized['total_return_pct']}%")
            lines.append(f"  Effective: {format_price(optimized['effective_price'])}")

    text = "\n".join(lines)

    # Generate price chart if we have enough data points
    history = await get_price_history_for_chart(item_id)
    chart_png = await generate_price_chart(dict(item), history)
    if chart_png:
        return {"text": text, "chart_png": chart_png}

    return text


async def handle_bought(parsed: dict, chat_id: int) -> str:
    """Mark item as purchased and log to session_logs."""
    args = parsed.get("args", "").strip().split()
    if not args or not args[0].isdigit():
        return "Usage: /bought &lt;item ID&gt; [final price]"

    item_id = int(args[0])
    final_price = float(args[1]) if len(args) > 1 else None

    conn = await get_connection()
    row = await conn.execute_fetchall(
        "SELECT id, name, status, group_id FROM tracked_items WHERE id = ?", (item_id,)
    )
    if not row:
        return f"Item {item_id} not found."
    if row[0]["status"] != "active":
        return f"Item {item_id} is already {row[0]['status']}."

    await conn.execute(
        "UPDATE tracked_items SET status = 'bought' WHERE id = ?", (item_id,)
    )
    await conn.execute(
        "INSERT INTO session_logs (item_id, action, final_price) VALUES (?, 'bought', ?)",
        (item_id, final_price),
    )

    # Auto-cancel other items in the same product group
    cancelled_count = 0
    if row[0]["group_id"]:
        group_id = row[0]["group_id"]
        result = await conn.execute(
            "UPDATE tracked_items SET status = 'cancelled' WHERE group_id = ? AND id != ? AND status = 'active'",
            (group_id, item_id),
        )
        cancelled_count = result.rowcount

    await conn.commit()

    price_str = f" for {format_price(final_price)}" if final_price else ""
    msg = f"Marked <b>{html.escape(row[0]['name'])}</b> as bought{price_str}."
    if cancelled_count > 0:
        msg += f"\nAuto-cancelled {cancelled_count} other retailer(s) in the same product group."
    return msg


async def handle_cancel(parsed: dict, chat_id: int) -> str:
    """Stop tracking an item."""
    args = parsed.get("args", "").strip()
    if not args or not args.isdigit():
        return "Usage: /cancel &lt;item ID&gt;"

    item_id = int(args)
    conn = await get_connection()
    row = await conn.execute_fetchall(
        "SELECT id, name, status FROM tracked_items WHERE id = ?", (item_id,)
    )
    if not row:
        return f"Item {item_id} not found."
    if row[0]["status"] != "active":
        return f"Item {item_id} is already {row[0]['status']}."

    await conn.execute(
        "UPDATE tracked_items SET status = 'cancelled' WHERE id = ?", (item_id,)
    )
    await conn.execute(
        "INSERT INTO session_logs (item_id, action) VALUES (?, 'cancelled')",
        (item_id,),
    )
    await conn.commit()

    return f"Stopped tracking <b>{html.escape(row[0]['name'])}</b>."


async def handle_setthreshold(parsed: dict, chat_id: int) -> str:
    """Update price drop threshold for an item."""
    args = parsed.get("args", "").strip().split()
    if len(args) < 2 or not args[0].isdigit():
        return "Usage: /setthreshold &lt;item ID&gt; &lt;percentage&gt;"

    item_id = int(args[0])
    try:
        pct = float(args[1].rstrip("%"))
    except ValueError:
        return "Threshold must be a number (e.g. 15 or 15%)."

    if pct <= 0 or pct > 100:
        return "Threshold must be between 0 and 100."

    conn = await get_connection()
    row = await conn.execute_fetchall(
        "SELECT id, name FROM tracked_items WHERE id = ? AND status = 'active'", (item_id,)
    )
    if not row:
        return f"Active item {item_id} not found."

    await conn.execute(
        "UPDATE tracked_items SET threshold_pct = ? WHERE id = ?", (pct, item_id)
    )
    await conn.commit()

    return f"Threshold for <b>{html.escape(row[0]['name'])}</b> set to {pct}%."


async def handle_deals(parsed: dict, chat_id: int) -> str:
    """Show today's deal digest from cached entries.

    If 'refresh' is passed as args, trigger a fresh RSS fetch first.
    """
    args = parsed.get("args", "").strip().lower()

    # On-demand refresh: fetch + dedup + classify new deals
    if args == "refresh":
        from deals import rss_fetcher, dedup, classifier
        all_entries = []
        for feed_name in ["reddit_combined", "slickdeals_frontpage",
                          "slickdeals_popular", "dealnews",
                          "bens_bargains", "techbargains", "verge_deals"]:
            entries = await rss_fetcher.fetch(feed_name)
            all_entries.extend(entries)
        new_entries = await dedup.filter_new(all_entries)
        if new_entries:
            await classifier.classify_batch(new_entries)

    conn = await get_connection()
    rows = await conn.execute_fetchall(
        """SELECT title, url, price, source, score, discount_pct
           FROM deal_feed_entries
           WHERE DATE(fetched_at) = DATE('now')
             AND score >= 15
           ORDER BY score DESC
           LIMIT 10"""
    )
    if not rows:
        return (
            "No deals fetched today.\n"
            "The deal digest runs daily at 2 PM PST.\n"
            "Use /deals refresh to fetch now."
        )

    lines = ["<b>Today's Top Deals</b>\n"]
    for i, row in enumerate(rows, 1):
        line = f"{i}. <a href=\"{html.escape(row['url'])}\">{html.escape(row['title'])}</a>"
        if row["price"] is not None:
            line += f" - {format_price(row['price'])}"
        if row["discount_pct"] is not None:
            line += f" ({row['discount_pct']:.0f}% off)"
        if row["source"]:
            line += f" [{row['source']}]"
        lines.append(line)

    total = await conn.execute_fetchall(
        "SELECT COUNT(*) as cnt FROM deal_feed_entries WHERE DATE(fetched_at) = DATE('now') AND score >= 15"
    )
    total_count = total[0]["cnt"] if total else 0
    if total_count > 10:
        lines.append(f"\n<i>Showing top 10 of {total_count} deals today</i>")

    return "\n".join(lines)


async def handle_compare(parsed: dict, chat_id: int) -> str:
    """Show cross-retailer price comparison for an item's product group."""
    args = parsed.get("args", "").strip()
    if not args or not args.isdigit():
        return "Usage: /compare &lt;item ID&gt;"

    item_id = int(args)
    conn = await get_connection()

    # Get item with group info
    item_rows = await conn.execute_fetchall(
        """SELECT ti.id, ti.name, ti.group_id, r.name as retailer_name
           FROM tracked_items ti JOIN retailers r ON ti.retailer_id = r.id
           WHERE ti.id = ?""",
        (item_id,),
    )
    if not item_rows:
        return f"Item {item_id} not found."

    item = item_rows[0]
    if not item["group_id"]:
        return f"Item {item_id} is not part of a product group. No cross-retailer data available."

    # Load all group members with latest prices
    group_rows = await conn.execute_fetchall(
        """SELECT ti.id, ti.name, ti.status,
                  r.name as retailer_name,
                  vlp.price, vlp.in_stock
           FROM tracked_items ti
           JOIN retailers r ON ti.retailer_id = r.id
           LEFT JOIN v_latest_prices vlp ON vlp.item_id = ti.id
           WHERE ti.group_id = ?
           ORDER BY vlp.price ASC""",
        (item["group_id"],),
    )

    if not group_rows:
        return "No items found in this product group."

    # Build comparison data with effective prices
    results = []
    for row in group_rows:
        if row["status"] != "active":
            continue
        price = row["price"]
        if price is None:
            continue
        effective = await calculate_effective_price(price, row["retailer_name"])
        results.append({
            "retailer_name": row["retailer_name"],
            "price": price,
            "effective_price": effective["effective_price"] if effective else price,
            "cashback_summary": format_cashback_short(effective) if effective else "",
            "in_stock": bool(row["in_stock"]) if row["in_stock"] is not None else True,
        })

    if not results:
        return "No active items with prices in this product group."

    return format_comparison_table(item["name"], results)


async def handle_backup(parsed: dict, chat_id: int) -> str:
    """Create a VACUUM INTO backup of the database."""
    import os
    from datetime import datetime, timezone

    conn = await get_connection()
    backup_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "backups")
    os.makedirs(backup_dir, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(backup_dir, f"shopping_{ts}.db")

    await conn.execute(f"VACUUM INTO '{backup_path}'")
    size_mb = os.path.getsize(backup_path) / (1024 * 1024)
    return f"Backup created: {os.path.basename(backup_path)} ({size_mb:.1f} MB)"


async def handle_unknown(parsed: dict, chat_id: int) -> str:
    cmd = parsed.get("args", parsed.get("command", ""))
    return f"Unknown command: {cmd}. Try /help"
