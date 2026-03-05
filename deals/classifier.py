"""Deal classification and scoring.

Phase 1: Regex-based extraction of price, discount percentage, and
relevance scoring from deal titles and metadata.

Phase 2 will add Ollama LLM classification (Llama 3.1 8B) with
fallback to this regex approach if Ollama is unavailable.
"""

import logging
import re

from lib.db import get_connection

log = logging.getLogger(__name__)

# Keywords that boost relevance score
_HIGH_VALUE_KEYWORDS = {
    "lowest price", "all-time low", "price drop", "clearance",
    "lightning deal", "flash sale", "doorbuster", "price match",
    "free shipping", "bogo", "buy one get one",
}

_MEDIUM_VALUE_KEYWORDS = {
    "sale", "deal", "discount", "save", "off", "coupon",
    "promo", "refurbished", "open box", "renewed",
}

# Price pattern: $XX.XX or $X,XXX.XX
_PRICE_RE = re.compile(r'\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)')

# Percentage pattern: XX% off
_PCT_RE = re.compile(r'(\d{1,3})%\s*off', re.IGNORECASE)

# Direct discount: save $XX
_SAVE_RE = re.compile(r'save\s+\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)', re.IGNORECASE)


def classify_entry(entry: dict) -> dict:
    """Classify a single deal entry using regex heuristics.

    Adds: price, original_price, discount_pct, score, category.
    """
    title = entry.get("title", "").lower()
    summary = (entry.get("extra_data", {}) or {}).get("summary", "") or ""
    text = f"{title} {summary}".lower()

    # Extract prices
    prices = [float(p.replace(",", "")) for p in _PRICE_RE.findall(title)]
    price = min(prices) if prices else None
    original_price = max(prices) if len(prices) > 1 else None

    # Extract discount percentage
    pct_match = _PCT_RE.search(title)
    discount_pct = float(pct_match.group(1)) if pct_match else None

    # If we have two prices, calculate discount
    if original_price and price and original_price > price and not discount_pct:
        discount_pct = round((1 - price / original_price) * 100, 1)

    # Score calculation (0-100)
    score = 0.0

    # Discount-based scoring (0-40 points)
    if discount_pct:
        score += min(discount_pct * 0.8, 40.0)  # 50% off = 40 points

    # Keyword-based scoring (0-30 points)
    for kw in _HIGH_VALUE_KEYWORDS:
        if kw in text:
            score += 10.0
            break
    for kw in _MEDIUM_VALUE_KEYWORDS:
        if kw in text:
            score += 5.0
            break

    # Source-based scoring (0-15 points)
    source = entry.get("source", "")
    if "slickdeals" in source:
        score += 15.0  # Community-curated, higher signal
    elif "reddit" in source:
        score += 10.0
    else:
        score += 5.0

    # Price attractiveness (0-15 points): lower prices are more actionable
    if price and price < 50:
        score += 15.0
    elif price and price < 100:
        score += 10.0
    elif price and price < 500:
        score += 5.0

    # Cap at 100
    score = min(score, 100.0)

    return {
        **entry,
        "price": price,
        "original_price": original_price,
        "discount_pct": discount_pct,
        "score": round(score, 1),
    }


async def classify_batch(entries: list[dict]) -> list[dict]:
    """Classify a batch of deal entries.

    Phase 1: regex-based. Phase 2: Ollama with regex fallback.
    Updates the DB with extracted price/score data.
    """
    classified = [classify_entry(e) for e in entries]

    # Update DB records with classification data
    conn = await get_connection()
    for entry in classified:
        entry_id = entry.get("id")
        if entry_id:
            await conn.execute(
                """UPDATE deal_feed_entries
                   SET price = ?, original_price = ?, discount_pct = ?, score = ?
                   WHERE id = ?""",
                (
                    entry.get("price"),
                    entry.get("original_price"),
                    entry.get("discount_pct"),
                    entry.get("score", 0),
                    entry_id,
                ),
            )
    await conn.commit()

    log.info("Classified %d deals (avg score: %.1f)",
             len(classified),
             sum(e["score"] for e in classified) / len(classified) if classified else 0)
    return classified
