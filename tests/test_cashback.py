"""Tests for cashback optimizer and DB helpers."""

import os
import sys
import json
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from cashback import optimizer
from lib import db


@pytest.fixture(autouse=True)
def reset_caches():
    """Reset optimizer caches between tests."""
    optimizer._cards_cache = None
    optimizer._retailers_cache = None
    yield
    optimizer._cards_cache = None
    optimizer._retailers_cache = None


class TestGetRetailerMccCategory:
    def test_known_retailer(self, tmp_path):
        retailers_file = tmp_path / "retailers.json"
        retailers_file.write_text(json.dumps([
            {"name": "Best Buy", "mcc_category": "electronics"},
            {"name": "Target", "mcc_category": "general"},
        ]))
        optimizer.CONFIG_DIR = str(tmp_path)
        assert optimizer.get_retailer_mcc_category("Best Buy") == "electronics"

    def test_unknown_retailer(self, tmp_path):
        retailers_file = tmp_path / "retailers.json"
        retailers_file.write_text(json.dumps([
            {"name": "Best Buy", "mcc_category": "electronics"},
        ]))
        optimizer.CONFIG_DIR = str(tmp_path)
        assert optimizer.get_retailer_mcc_category("Unknown Store") == "general"

    def test_case_insensitive(self, tmp_path):
        retailers_file = tmp_path / "retailers.json"
        retailers_file.write_text(json.dumps([
            {"name": "Best Buy", "mcc_category": "electronics"},
        ]))
        optimizer.CONFIG_DIR = str(tmp_path)
        assert optimizer.get_retailer_mcc_category("best buy") == "electronics"


class TestCalculateEffectivePrice:
    @pytest.fixture
    def setup_config(self, tmp_path):
        """Write test credit_cards.json and retailers.json."""
        cards_file = tmp_path / "credit_cards.json"
        cards_file.write_text(json.dumps([
            {
                "card_name": "Test Card",
                "issuer": "Test",
                "portal_name": None,
                "base_earn_rate": 2.0,
                "point_value_cents": 1.0,
                "category_bonuses": {"electronics": 5.0},
            },
            {
                "card_name": "Flat Card",
                "issuer": "Test",
                "portal_name": None,
                "base_earn_rate": 1.5,
                "point_value_cents": 1.0,
                "category_bonuses": {},
            },
        ]))
        retailers_file = tmp_path / "retailers.json"
        retailers_file.write_text(json.dumps([
            {"name": "Best Buy", "mcc_category": "electronics"},
            {"name": "Target", "mcc_category": "general"},
        ]))
        optimizer.CONFIG_DIR = str(tmp_path)
        return tmp_path

    @pytest.mark.asyncio
    async def test_picks_best_card_for_category(self, db_conn, setup_config):
        """Should pick Test Card for Best Buy (electronics 5x > Flat Card 1.5x)."""
        result = await optimizer.calculate_effective_price(100.0, "Best Buy")
        assert result is not None
        assert result["card"] == "Test Card"
        assert result["card_bonus_pct"] == 0.05  # 5.0 * 1.0 / 100

    @pytest.mark.asyncio
    async def test_no_cards_returns_none(self, db_conn, tmp_path):
        cards_file = tmp_path / "credit_cards.json"
        cards_file.write_text("[]")
        retailers_file = tmp_path / "retailers.json"
        retailers_file.write_text("[]")
        optimizer.CONFIG_DIR = str(tmp_path)
        result = await optimizer.calculate_effective_price(100.0, "Best Buy")
        assert result is None

    @pytest.mark.asyncio
    async def test_effective_price_lower_than_original(self, db_conn, setup_config):
        result = await optimizer.calculate_effective_price(100.0, "Best Buy")
        assert result is not None
        assert result["effective_price"] < 100.0

    @pytest.mark.asyncio
    async def test_with_portal_rates(self, db_conn, setup_config):
        """If portal rates exist in DB, they should be included."""
        await db.upsert_cashback_rate("Best Buy", "Rakuten", 3.0, "cashback")
        result = await optimizer.calculate_effective_price(100.0, "Best Buy")
        assert result is not None
        assert result["portal_pct"] == 3.0

    def test_reload_cards(self, setup_config):
        """reload_cards() should clear the cache."""
        optimizer._load_cards()
        assert optimizer._cards_cache is not None
        optimizer.reload_cards()
        assert optimizer._cards_cache is None


class TestUpsertCashbackRate:
    @pytest.mark.asyncio
    async def test_insert_new_rate(self, db_conn):
        await db.upsert_cashback_rate("Best Buy", "Rakuten", 5.0, "cashback")
        rates = await db.get_cashback_rates("Best Buy")
        assert len(rates) == 1
        assert rates[0]["rate_pct"] == 5.0
        assert rates[0]["source"] == "Rakuten"

    @pytest.mark.asyncio
    async def test_upsert_updates_existing(self, db_conn):
        await db.upsert_cashback_rate("Best Buy", "Rakuten", 5.0, "cashback")
        await db.upsert_cashback_rate("Best Buy", "Rakuten", 7.0, "cashback")
        rates = await db.get_cashback_rates("Best Buy")
        assert len(rates) == 1
        assert rates[0]["rate_pct"] == 7.0

    @pytest.mark.asyncio
    async def test_multiple_sources(self, db_conn):
        await db.upsert_cashback_rate("Amazon", "Rakuten", 3.0, "cashback")
        await db.upsert_cashback_rate("Amazon", "TopCashback", 4.5, "cashback")
        rates = await db.get_cashback_rates("Amazon")
        assert len(rates) == 2
