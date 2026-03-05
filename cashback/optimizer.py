"""Cashback optimizer with 3-layer stacking.

Layer 1: Shopping portal cashback (Rakuten, Chase, TopCashback, etc.)
Layer 2: Credit card category bonus (electronics 5x, dining 3x, etc.)
Layer 3: Card-linked offers (Amex Offers, Chase Offers) -- future

Calculates the optimal card + portal combination for each retailer.
"""

import logging
import os

from lib.file_utils import load_json
from lib import db

log = logging.getLogger(__name__)

CONFIG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config")

# Cache loaded cards (reloaded if file changes)
_cards_cache: list[dict] | None = None
_retailers_cache: list[dict] | None = None


def _load_cards() -> list[dict]:
    global _cards_cache
    if _cards_cache is None:
        _cards_cache = load_json(os.path.join(CONFIG_DIR, "credit_cards.json"), default=[])
    return _cards_cache


def _load_retailers() -> list[dict]:
    global _retailers_cache
    if _retailers_cache is None:
        _retailers_cache = load_json(os.path.join(CONFIG_DIR, "retailers.json"), default=[])
    return _retailers_cache


def reload_cards() -> None:
    """Force reload of credit card config (e.g. after /addcard)."""
    global _cards_cache
    _cards_cache = None


def get_retailer_mcc_category(retailer_name: str) -> str:
    """Look up retailer's MCC category from config."""
    for r in _load_retailers():
        if r["name"].lower() == retailer_name.lower():
            return r.get("mcc_category", "general")
    return "general"


def get_card_portal_rate(card: dict, retailer_name: str) -> float:
    """Get the rate for a card's own shopping portal for a retailer.

    This would come from the card issuer's portal (e.g., Chase Shopping Portal).
    For now returns 0 -- will be populated by cashback scraper.
    """
    # Future: look up in a card_portal_rates table
    return 0.0


async def calculate_effective_price(
    item_price: float, retailer_name: str
) -> dict | None:
    """Stack: portal cashback + card category bonus + card-linked offers.

    Returns optimal card + portal combo, or None if no cards configured.
    """
    cards = _load_cards()
    if not cards:
        return None

    portal_rates = await db.get_cashback_rates(retailer_name)
    retailer_category = get_retailer_mcc_category(retailer_name)

    best = None
    for card in cards:
        # Layer 1: Best portal (pick highest between third-party and card's own portal)
        card_portal_rate = get_card_portal_rate(card, retailer_name)
        third_party_best = max((r["rate_pct"] for r in portal_rates), default=0)
        portal_rate = max(card_portal_rate, third_party_best)
        portal_source = None
        if portal_rate > 0:
            if card_portal_rate > third_party_best:
                portal_source = card.get("portal_name")
            elif portal_rates:
                portal_source = portal_rates[0]["source"]

        # Layer 2: Card category bonus
        bonus = card.get("category_bonuses", {}).get(
            retailer_category, card.get("base_earn_rate", 1.0)
        )
        point_value = card.get("point_value_cents", 1.0)
        card_return_pct = bonus * point_value / 100

        # Layer 3: Card-linked offers (independent of portal)
        linked_pct = 0.0  # TODO: scrape Amex Offers, Chase Offers

        total_return = portal_rate + card_return_pct + linked_pct
        effective = item_price * (1 - total_return / 100)

        if best is None or effective < best["effective_price"]:
            best = {
                "card": card["card_name"],
                "portal": portal_source,
                "portal_pct": round(portal_rate, 2),
                "card_bonus_pct": round(card_return_pct, 2),
                "linked_offer_pct": round(linked_pct, 2),
                "total_return_pct": round(total_return, 2),
                "effective_price": round(effective, 2),
            }
    return best
