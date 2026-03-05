"""Deal URL deduplication using SQLite UNIQUE constraint.

Relies on deal_feed_entries.url being UNIQUE. INSERT OR IGNORE
silently skips duplicates. URL normalization strips tracking params
before insertion.
"""

import json
import logging
from urllib.parse import urlparse, urlunparse, parse_qs, urlencode

from lib.db import get_connection

log = logging.getLogger(__name__)

# Common tracking query params to strip for normalization
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "ref", "tag", "linkId", "ascsubtag", "u1", "aff_id", "click_id",
    "fbclid", "gclid", "mc_cid", "mc_eid",
}


def normalize_url(url: str) -> str:
    """Normalize a URL for dedup: lowercase host, strip tracking params, strip fragment."""
    if not url:
        return url
    parsed = urlparse(url)
    # Lowercase scheme and host
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    # Strip tracking params
    params = parse_qs(parsed.query, keep_blank_values=False)
    filtered = {k: v for k, v in params.items() if k.lower() not in _TRACKING_PARAMS}
    query = urlencode(filtered, doseq=True)
    # Strip fragment
    return urlunparse((scheme, netloc, parsed.path, parsed.params, query, ""))


async def filter_new(entries: list[dict]) -> list[dict]:
    """Insert entries into deal_feed_entries, return only newly inserted ones.

    Uses INSERT OR IGNORE on the UNIQUE(url) constraint.
    """
    if not entries:
        return []

    conn = await get_connection()
    new_entries = []

    for entry in entries:
        url = normalize_url(entry.get("url", ""))
        if not url or not entry.get("title"):
            continue

        try:
            cursor = await conn.execute(
                """INSERT OR IGNORE INTO deal_feed_entries
                   (source, title, url, posted_at, extra_data)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    entry.get("source", "unknown"),
                    entry["title"],
                    url,
                    entry.get("posted_at"),
                    json.dumps(entry.get("extra_data")) if entry.get("extra_data") else None,
                ),
            )
            if cursor.rowcount > 0:
                # Get the inserted row with its ID
                rows = await conn.execute_fetchall(
                    "SELECT id FROM deal_feed_entries WHERE url = ?", (url,)
                )
                entry_with_id = {**entry, "url": url, "id": rows[0][0] if rows else None}
                new_entries.append(entry_with_id)
        except Exception as e:
            log.error("Error inserting deal entry: %s", e)
            continue

    await conn.commit()
    log.info("Dedup: %d entries in, %d new", len(entries), len(new_entries))
    return new_entries
