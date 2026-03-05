"""Telegram bot entry point.

Single MessageHandler routes everything through router.py.
No CommandHandler per command (router-only dispatch).
ConversationHandler for /addcard is the sole exception (Phase 2).
"""

import logging
import os
from datetime import datetime, time, timezone

from telegram.ext import (
    ApplicationBuilder,
    MessageHandler,
    filters,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from graphs.price_check import build_price_check_graph
from graphs.deal_feed import build_deal_feed_graph
from deals.rss_fetcher import close_client as close_rss_client
from lib.db import get_connection, run_migrations, seed_retailers, close_connection
from lib.file_utils import load_json
from lib.log_utils import setup_logging
from lib.telegram_utils import split_message
from scrapers.registry import init_scrapers, close_scrapers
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
    checkpointer = AsyncSqliteSaver.from_conn_string(
        os.path.join(DATA_DIR, "checkpoints.db")
    )
    await checkpointer.__aenter__()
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

    log.info("Bot initialized: %d retailers loaded", len(retailers))


async def post_shutdown(application):
    """Clean up resources on shutdown."""
    checkpointer = application.bot_data.get("checkpointer")
    if checkpointer:
        await checkpointer.__aexit__(None, None, None)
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
    # Split long messages at Telegram's 4096 char limit
    for chunk in split_message(response):
        await update.message.reply_text(chunk, parse_mode="HTML")


async def price_check_job(context):
    """Cron job: run price check graph."""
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
        # Send any notifications the graph produced
        notifications = result.get("notifications", [])
        if notifications:
            bot = context.bot
            for msg in notifications:
                for chunk in split_message(msg):
                    await bot.send_message(
                        chat_id=OWNER_CHAT_ID, text=chunk, parse_mode="HTML"
                    )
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

    # All messages go through the router
    app.add_handler(MessageHandler(filters.ALL, handle_message))

    log.info("Starting bot polling...")
    app.run_polling()


if __name__ == "__main__":
    main()
