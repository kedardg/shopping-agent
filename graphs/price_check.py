"""LangGraph price check pipeline.

Graph flow:
  load_items -> fan_out_to_scrapers (Send per item)
    -> scrape_item (parallel, per-retailer)
    -> persist_prices -> check_thresholds -> lookup_cashback
    -> format_notifications -> send_notifications
"""

import logging

from langgraph.graph import StateGraph, START, END
from langgraph.types import Send, RetryPolicy

from graphs.state import PriceCheckState, ScrapeItemState
from lib import db
from lib.telegram_utils import format_price
from cashback.optimizer import calculate_effective_price
from scrapers.registry import get_scraper, has_scraper

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------

async def load_active_items(state: PriceCheckState) -> dict:
    """Load all active tracked items from SQLite."""
    items = await db.get_active_items()
    log.info("Loaded %d active items for price check", len(items))
    return {"items": items}


def fan_out_to_scrapers(state: PriceCheckState):
    """Create a Send for each item that has a registered scraper."""
    sends = []
    for item in state["items"]:
        if has_scraper(item["retailer_slug"]):
            sends.append(Send("scrape_item", ScrapeItemState(item=item, results=[])))
        else:
            log.debug("No scraper for %s, skipping item %d", item["retailer_slug"], item["id"])
    if not sends:
        log.warning("No items with registered scrapers to process")
    return sends


async def scrape_item(state: ScrapeItemState) -> dict:
    """Dispatch to the correct retailer scraper. NEVER raises -- returns error dict."""
    item = state["item"]
    scraper = get_scraper(item["retailer_slug"])
    result = await scraper.fetch_price_safe(item)  # catches all exceptions
    return {"results": [result]}


async def persist_prices(state: PriceCheckState) -> dict:
    """Write scraped prices to price_history. Skips errored items.

    Also backfills UPC on items that don't have one yet.
    Tracks error rate for >50% failure notification.
    """
    persisted = 0
    errors = []
    items_by_id = {i["id"]: i for i in state.get("items", [])}
    conn = await db.get_connection()

    for result in state["results"]:
        if result.get("error"):
            log.warning("Skipping errored result for item %s: %s",
                       result.get("item_id"), result["error"])
            errors.append(result)
            continue
        await db.insert_price_history(result)
        persisted += 1

        # Backfill UPC if scraper returned one and item doesn't have it yet
        upc = result.get("upc")
        item_id = result.get("item_id")
        if upc and item_id:
            item = items_by_id.get(item_id)
            if item and not item.get("upc"):
                await conn.execute(
                    "UPDATE tracked_items SET upc = ? WHERE id = ? AND upc IS NULL",
                    (upc, item_id),
                )
                log.info("Backfilled UPC %s for item %d", upc, item_id)

    total = len(state["results"])
    log.info("Persisted %d/%d price results", persisted, total)

    # Flag high error rate for notification in send_notifications
    error_rate = len(errors) / total if total > 0 else 0
    if error_rate > 0.5 and total > 1:
        error_summary = ", ".join(
            f"item {e.get('item_id')}: {e.get('error', '?')[:40]}"
            for e in errors[:5]
        )
        log.error("High scraper failure rate: %d/%d (%.0f%%). %s",
                  len(errors), total, error_rate * 100, error_summary)

    return {}


async def check_thresholds(state: PriceCheckState) -> dict:
    """Compare new prices against targets and historical highs."""
    alerts = []
    items_by_id = {i["id"]: i for i in state["items"]}

    for result in state["results"]:
        if result.get("error"):
            continue
        item = items_by_id.get(result["item_id"])
        if not item:
            continue
        if await _should_alert(item, result):
            alerts.append({**result, **item})

    log.info("Generated %d price alerts", len(alerts))
    return {"alerts": alerts}


async def _should_alert(item: dict, result: dict) -> bool:
    """Check if a price result should trigger an alert."""
    price = result.get("price", 0)
    if price <= 0:
        return False

    # Alert if below target price
    target = item.get("target_price")
    if target and price <= target:
        return True

    # Alert if drop exceeds threshold from historical max
    threshold_pct = item.get("threshold_pct", 10.0)
    historical_max = await db.get_price_history_max(item["id"])
    if historical_max and historical_max > 0:
        drop_pct = ((historical_max - price) / historical_max) * 100
        if drop_pct >= threshold_pct:
            return True

    return False


async def lookup_cashback(state: PriceCheckState) -> dict:
    """For each alert, calculate optimal cashback via 3-layer stacking."""
    cashback = []
    for alert in state.get("alerts", []):
        price = alert.get("price", 0)
        retailer = alert.get("retailer_name", "")
        optimized = await calculate_effective_price(price, retailer)
        if optimized:
            cashback.append({
                **alert,
                "cashback": {
                    "best_rate_pct": optimized["total_return_pct"],
                    "card": optimized["card"],
                    "portal": optimized["portal"],
                    "portal_pct": optimized["portal_pct"],
                    "card_bonus_pct": optimized["card_bonus_pct"],
                    "source": optimized["portal"] or optimized["card"],
                    "effective_price": optimized["effective_price"],
                },
            })
        else:
            # No cards configured -- fall back to portal-only lookup
            rates = await db.get_cashback_rates(retailer)
            best_rate = max((r["rate_pct"] for r in rates), default=0) if rates else 0
            cashback.append({
                **alert,
                "cashback": {
                    "best_rate_pct": best_rate,
                    "source": rates[0]["source"] if rates else None,
                    "effective_price": round(price * (1 - best_rate / 100), 2) if best_rate else price,
                },
            })
    return {"cashback": cashback}


