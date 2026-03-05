"""Price history chart generation using matplotlib.

Generates PNG charts for Telegram photo messages.
"""

import io
import logging
from datetime import datetime

import matplotlib
matplotlib.use("Agg")  # Non-interactive backend (no display needed)
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

log = logging.getLogger(__name__)


async def generate_price_chart(item: dict, price_history: list[dict]) -> bytes | None:
    """Generate a price history chart as PNG bytes.

    Args:
        item: tracked_items row with name, target_price, etc.
        price_history: list of {"price": float, "fetched_at": str} rows, oldest first.

    Returns:
        PNG image bytes, or None if insufficient data.
    """
    if len(price_history) < 2:
        return None

    dates = []
    prices = []
    for row in price_history:
        try:
            dt = datetime.fromisoformat(row["fetched_at"].replace("Z", "+00:00"))
            dates.append(dt)
            prices.append(row["price"])
        except (ValueError, KeyError):
            continue

    if len(dates) < 2:
        return None

    fig, ax = plt.subplots(figsize=(8, 4), dpi=100)

    # Price line
    ax.plot(dates, prices, "b-o", markersize=4, linewidth=2, label="Price")

    # Target price line if set
    target = item.get("target_price")
    if target:
        ax.axhline(y=target, color="g", linestyle="--", linewidth=1.5, label=f"Target: ${target:.2f}")

    # Min/max annotations
    min_price = min(prices)
    max_price = max(prices)
    min_idx = prices.index(min_price)
    max_idx = prices.index(max_price)

    ax.annotate(
        f"${min_price:.2f}",
        xy=(dates[min_idx], min_price),
        xytext=(0, -15), textcoords="offset points",
        ha="center", fontsize=8, color="green", fontweight="bold",
    )
    if max_idx != min_idx:
        ax.annotate(
            f"${max_price:.2f}",
            xy=(dates[max_idx], max_price),
            xytext=(0, 10), textcoords="offset points",
            ha="center", fontsize=8, color="red", fontweight="bold",
        )

    # Current price highlight
    ax.plot(dates[-1], prices[-1], "ro", markersize=8, zorder=5)
    ax.annotate(
        f"Now: ${prices[-1]:.2f}",
        xy=(dates[-1], prices[-1]),
        xytext=(10, 0), textcoords="offset points",
        ha="left", fontsize=9, fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="yellow", alpha=0.7),
    )

    # Formatting
    item_name = item.get("name", "Item")
    if len(item_name) > 50:
        item_name = item_name[:47] + "..."
    ax.set_title(item_name, fontsize=11, fontweight="bold")
    ax.set_ylabel("Price ($)")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper right", fontsize=8)

    # Date formatting
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d"))
    fig.autofmt_xdate(rotation=30)

    # Y-axis: add some padding
    price_range = max_price - min_price
    padding = max(price_range * 0.15, 1.0)
    ax.set_ylim(min_price - padding, max_price + padding)

    plt.tight_layout()

    # Render to bytes
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    return buf.read()
