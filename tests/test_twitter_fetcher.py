"""Tests for Twitter deal fetcher."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from deals.twitter_fetcher import (
    _parse_tweets_to_entries,
    DEAL_ACCOUNTS,
    DEAL_QUERIES,
    fetch_all,
)


class TestParseTweets:
    def test_extracts_price(self):
        tweets = [{
            "text": "AirPods Pro $179 at Amazon https://amzn.to/abc",
            "id_str": "123",
            "user": {"screen_name": "testuser"},
        }]
        entries = _parse_tweets_to_entries(tweets, "twitter/@testuser")
        assert len(entries) == 1
        assert entries[0]["price"] == 179.0
        assert entries[0]["source"] == "twitter/@testuser"

    def test_filters_twitter_links(self):
        tweets = [{
            "text": "Great deal https://t.co/abc https://www.amazon.com/dp/B123",
            "id_str": "456",
            "user": {"screen_name": "deals"},
        }]
        entries = _parse_tweets_to_entries(tweets, "twitter/@deals")
        assert len(entries) == 1
        # Should use amazon link, not t.co
        assert "amazon.com" in entries[0]["url"]

    def test_no_external_links_uses_tweet_url(self):
        tweets = [{
            "text": "Flash sale happening right now!",
            "id_str": "789",
            "user": {"screen_name": "deals"},
        }]
        entries = _parse_tweets_to_entries(tweets, "twitter/@deals")
        assert len(entries) == 1
        assert "x.com/deals/status/789" in entries[0]["url"]

    def test_empty_tweets(self):
        entries = _parse_tweets_to_entries([], "twitter/@test")
        assert entries == []

    def test_truncates_title(self):
        tweets = [{
            "text": "A" * 200,
            "id_str": "111",
            "user": {"screen_name": "test"},
        }]
        entries = _parse_tweets_to_entries(tweets, "test")
        assert len(entries[0]["title"]) <= 125  # 120 + "..."


class TestConfig:
    def test_deal_accounts_not_empty(self):
        assert len(DEAL_ACCOUNTS) >= 3

    def test_deal_queries_not_empty(self):
        assert len(DEAL_QUERIES) >= 2


class TestFetchAll:
    @pytest.mark.asyncio
    async def test_returns_empty_without_api_key(self):
        """Without AISA_API_KEY, fetch_all returns empty list gracefully."""
        original = os.environ.get("AISA_API_KEY", "")
        os.environ["AISA_API_KEY"] = ""
        try:
            # Reload to pick up empty key
            import deals.twitter_fetcher as tf
            old_key = tf.AISA_API_KEY
            tf.AISA_API_KEY = ""
            result = await fetch_all()
            assert result == []
            tf.AISA_API_KEY = old_key
        finally:
            if original:
                os.environ["AISA_API_KEY"] = original