async def check_group_shifts(state: PriceCheckState) -> dict:
    """For items with group_id, check if best effective price shifted to another retailer."""
    # Group results by group_id
    groups: dict[int, list[dict]] = {}
    items_by_id = {i["id"]: i for i in state["items"]}

    for result in state["results"]:
        if result.get("error"):
            continue
        item = items_by_id.get(result["item_id"])
        if not item or not item.get("group_id"):
            continue
        gid = item["group_id"]
        groups.setdefault(gid, []).append({**result, **item})

    new_alerts = []
    for gid, members in groups.items():
        if len(members) < 2:
            continue

        # Calculate effective price for each member
        best = None
        for m in members:
            price = m.get("price", 0)
            if price <= 0:
                continue
            retailer = m.get("retailer_name", "")
            effective = await calculate_effective_price(price, retailer)
            eff_price = effective["effective_price"] if effective else price
            if best is None or eff_price < best["effective_price"]:
                best = {
                    "item_id": m["item_id"],
                    "name": m.get("name", ""),
                    "retailer_name": retailer,
                    "price": price,
                    "effective_price": eff_price,
                    "group_id": gid,
                }

        if not best:
            continue

        # Check if this is already in alerts (already triggered by threshold)
        already_alerted = any(
            a.get("item_id") == best["item_id"] for a in state.get("alerts", [])
        )
        if already_alerted:
            continue

        # Add a group-shift alert
        new_alerts.append({
            **best,
            "cashback": {
                "best_rate_pct": 0,
                "effective_price": best["effective_price"],
            },
            "_group_shift": True,
        })

    # Merge new group alerts into cashback list
    existing_cashback = list(state.get("cashback", []))
    existing_cashback.extend(new_alerts)
    return {"cashback": existing_cashback}


async def format_notifications(state: PriceCheckState) -> dict:
    """Format price drop alerts for Telegram with item_id for inline keyboards."""
    notifications = []
    for item in state.get("cashback", []):
        msg = _format_price_alert(item)
        notifications.append({
            "text": msg,
            "item_id": item.get("id") or item.get("item_id"),
        })
    return {"notifications": notifications}


def _format_price_alert(item: dict) -> str:
    """Format a single price alert as HTML for Telegram."""
    if item.get("_group_shift"):
        return (
            f"<b>Best Deal Shift: {item.get('name', 'Unknown')}</b>\n"
            f"Best price now at {item.get('retailer_name', '')}: "
            f"{format_price(item.get('price'))} "
            f"(effective: {format_price(item.get('effective_price', item.get('price')))})\n"
            f"Use /compare {item.get('item_id', '?')} for full comparison"
        )
    lines = [
        f"<b>Price Alert: {item.get('name', 'Unknown')}</b>",
        f"Retailer: {item.get('retailer_name', '')}",
        f"Price: {format_price(item.get('price'))}",
    ]
    if item.get("sale_price"):
        lines.append(f"Sale: {format_price(item['sale_price'])}")
    target = item.get("target_price")
    if target:
        lines.append(f"Target: {format_price(target)}")
    cb = item.get("cashback", {})
    if cb.get("best_rate_pct"):
        if cb.get("card") and cb.get("portal"):
            lines.append(f"Card: {cb['card']} ({cb.get('card_bonus_pct', 0)}%)")
            lines.append(f"Portal: {cb['portal']} ({cb.get('portal_pct', 0)}%)")
            lines.append(f"Total Return: {cb['best_rate_pct']}%")
        else:
            lines.append(f"Cashback: {cb['best_rate_pct']}% via {cb.get('source', 'unknown')}")
        lines.append(f"Effective: {format_price(cb['effective_price'])}")
    if item.get("url"):
        lines.append(f"\n{item['url']}")
    return "\n".join(lines)


async def send_notifications(state: PriceCheckState) -> dict:
    """Send formatted alerts via Telegram Bot API.

    The bot instance must be injected via state or retrieved from context.
    For cron jobs, the bot is passed through the graph invocation.
    """
    # The bot is retrieved from application.bot_data in the cron job wrapper.
    # We store notifications for the caller to send, or use a callback.
    # For now, just log -- actual sending is done in the cron job.
    for msg in state.get("notifications", []):
        log.info("Notification ready: %s", msg[:80])
    return {}


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_price_check_graph() -> StateGraph:
    """Build and return the price check StateGraph (not yet compiled)."""
    builder = StateGraph(PriceCheckState)

    builder.add_node("load_items", load_active_items)
    builder.add_node(
        "scrape_item",
        scrape_item,
        retry_policy=RetryPolicy(max_attempts=3, backoff_factor=2.0),
    )
    builder.add_node("persist_prices", persist_prices)
    builder.add_node("check_thresholds", check_thresholds)
    builder.add_node("lookup_cashback", lookup_cashback)
    builder.add_node("check_group_shifts", check_group_shifts)
    builder.add_node("format_notifications", format_notifications)
    builder.add_node("send_notifications", send_notifications)

    builder.add_edge(START, "load_items")
    builder.add_conditional_edges("load_items", fan_out_to_scrapers, ["scrape_item"])
    builder.add_edge("scrape_item", "persist_prices")
    builder.add_edge("persist_prices", "check_thresholds")
    builder.add_edge("check_thresholds", "lookup_cashback")
    builder.add_edge("lookup_cashback", "check_group_shifts")
    builder.add_edge("check_group_shifts", "format_notifications")
    builder.add_edge("format_notifications", "send_notifications")
    builder.add_edge("send_notifications", END)

    return builder
