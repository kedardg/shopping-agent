"""Telegram message formatting and splitting."""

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
    name = item.get("name", "Unknown")
    retailer = item.get("retailer_name", item.get("retailer_slug", ""))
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


def format_deal_digest(deals: list[dict]) -> str:
    """Format a list of deals as an HTML digest."""
    if not deals:
        return "No new deals today."
    lines = ["<b>Today's Top Deals</b>\n"]
    for i, deal in enumerate(deals, 1):
        title = deal.get("title", "Untitled")
        url = deal.get("url", "")
        price = deal.get("price")
        source = deal.get("source", "")
        line = f"{i}. <a href=\"{url}\">{title}</a>"
        if price is not None:
            line += f" - {format_price(price)}"
        if source:
            line += f" [{source}]"
        lines.append(line)
    return "\n".join(lines)
