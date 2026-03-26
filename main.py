"""Telegram bot entry point.

Single MessageHandler routes everything through router.py.
No CommandHandler per command (router-only dispatch).
ConversationHandler for /addcard is the sole exception (Phase 2).
"""

import logging
import os
from datetime import datetime, time, timezone

from dotenv import load_dotenv
load_dotenv()

from telegram.ext import (
    ApplicationBuilder,
    MessageHandler,
    ConversationHandler,
    CommandHandler,
    CallbackQueryHandler,
    filters,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from graphs.price_check import build_price_check_graph
from graphs.deal_feed import build_deal_feed_graph
from deals.rss_fetcher import close_client as close_rss_client
from lib.db import get_connection, run_migrations, seed_retailers, close_connection
from lib.file_utils import load_json
from lib.log_utils import setup_logging
from lib.telegram_utils import split_message, format_price
from scrapers.registry import init_scrapers, close_scrapers, get_all_slugs
from cashback.optimizer import reload_cards
from router import parse, execute

log = logging.getLogger(__name__)

OWNER_CHAT_ID = int(os.environ.get("OWNER_CHAT_ID", "0"))
CONFIG_DIR = os.path.join(os.path.dirname(__file__), "config")
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")


async def post_init(application):
    """Initialize DB, scrapers, LangGraph checkpointer, cron jobs."""
    # DB setup
    conn = await get_connection()
    await run_migrations(conn)

    # Seed retailers from config
    retailers = load_json(os.path.join(CONFIG_DIR, "retailers.json"), default=[])
    await seed_retailers(conn, retailers)

    # Initialize scraper registry
    await init_scrapers(retailers)

    # LangGraph checkpointer (async context manager lifecycle)
    os.makedirs(DATA_DIR, exist_ok=True)
    checkpointer_cm = AsyncSqliteSaver.from_conn_string(
        os.path.join(DATA_DIR, "checkpoints.db")
    )
    checkpointer = await checkpointer_cm.__aenter__()
    application.bot_data["_checkpointer_cm"] = checkpointer_cm
    await checkpointer.setup()

    # Compile graphs with checkpointer
    price_graph = build_price_check_graph().compile(checkpointer=checkpointer)
    deal_graph = build_deal_feed_graph().compile(checkpointer=checkpointer)

    # Store shared state in bot_data (not global state)
    application.bot_data["retailers"] = retailers
    application.bot_data["feeds"] = load_json(os.path.join(CONFIG_DIR, "feeds.json"), default={})
    application.bot_data["checkpointer"] = checkpointer
    application.bot_data["price_graph"] = price_graph
    application.bot_data["deal_graph"] = deal_graph

    # Register cron jobs via PTB JobQueue
    jq = application.job_queue
    if jq:
        # Price check every 3 hours
        jq.run_repeating(
            price_check_job, interval=3 * 3600, first=10, name="price_check"
        )
        # Deal digest daily at 10 PM UTC (2 PM PST)
        jq.run_daily(
            deal_aggregation_job,
            time=time(hour=22, minute=0, tzinfo=timezone.utc),
            name="deal_feed",
        )
        # Cashback rate refresh daily at 6 AM UTC
        jq.run_daily(
            cashback_refresh_job,
            time=time(hour=6, minute=0, tzinfo=timezone.utc),
            name="cashback_refresh",
        )
        # Weekly savings summary every Sunday at 8 PM UTC
        jq.run_daily(
            weekly_savings_job,
            time=time(hour=20, minute=0, tzinfo=timezone.utc),
            days=(6,),  # Sunday only
            name="weekly_savings",
        )
        # Weekly DB maintenance: backup, prune, analyze (Sunday 3 AM UTC)
        jq.run_daily(
            db_maintenance_job,
            time=time(hour=3, minute=0, tzinfo=timezone.utc),
            days=(6,),  # Sunday only
            name="db_maintenance",
        )

    # Register command menu for Telegram auto-suggest on /
    from telegram import BotCommand
    await application.bot.set_my_commands([
        BotCommand("track", "Track a product by URL"),
        BotCommand("list", "Show all tracked items"),
        BotCommand("status", "Price history for an item"),
        BotCommand("compare", "Cross-retailer price comparison"),
        BotCommand("deals", "Today's deal digest"),
        BotCommand("setthreshold", "Set price drop alert threshold"),
        BotCommand("bought", "Mark item as purchased"),
        BotCommand("cancel", "Stop tracking an item"),
        BotCommand("addcard", "Add a credit card for cashback"),
        BotCommand("backup", "Create database backup"),
        BotCommand("help", "Show all commands"),
    ])

    log.info("Bot initialized: %d retailers loaded", len(retailers))


async def post_shutdown(application):
    """Clean up resources on shutdown."""
    checkpointer_cm = application.bot_data.get("_checkpointer_cm")
    if checkpointer_cm:
        await checkpointer_cm.__aexit__(None, None, None)
    await close_scrapers()
    await close_rss_client()
    await close_connection()
    log.info("Bot shut down")


async def handle_message(update, context):
    """Single entry point for all messages. Chat ID allowlist enforced."""
    if not update.message or not update.message.text:
        return

    if OWNER_CHAT_ID and update.effective_chat.id != OWNER_CHAT_ID:
        return  # Silently ignore unauthorized users

    parsed = parse(update.message.text)

    if not parsed["handled"]:
        await update.message.reply_text(
            "I handle commands like /track, /list, /deals. Try /help"
        )
        return

    response = await execute(parsed, update.effective_chat.id)

    # Schedule background comparison if signaled by _track_item()
    if isinstance(response, dict) and response.get("trigger_comparison"):
        data = response["trigger_comparison"]
        jq = context.application.job_queue
        if jq:
            jq.run_once(
                comparison_job, when=0,
                data={"item_id": data["item_id"], "chat_id": update.effective_chat.id},
            )
        response = response["text"]  # Send the text part immediately

    # Handle dict response with optional chart PNG
    if isinstance(response, dict):
        text = response.get("text", "")
        chart_png = response.get("chart_png")
        for chunk in split_message(text):
            await update.message.reply_text(chunk, parse_mode="HTML")
        if chart_png:
            import io
            await update.message.reply_photo(
                photo=io.BytesIO(chart_png), caption="Price History"
            )
    else:
        for chunk in split_message(response):
            await update.message.reply_text(chunk, parse_mode="HTML")


async def price_check_job(context):
    """Cron job: run price check graph with inline keyboards on alerts."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    graph = context.application.bot_data.get("price_graph")
    if not graph:
        log.error("Price graph not initialized")
        return

    # Time-bucketed thread_id for crash recovery
    thread_id = f"price_check_{datetime.utcnow().strftime('%Y%m%d_%H')}"
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": 3}

    try:
        result = await graph.ainvoke(
            {
                "items": [],
                "results": [],
                "alerts": [],
                "cashback": [],
                "notifications": [],
                "chat_id": OWNER_CHAT_ID,
            },
            config,
        )

        # Check scraper error rate
        results = result.get("results", [])
        errors = [r for r in results if r.get("error")]
        total = len(results)
        if total > 1 and len(errors) / total > 0.5:
            error_msg = (
                f"<b>Scraper Alert</b>\n"
                f"{len(errors)}/{total} scrapers failed ({len(errors)/total*100:.0f}%)\n\n"
                + "\n".join(f"- item {e.get('item_id')}: {e.get('error', '?')[:60]}" for e in errors[:5])
            )
            await context.bot.send_message(
                chat_id=OWNER_CHAT_ID, text=error_msg, parse_mode="HTML"
            )

        # Send notifications with inline keyboards
        notifications = result.get("notifications", [])
        if notifications:
            bot = context.bot
            for notif in notifications:
                text = notif.get("text", str(notif)) if isinstance(notif, dict) else str(notif)
                item_id = notif.get("item_id") if isinstance(notif, dict) else None

                keyboard = None
                if item_id:
                    keyboard = InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("Mark Bought", callback_data=f"bought:{item_id}"),
                            InlineKeyboardButton("View History", callback_data=f"status:{item_id}"),
                            InlineKeyboardButton("Refresh", callback_data=f"refresh:{item_id}"),
                        ]
                    ])

                for chunk in split_message(text):
                    await bot.send_message(
                        chat_id=OWNER_CHAT_ID,
                        text=chunk,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                    keyboard = None  # Only attach keyboard to first chunk

            log.info("Sent %d price alerts", len(notifications))
        else:
            log.info("Price check complete, no alerts")

    except Exception as e:
        log.error("Price check failed: %s", e, exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=OWNER_CHAT_ID,
                text=f"Price check failed: {e}",
            )
        except Exception:
            pass


async def deal_aggregation_job(context):
    """Cron job: run deal feed graph, send digest to owner."""
    graph = context.application.bot_data.get("deal_graph")
    if not graph:
        log.error("Deal graph not initialized")
        return

    thread_id = f"deal_feed_{datetime.utcnow().strftime('%Y%m%d')}"
    config = {"configurable": {"thread_id": thread_id}}

    try:
        result = await graph.ainvoke(
            {
                "raw_entries": [],
                "new_entries": [],
                "classified": [],
                "digest": "",
                "chat_id": OWNER_CHAT_ID,
            },
            config,
        )
        digest = result.get("digest", "")
        if digest:
            bot = context.bot
            for chunk in split_message(digest):
                await bot.send_message(
                    chat_id=OWNER_CHAT_ID, text=chunk, parse_mode="HTML"
                )
            log.info("Deal digest sent (%d chars)", len(digest))
        else:
            log.info("No new deals today")

    except Exception as e:
        log.error("Deal aggregation failed: %s", e, exc_info=True)
        try:
            await context.bot.send_message(
                chat_id=OWNER_CHAT_ID,
                text=f"Deal aggregation failed: {e}",
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# DB maintenance
# ---------------------------------------------------------------------------

async def db_maintenance_job(context):
    """Cron job: weekly backup, prune old data, ANALYZE."""
    conn = await get_connection()
    try:
        # 1. VACUUM INTO backup
        backup_dir = os.path.join(DATA_DIR, "backups")
        os.makedirs(backup_dir, exist_ok=True)
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        backup_path = os.path.join(backup_dir, f"shopping_{ts}.db")
        await conn.execute(f"VACUUM INTO '{backup_path}'")
        size_mb = os.path.getsize(backup_path) / (1024 * 1024)

        # 2. Prune price_history > 1 year
        result = await conn.execute(
            "DELETE FROM price_history WHERE fetched_at < datetime('now', '-365 days')"
        )
        pruned_prices = result.rowcount

        # 3. Prune deal_feed_entries > 90 days
        result = await conn.execute(
            "DELETE FROM deal_feed_entries WHERE fetched_at < datetime('now', '-90 days')"
        )
        pruned_deals = result.rowcount

        await conn.commit()

        # 4. ANALYZE for query optimizer stats
        await conn.execute("ANALYZE")

        # 5. Clean old backups (keep last 4)
        import glob
        backups = sorted(glob.glob(os.path.join(backup_dir, "shopping_*.db")))
        for old in backups[:-4]:
            os.unlink(old)

        log.info(
            "DB maintenance: backup %.1fMB, pruned %d prices + %d deals",
            size_mb, pruned_prices, pruned_deals,
        )
    except Exception as e:
        log.error("DB maintenance failed: %s", e, exc_info=True)


# ---------------------------------------------------------------------------
# Weekly savings summary
# ---------------------------------------------------------------------------

async def weekly_savings_job(context):
    """Cron job: send weekly savings summary."""
    from lib.db import get_savings_summary

    bought = await get_savings_summary(days=7)
    if not bought:
        log.info("No purchases this week, skipping savings summary")
        return

    total_spent = 0
    total_saved_vs_max = 0
    lines = ["<b>Weekly Savings Summary</b>\n"]

    for item in bought:
        final = item.get("final_price")
        max_price = item.get("max_price")
        name = item.get("name", "Unknown")

        if final:
            total_spent += final
            line = f"- {name}: {format_price(final)}"
            if max_price and max_price > final:
                saved = max_price - final
                total_saved_vs_max += saved
                line += f" (saved {format_price(saved)} vs peak)"
            lines.append(line)
        else:
            lines.append(f"- {name}: price not recorded")

    lines.append(f"\n<b>Total spent:</b> {format_price(total_spent)}")
    if total_saved_vs_max > 0:
        lines.append(f"<b>Saved vs peak prices:</b> {format_price(total_saved_vs_max)}")

    msg = "\n".join(lines)
    try:
        await context.bot.send_message(
            chat_id=OWNER_CHAT_ID, text=msg, parse_mode="HTML"
        )
        log.info("Weekly savings summary sent")
    except Exception as e:
        log.error("Failed to send savings summary: %s", e)


# ---------------------------------------------------------------------------
# Inline keyboard callback handler
# ---------------------------------------------------------------------------

async def handle_callback_query(update, context):
    """Handle inline keyboard button presses on price alerts."""
    query = update.callback_query
    await query.answer()

    if OWNER_CHAT_ID and update.effective_chat.id != OWNER_CHAT_ID:
        return

    data = query.data or ""
    if ":" not in data:
        return

    action, item_id_str = data.split(":", 1)
    if not item_id_str.isdigit():
        return
    item_id = int(item_id_str)

    if action == "bought":
        result = await execute({"command": "bought", "args": str(item_id)}, update.effective_chat.id)
        await query.edit_message_reply_markup(reply_markup=None)
        await query.message.reply_text(result, parse_mode="HTML")

    elif action == "status":
        result = await execute({"command": "status", "args": str(item_id)}, update.effective_chat.id)
        await query.message.reply_text(result, parse_mode="HTML")

    elif action == "refresh":
        # Re-scrape this item
        conn = await get_connection()
        rows = await conn.execute_fetchall(
            """SELECT ti.*, r.slug as retailer_slug, r.name as retailer_name
               FROM tracked_items ti JOIN retailers r ON ti.retailer_id = r.id
               WHERE ti.id = ?""",
            (item_id,),
        )
        if not rows:
            await query.message.reply_text(f"Item {item_id} not found.")
            return

        item = dict(rows[0])
        from scrapers.registry import get_scraper, has_scraper
        from lib.db import insert_price_history
        slug = item.get("retailer_slug", "")
        if has_scraper(slug):
            scraper = get_scraper(slug)
            result = await scraper.fetch_price_safe(item)
            if result.get("error"):
                await query.message.reply_text(f"Refresh failed: {result['error']}")
            else:
                await insert_price_history(result)
                price = format_price(result.get("price"))
                await query.message.reply_text(
                    f"Refreshed <b>{item['name']}</b>: {price}", parse_mode="HTML"
                )
        else:
            await query.message.reply_text(f"No scraper for {item.get('retailer_name', slug)}")


# ---------------------------------------------------------------------------
# /addcard ConversationHandler (multi-step, bypasses router)
# ---------------------------------------------------------------------------

CARD_NAME, CARD_BASE_RATE, CARD_CATEGORIES, CARD_CONFIRM = range(4)
_pending_card: dict = {}


async def addcard_start(update, context):
    """Entry: ask for card name."""
    if OWNER_CHAT_ID and update.effective_chat.id != OWNER_CHAT_ID:
        return ConversationHandler.END
    _pending_card.clear()
    await update.message.reply_text(
        "Let's add a credit card.\n\nWhat's the card name? (e.g. Chase Freedom Flex)"
    )
    return CARD_NAME


async def addcard_name(update, context):
    """Receive card name, ask for base earn rate."""
    _pending_card["card_name"] = update.message.text.strip()
    _pending_card["issuer"] = _pending_card["card_name"].split()[0]  # first word
    await update.message.reply_text(
        f"Card: <b>{_pending_card['card_name']}</b>\n\n"
        "What's the base earn rate? (e.g. 2 for 2% or 2x points)\n"
        "Just the number:",
        parse_mode="HTML",
    )
    return CARD_BASE_RATE


async def addcard_base_rate(update, context):
    """Receive base rate, ask for category bonuses."""
    try:
        rate = float(update.message.text.strip().rstrip("%x"))
    except ValueError:
        await update.message.reply_text("Please enter a number (e.g. 2):")
        return CARD_BASE_RATE
    _pending_card["base_earn_rate"] = rate
    _pending_card["point_value_cents"] = 1.0  # default
    await update.message.reply_text(
        "Any category bonuses? Enter as:\n"
        "<code>category=rate</code> (one per line)\n\n"
        "Example:\n"
        "<code>dining=3\nelectronics=5\ngroceries=3</code>\n\n"
        "Or send <b>none</b> if no bonuses.",
        parse_mode="HTML",
    )
    return CARD_CATEGORIES


async def addcard_categories(update, context):
    """Receive category bonuses, show confirmation."""
    text = update.message.text.strip()
    bonuses = {}
    if text.lower() != "none":
        for line in text.splitlines():
            if "=" in line:
                cat, val = line.split("=", 1)
                try:
                    bonuses[cat.strip().lower()] = float(val.strip().rstrip("%x"))
                except ValueError:
                    pass
    _pending_card["category_bonuses"] = bonuses

    lines = [
        "<b>Confirm card:</b>",
        f"Name: {_pending_card['card_name']}",
        f"Base rate: {_pending_card['base_earn_rate']}x",
    ]
    if bonuses:
        lines.append("Bonuses:")
        for cat, rate in bonuses.items():
            lines.append(f"  {cat}: {rate}x")
    lines.append("\nSave? (yes/no)")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
    return CARD_CONFIRM


async def addcard_confirm(update, context):
    """Save or cancel the card."""
    text = update.message.text.strip().lower()
    if text not in ("yes", "y"):
        await update.message.reply_text("Card not saved.")
        _pending_card.clear()
        return ConversationHandler.END

    # Save to credit_cards.json
    cards_path = os.path.join(CONFIG_DIR, "credit_cards.json")
    cards = load_json(cards_path, default=[])
    cards.append({
        "card_name": _pending_card["card_name"],
        "issuer": _pending_card["issuer"],
        "portal_name": None,
        "base_earn_rate": _pending_card["base_earn_rate"],
        "point_value_cents": _pending_card.get("point_value_cents", 1.0),
        "category_bonuses": _pending_card.get("category_bonuses", {}),
    })
    from lib.file_utils import save_json
    save_json(cards_path, cards)
    reload_cards()

    await update.message.reply_text(
        f"Saved <b>{_pending_card['card_name']}</b>. "
        f"You now have {len(cards)} card(s) configured.",
        parse_mode="HTML",
    )
    _pending_card.clear()
    return ConversationHandler.END


async def addcard_cancel(update, context):
    """Cancel /addcard conversation."""
    _pending_card.clear()
    await update.message.reply_text("Card setup cancelled.")
    return ConversationHandler.END


def build_addcard_conversation_handler() -> ConversationHandler:
    """Build PTB ConversationHandler for /addcard multi-step flow."""
    return ConversationHandler(
        entry_points=[CommandHandler("addcard", addcard_start)],
        states={
            CARD_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, addcard_name)],
            CARD_BASE_RATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, addcard_base_rate)],
            CARD_CATEGORIES: [MessageHandler(filters.TEXT & ~filters.COMMAND, addcard_categories)],
            CARD_CONFIRM: [MessageHandler(filters.TEXT & ~filters.COMMAND, addcard_confirm)],
        },
        fallbacks=[CommandHandler("cancel", addcard_cancel)],
    )


# ---------------------------------------------------------------------------
# Cashback refresh job
# ---------------------------------------------------------------------------

async def cashback_refresh_job(context):
    """Cron job: refresh cashback rates from Cashback Monitor + Rakuten."""
    from scrapers.registry import _browser_manager, _client
    from cashback.monitor_scraper import refresh_all_rates as monitor_refresh
    from cashback.rakuten import refresh_all_rates as rakuten_refresh

    retailers = context.application.bot_data.get("retailers", [])
    retailer_names = [r["name"] for r in retailers]

    total = 0
    try:
        # Rakuten (httpx, fast)
        if _client:
            total += await rakuten_refresh(retailer_names, _client)

        # Cashback Monitor (Patchright, slower)
        if _browser_manager:
            total += await monitor_refresh(retailer_names, _browser_manager)

        log.info("Cashback refresh complete: %d rates updated", total)
    except Exception as e:
        log.error("Cashback refresh failed: %s", e, exc_info=True)


async def comparison_job(context):
    """PTB job: run cross-retailer comparison in background."""
    from lib.comparison import run_comparison

    data = context.job.data
    try:
        await run_comparison(data["item_id"], context.bot, data["chat_id"])
    except Exception as e:
        log.error("Cross-retailer comparison failed: %s", e, exc_info=True)


def main():
    setup_logging()

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        log.error("TELEGRAM_BOT_TOKEN not set")
        return

    app = (
        ApplicationBuilder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    # ConversationHandler for /addcard (multi-step, bypasses router)
    app.add_handler(build_addcard_conversation_handler())

    # Inline keyboard callback handler (for price alert buttons)
    app.add_handler(CallbackQueryHandler(handle_callback_query))

    # All other messages go through the router
    app.add_handler(MessageHandler(filters.ALL, handle_message))

    log.info("Starting bot polling...")
    app.run_polling()


if __name__ == "__main__":
    main()
