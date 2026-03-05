"""Product URL parsing and retailer detection."""

import re
from lib.file_utils import load_json

_retailers: list[dict] | None = None


def _load_retailers() -> list[dict]:
    global _retailers
    if _retailers is None:
        import os
        config_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config", "retailers.json")
        _retailers = load_json(config_path, default=[])
    return _retailers


def detect_retailer(text: str) -> dict | None:
    """Detect retailer from a URL string. Returns retailer dict or None."""
    text = text.strip()
    if not text.startswith(("http://", "https://")):
        return None
    for r in _load_retailers():
        for pattern in r.get("url_patterns", []):
            if pattern in text:
                return r
    return None


def extract_product_id(url: str, retailer: dict) -> str | None:
    """Extract retailer-specific product ID from URL using regex."""
    regex = retailer.get("product_id_regex")
    if not regex:
        return None
    match = re.search(regex, url)
    return match.group(1) if match else None
