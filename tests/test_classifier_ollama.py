"""Tests for Ollama-enhanced classifier with regex fallback."""

import os
import sys
from unittest.mock import patch, AsyncMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from deals.classifier import (
    classify_entry_regex,
    classify_batch,
    _is_ollama_available,
    _ollama_classify,
    _OLLAMA_PROMPT,
)


class TestClassifyEntryRegex:
    """Verify regex classifier still works after refactor."""

    def test_extracts_price(self):
        result = classify_entry_regex({"title": "Samsung TV $499.99", "source": "reddit"})
        assert result["price"] == 499.99

    def test_extracts_discount_pct(self):
        result = classify_entry_regex({"title": "50% off headphones", "source": "slickdeals"})
        assert result["discount_pct"] == 50.0

    def test_calculates_discount_from_two_prices(self):
        result = classify_entry_regex({"title": "Laptop $800 was $1,000.00", "source": "reddit"})
        assert result["price"] == 800.0
        assert result["original_price"] == 1000.0
        assert result["discount_pct"] == 20.0

    def test_high_value_keywords_boost(self):
        high = classify_entry_regex({"title": "all-time low price $50", "source": "reddit"})
        low = classify_entry_regex({"title": "item on sale $50", "source": "reddit"})
        assert high["score"] > low["score"]


class TestOllamaAvailability:
    @pytest.mark.asyncio
    async def test_unavailable_returns_false(self):
        """Ollama is not running in test -- should return False."""
        result = await _is_ollama_available()
        assert result is False


class TestOllamaClassify:
    @pytest.mark.asyncio
    async def test_returns_none_when_ollama_down(self):
        """When Ollama is down, _ollama_classify returns None (fallback)."""
        entry = {"title": "Great deal on laptop $500", "source": "reddit"}
        result = await _ollama_classify(entry)
        assert result is None


class TestClassifyBatch:
    @pytest.mark.asyncio
    async def test_batch_uses_regex_when_ollama_down(self, db_conn):
        """When Ollama is unavailable, classify_batch falls back to regex."""
        entries = [
            {"title": "50% off Samsung TV $300", "source": "slickdeals", "id": None},
            {"title": "AirPods Pro $179", "source": "reddit", "id": None},
        ]
        results = await classify_batch(entries)
        assert len(results) == 2
        assert results[0]["price"] == 300.0
        assert results[0]["discount_pct"] == 50.0
        assert results[1]["price"] == 179.0

    @pytest.mark.asyncio
    async def test_batch_scores_sorted_correctly(self, db_conn):
        """Higher discount deals should score higher."""
        entries = [
            {"title": "10% off cables", "source": "dealnews", "id": None},
            {"title": "all-time low 60% off TV $200", "source": "slickdeals", "id": None},
        ]
        results = await classify_batch(entries)
        assert results[1]["score"] > results[0]["score"]


class TestOllamaPrompt:
    def test_prompt_template_has_placeholders(self):
        assert "{title}" in _OLLAMA_PROMPT
        assert "{extra}" in _OLLAMA_PROMPT

    def test_prompt_requests_json(self):
        assert "JSON" in _OLLAMA_PROMPT
        assert "product_name" in _OLLAMA_PROMPT
        assert "relevance_score" in _OLLAMA_PROMPT
