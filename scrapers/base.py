"""Abstract base scraper for HTTP-only retailers.

Used by: Best Buy, Woot, Walmart, Target, Ulta.
Browser-based scrapers (Amazon, Newegg) use BrowserScraper instead.

Includes extruct-based schema.org Product fallback for unknown page layouts.
"""

import logging
import re
from abc import ABC, abstractmethod

import httpx

log = logging.getLogger(__name__)


def extract_schema_org_price(html: str, item: dict) -> dict | None:
    """Extract price from schema.org Product markup using extruct.

    Works as a universal fallback when retailer-specific selectors fail.
    Handles JSON-LD, Microdata, and RDFa formats.
    """
    try:
        import extruct
    except ImportError:
        log.debug("extruct not installed, schema.org fallback unavailable")
        return None

    try:
        data = extruct.extract(html, syntaxes=["json-ld", "microdata", "rdfa"])

        # Search JSON-LD first (most common for product pages)
        for obj in data.get("json-ld", []):
            result = _parse_schema_product(obj, item)
            if result:
                return result

        # Then microdata
        for obj in data.get("microdata", []):
            result = _parse_schema_product(obj, item)
            if result:
                return result

        # Then RDFa
        for obj in data.get("rdfa", []):
            result = _parse_schema_product(obj, item)
            if result:
                return result

    except Exception as e:
        log.debug("extruct extraction error: %s", e)

    return None


def _normalize_upc(raw: str) -> str:
    """Normalize UPC to 13-digit EAN-13 format (pad UPC-12 with leading zero)."""
    digits = re.sub(r"\D", "", str(raw))
    if len(digits) == 12:
        digits = "0" + digits  # UPC-A -> EAN-13
    return digits


def _parse_schema_product(obj: dict, item: dict) -> dict | None:
    """Parse a schema.org Product object into our price result format."""
    obj_type = obj.get("@type", "")
    if isinstance(obj_type, list):
        obj_type = obj_type[0] if obj_type else ""

    if obj_type != "Product":
        return None

    offers = obj.get("offers", {})
    if isinstance(offers, list):
        offers = offers[0] if offers else {}

    # AggregateOffer has lowPrice
    if offers.get("@type") == "AggregateOffer":
        price = offers.get("lowPrice") or offers.get("price")
    else:
        price = offers.get("price")

    if price is None:
        return None

    try:
        price = float(str(price).replace(",", "").replace("$", ""))
    except (ValueError, TypeError):
        return None

    availability = offers.get("availability", "")
    in_stock = "InStock" in str(availability)

    name = obj.get("name") or item.get("name", "")

    # Product identifiers for cross-retailer matching
    raw_upc = (
        obj.get("gtin13") or obj.get("gtin12") or obj.get("gtin")
        or obj.get("gtin8") or obj.get("gtin14")
    )
    upc = _normalize_upc(raw_upc) if raw_upc else None

    return {
        "item_id": item["id"],
        "retailer_id": item.get("retailer_id"),
        "price": price,
        "sale_price": None,
        "in_stock": in_stock,
        "name": name,
        "upc": upc,
    }


class BaseScraper(ABC):
    """HTTP-only scraper base. Receives a shared httpx.AsyncClient."""

    def __init__(self, retailer_config: dict, client: httpx.AsyncClient):
        self.config = retailer_config
        self.client = client
        self.slug = retailer_config["slug"]
        self.name = retailer_config["name"]

    @abstractmethod
    async def fetch_price(self, item: dict) -> dict:
        """Fetch current price for an item.

        Returns:
            {"item_id": int, "price": float, "in_stock": bool, "sale_price": float|None}
            or {"item_id": int, "error": str} on failure.
        """
        ...

    async def search(self, query: str, search_type: str = "name") -> list[dict]:
        """Search retailer for a product by UPC or name.

        Returns:
            [{"name": str, "url": str, "price": float|None,
              "product_id": str, "upc": str|None, "in_stock": bool}]
        """
        return []  # Default: retailer doesn't support search

    async def fetch_price_safe(self, item: dict) -> dict:
        """Wrapper that guarantees no exception escapes (superstep safety).

        LangGraph Send fan-out uses superstep semantics: if ANY branch raises,
        ALL results are lost. Scrapers MUST NOT raise exceptions.
        """
        try:
            return await self.fetch_price(item)
        except Exception as e:
            log.error("Scraper error for %s [%s]: %s", item.get("name", "?"), self.slug, e)
            return {"item_id": item["id"], "error": str(e)}

    async def fetch_price_with_fallback(self, item: dict) -> dict:
        """Fetch price with schema.org fallback. Subclasses can call this."""
        result = await self.fetch_price(item)
        if result and not result.get("error"):
            return result

        # Try schema.org extraction as last resort
        url = item.get("url", "")
        if url:
            try:
                resp = await self.client.get(url)
                resp.raise_for_status()
                schema_result = extract_schema_org_price(resp.text, item)
                if schema_result:
                    log.info("Schema.org fallback succeeded for %s", url)
                    return schema_result
            except Exception as e:
                log.debug("Schema.org fallback failed: %s", e)

        return result  # Return original error

    def extract_product_id(self, url: str) -> str | None:
        """Extract retailer-specific product ID from URL using config regex."""
        regex = self.config.get("product_id_regex")
        if not regex:
            return None
        match = re.search(regex, url)
        return match.group(1) if match else None
