"""Tests for schema.org extruct fallback in base scraper."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from scrapers.base import extract_schema_org_price, _parse_schema_product, _normalize_upc


class TestParseSchemaProduct:
    def test_basic_product(self):
        obj = {
            "@type": "Product",
            "name": "Test Widget",
            "offers": {
                "@type": "Offer",
                "price": "29.99",
                "availability": "https://schema.org/InStock",
            },
        }
        result = _parse_schema_product(obj, {"id": 1})
        assert result is not None
        assert result["price"] == 29.99
        assert result["in_stock"] is True
        assert result["name"] == "Test Widget"

    def test_aggregate_offer(self):
        obj = {
            "@type": "Product",
            "name": "Multi-variant",
            "offers": {
                "@type": "AggregateOffer",
                "lowPrice": "19.99",
                "highPrice": "39.99",
                "availability": "InStock",
            },
        }
        result = _parse_schema_product(obj, {"id": 2})
        assert result is not None
        assert result["price"] == 19.99

    def test_offers_as_list(self):
        obj = {
            "@type": "Product",
            "offers": [
                {"@type": "Offer", "price": "15.00", "availability": "InStock"},
            ],
        }
        result = _parse_schema_product(obj, {"id": 3})
        assert result is not None
        assert result["price"] == 15.0

    def test_not_product(self):
        obj = {"@type": "Organization", "name": "Acme"}
        result = _parse_schema_product(obj, {"id": 4})
        assert result is None

    def test_no_price(self):
        obj = {"@type": "Product", "offers": {}}
        result = _parse_schema_product(obj, {"id": 5})
        assert result is None

    def test_price_with_dollar_sign(self):
        obj = {
            "@type": "Product",
            "offers": {"price": "$49.99", "availability": "OutOfStock"},
        }
        result = _parse_schema_product(obj, {"id": 6})
        assert result is not None
        assert result["price"] == 49.99
        assert result["in_stock"] is False


class TestExtractSchemaOrgPrice:
    def test_full_html_jsonld(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "Widget",
         "offers": {"price": "9.99", "availability": "InStock"}}
        </script></head><body></body></html>'''
        result = extract_schema_org_price(html, {"id": 10})
        assert result is not None
        assert result["price"] == 9.99

    def test_no_product_schema(self):
        html = "<html><body><p>No schema here</p></body></html>"
        result = extract_schema_org_price(html, {"id": 11})
        assert result is None


class TestNormalizeUpc:
    def test_12_digit_padded_to_13(self):
        assert _normalize_upc("195296426481") == "0195296426481"

    def test_13_digit_unchanged(self):
        assert _normalize_upc("0195296426481") == "0195296426481"

    def test_strips_non_digits(self):
        assert _normalize_upc("0-195296-426481") == "0195296426481"

    def test_8_digit_gtin(self):
        assert _normalize_upc("12345678") == "12345678"


class TestParseSchemaProductUpc:
    def test_gtin13_extracted(self):
        obj = {
            "@type": "Product",
            "name": "Headphones",
            "gtin13": "0195296426481",
            "offers": {"price": "278.00", "availability": "InStock"},
        }
        result = _parse_schema_product(obj, {"id": 20})
        assert result["upc"] == "0195296426481"

    def test_gtin12_padded(self):
        obj = {
            "@type": "Product",
            "name": "Headphones",
            "gtin12": "195296426481",
            "offers": {"price": "278.00", "availability": "InStock"},
        }
        result = _parse_schema_product(obj, {"id": 21})
        assert result["upc"] == "0195296426481"

    def test_gtin_field_fallback(self):
        obj = {
            "@type": "Product",
            "name": "Widget",
            "gtin": "0195296426481",
            "offers": {"price": "10.00", "availability": "InStock"},
        }
        result = _parse_schema_product(obj, {"id": 22})
        assert result["upc"] == "0195296426481"

    def test_no_gtin_returns_none(self):
        obj = {
            "@type": "Product",
            "name": "No UPC",
            "offers": {"price": "5.00", "availability": "InStock"},
        }
        result = _parse_schema_product(obj, {"id": 23})
        assert result["upc"] is None

    def test_upc_in_full_html_extraction(self):
        html = '''<html><head>
        <script type="application/ld+json">
        {"@type": "Product", "name": "Test",
         "gtin13": "0195296426481",
         "offers": {"price": "99.99", "availability": "InStock"}}
        </script></head><body></body></html>'''
        result = extract_schema_org_price(html, {"id": 30})
        assert result is not None
        assert result["upc"] == "0195296426481"
