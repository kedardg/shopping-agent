"""Deal classification and scoring.

Two-tier approach:
1. Ollama LLM classification (Llama 3.1 8B) -- structured extraction
2. Regex fallback if Ollama is unavailable

Ollama HTTP API at localhost:11434 (default).
"""

import json
import logging
import os
import re

import httpx

from lib.db import get_connection

log = logging.getLogger(__name__)

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.1:8b-instruct-q4_0")
OLLAMA_TIMEOUT = float(os.environ.get("OLLAMA_TIMEOUT", "10"))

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

# Junk patterns: not real product deals, should be filtered out
_JUNK_KEYWORDS = {
    "credit card", "sign up bonus", "apply now", "get approved",
    "cash back card", "rewards card", "annual fee", "intro apr",
    "balance transfer", "credit score", "pre-approved",
    "survey", "sweepstakes", "giveaway", "enter to win",
    "subscription box", "free trial", "cancel anytime",
    "referral", "refer a friend", "invite code",
    "warranty extension", "extended warranty plan",
    "membership", "join now", "prime day prediction",
}

# Price pattern: $XX.XX or $X,XXX.XX
_PRICE_RE = re.compile(r'\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)')

# Percentage pattern: XX% off
_PCT_RE = re.compile(r'(\d{1,3})%\s*off', re.IGNORECASE)

# Direct discount: save $XX
_SAVE_RE = re.compile(r'save\s+\$(\d{1,3}(?:,\d{3})*(?:\.\d{2})?)', re.IGNORECASE)


_OLLAMA_PROMPT = """Extract structured deal information from this deal listing.
Return ONLY a JSON object with these fields:
- product_name: string (the product being sold)
- brand: string or null
- price: number or null (current/sale price in USD)
- original_price: number or null (regular/list price in USD)
- discount_pct: number or null (percentage discount)
- category: string (one of: electronics, home, clothing, beauty, grocery, toys, sports, auto, other)
- relevance_score: number 1-10 (how good is this deal? 10 = exceptional)

Deal title: {title}
{extra}

JSON:"""


async def _ollama_classify(entry: dict) -> dict | None:
    """Attempt Ollama LLM classification. Returns enriched entry or None on failure."""
    title = entry.get("title", "")
    extra = ""
    extra_data = entry.get("extra_data") or {}
    if isinstance(extra_data, dict) and extra_data.get("summary"):
        extra = f"Description: {extra_data['summary'][:200]}"

    prompt = _OLLAMA_PROMPT.format(title=title, extra=extra)

    try:
        async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT) as client:
            resp = await client.post(
                f"{OLLAMA_URL}/api/generate",
                json={
                    "model": OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.1, "num_predict": 256},
                },
            )
            resp.raise_for_status()
            result = resp.json()
            text = result.get("response", "").strip()

            # Parse JSON from response (may have extra text around it)
            json_match = re.search(r'\{[^{}]*\}', text, re.DOTALL)
            if not json_match:
                return None
            parsed = json.loads(json_match.group())

            # Convert Ollama relevance_score (1-10) to our 0-100 scale
            relevance = parsed.get("relevance_score", 5)
            ollama_score = min(relevance * 10, 100)

            # Check junk filter (reuse regex result which catches junk)
            regex_result = classify_entry_regex(entry)
            if regex_result["score"] == 0.0:
                return regex_result  # Junk detected, skip Ollama blend

            # Blend with regex score for robustness
            blended_score = round(ollama_score * 0.6 + regex_result["score"] * 0.4, 1)

            return {
                **entry,
                "price": parsed.get("price") or regex_result.get("price"),
                "original_price": parsed.get("original_price") or regex_result.get("original_price"),
                "discount_pct": parsed.get("discount_pct") or regex_result.get("discount_pct"),
                "score": blended_score,
                "category": parsed.get("category", "other"),
                "brand": parsed.get("brand"),
                "product_name": parsed.get("product_name"),
            }
    except (httpx.ConnectError, httpx.TimeoutException):
        log.debug("Ollama unavailable, falling back to regex")
        return None
    except Exception as e:
        log.debug("Ollama classification error: %s", e)
        return None


def classify_entry_regex(entry: dict) -> dict:
    """Classify a single deal entry using regex heuristics (fallback).

    Adds: price, original_price, discount_pct, score.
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

    # Junk penalty: zero out entries that aren't real product deals
    for junk in _JUNK_KEYWORDS:
        if junk in text:
            return {
                **entry,
                "price": price,
                "original_price": original_price,
                "discount_pct": discount_pct,
                "score": 0.0,
            }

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


# Keep old name as alias for backward compatibility in tests
classify_entry = classify_entry_regex


async def _is_ollama_available() -> bool:
    """Quick health check for Ollama."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{OLLAMA_URL}/api/tags")
            return resp.status_code == 200
    except Exception:
        return False


async def classify_batch(entries: list[dict]) -> list[dict]:
    """Classify a batch of deal entries.

    Uses Ollama if available, falls back to regex.
    Updates the DB with extracted price/score data.
    """
    use_ollama = await _is_ollama_available()
    if use_ollama:
        log.info("Using Ollama (%s) for deal classification", OLLAMA_MODEL)
    else:
        log.info("Ollama unavailable, using regex classifier")

    classified = []
    for entry in entries:
        result = None
        if use_ollama:
            result = await _ollama_classify(entry)
        if result is None:
            result = classify_entry_regex(entry)
        classified.append(result)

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
