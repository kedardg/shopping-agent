"""Shared TypedDict state definitions for LangGraph graphs."""

import operator
from typing import Annotated, TypedDict


class ScrapeItemState(TypedDict):
    """State schema for Send targets in price_check_graph.

    Must be a separate TypedDict because LangGraph Send targets
    can have a different schema from the main graph state.
    The 'results' key with operator.add reducer enables fan-in
    back to PriceCheckState.
    """
    item: dict
    results: Annotated[list[dict], operator.add]


class PriceCheckState(TypedDict):
    """Main state for the price check pipeline."""
    items: list[dict]                                    # tracked items from DB
    results: Annotated[list[dict], operator.add]         # scraped prices (fan-in)
    alerts: list[dict]                                   # items that triggered threshold
    cashback: list[dict]                                 # optimal card+portal per alert
    notifications: list[dict]                             # {text: str, item_id: int} for send
    chat_id: int                                         # Telegram chat ID


class DealFeedState(TypedDict):
    """Main state for the deal feed pipeline."""
    raw_entries: Annotated[list[dict], operator.add]     # from all RSS sources
    new_entries: list[dict]                               # after dedup
    classified: list[dict]                                # after Ollama
    digest: str                                           # formatted message
    chat_id: int
