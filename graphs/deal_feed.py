"""LangGraph deal feed pipeline.

Graph flow:
  [parallel] fetch_reddit, fetch_slickdeals, fetch_other_feeds, fetch_twitter
    -> fan-in -> deduplicate -> classify_deals
    -> format_digest -> send_digest
"""

import logging

from langgraph.graph import StateGraph, START, END

from graphs.state import DealFeedState
from deals import rss_fetcher
from deals import twitter_fetcher
from deals import dedup
from deals import classifier
from lib.telegram_utils import format_deal_digest

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------

async def fetch_reddit(state: DealFeedState) -> dict:
    """Fetch Reddit deal subreddits."""
    entries = await rss_fetcher.fetch("reddit_combined")
    return {"raw_entries": entries}


async def fetch_slickdeals(state: DealFeedState) -> dict:
    """Fetch Slickdeals frontpage + popular."""
    entries = await rss_fetcher.fetch("slickdeals_frontpage")
    entries += await rss_fetcher.fetch("slickdeals_popular")
    return {"raw_entries": entries}


async def fetch_other_feeds(state: DealFeedState) -> dict:
    """Fetch DealNews, Ben's Bargains, TechBargains, The Verge Deals."""
    entries = []
    for feed in ["dealnews", "bens_bargains", "techbargains", "verge_deals"]:
        entries += await rss_fetcher.fetch(feed)
    return {"raw_entries": entries}


async def fetch_twitter(state: DealFeedState) -> dict:
    """Fetch deals from Twitter/X via AIsa API."""
    entries = await twitter_fetcher.fetch_all()
    return {"raw_entries": entries}


async def deduplicate(state: DealFeedState) -> dict:
    """Filter out previously seen deals using URL dedup."""
    new = await dedup.filter_new(state["raw_entries"])
    return {"new_entries": new}


async def classify_deals(state: DealFeedState) -> dict:
    """Score and classify new deals."""
    if not state.get("new_entries"):
        return {"classified": []}
    classified = await classifier.classify_batch(state["new_entries"])
    return {"classified": classified}


async def format_digest_node(state: DealFeedState) -> dict:
    """Format top deals as Telegram HTML digest."""
    classified = state.get("classified", [])
    if not classified:
        return {"digest": ""}
    top_deals = sorted(classified, key=lambda d: d.get("score", 0), reverse=True)[:10]
    digest = format_deal_digest(top_deals)
    return {"digest": digest}


async def send_digest(state: DealFeedState) -> dict:
    """Log digest ready for sending (actual send done by cron job wrapper)."""
    digest = state.get("digest", "")
    if digest:
        log.info("Deal digest ready (%d chars)", len(digest))
    else:
        log.info("No new deals to digest")
    return {}


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_deal_feed_graph() -> StateGraph:
    """Build and return the deal feed StateGraph (not yet compiled)."""
    builder = StateGraph(DealFeedState)

    builder.add_node("fetch_reddit", fetch_reddit)
    builder.add_node("fetch_slickdeals", fetch_slickdeals)
    builder.add_node("fetch_other_feeds", fetch_other_feeds)
    builder.add_node("fetch_twitter", fetch_twitter)
    builder.add_node("deduplicate", deduplicate)
    builder.add_node("classify_deals", classify_deals)
    builder.add_node("format_digest", format_digest_node)
    builder.add_node("send_digest", send_digest)

    # Fan-out: fetch all sources in parallel
    builder.add_edge(START, "fetch_reddit")
    builder.add_edge(START, "fetch_slickdeals")
    builder.add_edge(START, "fetch_other_feeds")
    builder.add_edge(START, "fetch_twitter")

    # Fan-in: all feeds merge into dedup
    builder.add_edge("fetch_reddit", "deduplicate")
    builder.add_edge("fetch_slickdeals", "deduplicate")
    builder.add_edge("fetch_other_feeds", "deduplicate")
    builder.add_edge("fetch_twitter", "deduplicate")

    builder.add_edge("deduplicate", "classify_deals")
    builder.add_edge("classify_deals", "format_digest")
    builder.add_edge("format_digest", "send_digest")
    builder.add_edge("send_digest", END)

    return builder
