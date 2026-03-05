"""Tests for price history chart generation."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from lib.charts import generate_price_chart


class TestGeneratePriceChart:
    @pytest.mark.asyncio
    async def test_returns_none_with_one_point(self):
        item = {"name": "Test Product", "target_price": 50.0}
        history = [{"price": 29.99, "fetched_at": "2026-03-01T00:00:00Z"}]
        result = await generate_price_chart(item, history)
        assert result is None

    @pytest.mark.asyncio
    async def test_returns_png_with_multiple_points(self):
        item = {"name": "Test Product", "target_price": 25.0}
        history = [
            {"price": 29.99, "fetched_at": "2026-03-01T00:00:00Z"},
            {"price": 27.50, "fetched_at": "2026-03-02T00:00:00Z"},
            {"price": 24.99, "fetched_at": "2026-03-03T00:00:00Z"},
            {"price": 26.00, "fetched_at": "2026-03-04T00:00:00Z"},
        ]
        result = await generate_price_chart(item, history)
        assert result is not None
        assert isinstance(result, bytes)
        assert result[:8].startswith(b"\x89PNG")  # PNG magic bytes

    @pytest.mark.asyncio
    async def test_handles_long_name(self):
        item = {"name": "A" * 100, "target_price": None}
        history = [
            {"price": 10.0, "fetched_at": "2026-03-01T00:00:00Z"},
            {"price": 12.0, "fetched_at": "2026-03-02T00:00:00Z"},
        ]
        result = await generate_price_chart(item, history)
        assert result is not None

    @pytest.mark.asyncio
    async def test_no_target_price(self):
        item = {"name": "No Target", "target_price": None}
        history = [
            {"price": 50.0, "fetched_at": "2026-03-01T00:00:00Z"},
            {"price": 45.0, "fetched_at": "2026-03-02T00:00:00Z"},
            {"price": 48.0, "fetched_at": "2026-03-03T00:00:00Z"},
        ]
        result = await generate_price_chart(item, history)
        assert result is not None

    @pytest.mark.asyncio
    async def test_empty_history(self):
        result = await generate_price_chart({"name": "X"}, [])
        assert result is None
