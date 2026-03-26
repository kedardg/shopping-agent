"""Telegram message formatting and splitting."""

import html

MAX_MESSAGE_LENGTH = 4096


def split_message(text: str, max_length: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Split long messages at newline boundaries to stay under Telegram's limit."""
    if len(text) <= max_length:
        return [text]

    chunks = []
    current = ""
    for line in text.split("\n"):
        # +1 for the newline character
        if len(current) + len(line) + 1 > max_length:
            if current:
                chunks.append(current)
            # If a single line exceeds max_length, force-split it
            while len(line) > max_length:
                chunks.append(line[:max_length])
                line = line[max_length:]
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


def format_price(price: float | None) -> str:
    """Format a price for display."""
    if price is None:
        return "N/A"
    return f"${price:,.2f}"


def format_price_card(item: dict, price_data: dict | None = None) -> str:
    """Format a tracked item as an HTML card for Telegram."""
    name = html.escape(item.get("name", "Unknown"))
    retailer = html.escape(item.get("retailer_name", item.get("retailer_slug", "")))
    lines = [f"<b>{name}</b>"]
    if retailer:
        lines.append(f"Retailer: {retailer}")
    if price_data:
        lines.append(f"Price: {format_price(price_data.get('price'))}")
        if price_data.get("sale_price"):
            lines.append(f"Sale: {format_price(price_data['sale_price'])}")
        stock = "In Stock" if price_data.get("in_stock") else "Out of Stock"
        lines.append(stock)
    target = item.get("target_price")
    if target:
        lines.append(f"Target: {format_price(target)}")
    return "\n".join(lines)


def format_comparison_table(
    product_name: str,
    results: list[dict],
) -> str:
    """Format cross-retailer comparison as Telegram HTML.

    Each result dict has: retailer_name, price, effective_price,
    cashback_summary, in_stock.
    """
    # Sort by effective price (lowest first), OOS items last
    sorted_results = sorted(
        results,
        key=lambda r: (not r.get("in_stock", True), r.get("effective_price", float("inf"))),
    )

    count = len(sorted_results)
    lines = [f"<b>{html.escape(product_name)}</b> found at {count} retailer{'s' if count != 1 else ''}:\n"]
    lines.append("Best Price After Cashback:")

    for i, r in enumerate(sorted_results, 1):
        retailer = html.escape(r["retailer_name"])
        price = format_price(r["price"])
        effective = format_price(r["effective_price"])
        stock = " (OOS)" if not r.get("in_stock", True) else ""

        if r.get("cashback_summary"):
            lines.append(
                f"  {i}. {retailer:<12} {price} -> {effective} ({r['cashback_summary']}){stock}"
            )
        else:
            lines.append(f"  {i}. {retailer:<12} {price}{stock}")

    lines.append(f"\nNow tracking at all {count} retailers.")
    return "\n".join(lines)


def format_cashback_short(effective: dict | None) -> str:
    """Format cashback info as a short summary string."""
    if not effective or effective.get("total_return_pct", 0) == 0:
        return ""
    parts = []
    if effective.get("portal"):
        parts.append(f"{effective['portal_pct']}% {effective['portal']}")
    parts.append(effective["card"])
    return " + ".join(parts)


def format_deal_digest(deals: list[dict]) -> str:
    """Format a list of deals as an HTML digest."""
    if not deals:
        return "No new deals today."
    lines = ["<b>Today's Top Deals</b>\n"]
    for i, deal in enumerate(deals, 1):
        title = html.escape(deal.get("title", "Untitled"))
        url = html.escape(deal.get("url", ""))
        price = deal.get("price")
        source = html.escape(deal.get("source", ""))
        line = f"{i}. <a href=\"{url}\">{title}</a>"
        if price is not None:
            line += f" - {format_price(price)}"
        if source:
            line += f" [{source}]"
        lines.append(line)
    return "\n".join(lines)
