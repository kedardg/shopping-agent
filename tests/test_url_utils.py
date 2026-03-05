"""Tests for URL detection and product ID extraction."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from lib.url_utils import detect_retailer, extract_product_id


class TestDetectRetailer:
    def test_bestbuy(self):
        r = detect_retailer("https://www.bestbuy.com/site/some-product/1234567.p")
        assert r is not None
        assert r["slug"] == "bestbuy"

    def test_amazon_dp(self):
        r = detect_retailer("https://www.amazon.com/dp/B09V3KXJPB")
        assert r is not None
        assert r["slug"] == "amazon"

    def test_amazon_gp(self):
        r = detect_retailer("https://www.amazon.com/gp/product/B09V3KXJPB")
        assert r is not None
        assert r["slug"] == "amazon"

    def test_walmart(self):
        r = detect_retailer("https://www.walmart.com/ip/Some-Product/123456789")
        assert r is not None
        assert r["slug"] == "walmart"

    def test_target(self):
        r = detect_retailer("https://www.target.com/p/some-product/-/A-12345678")
        assert r is not None
        assert r["slug"] == "target"

    def test_ulta(self):
        r = detect_retailer("https://www.ulta.com/p/some-product-pimprod2345")
        assert r is not None
        assert r["slug"] == "ulta"

    def test_newegg(self):
        r = detect_retailer("https://www.newegg.com/p/N82E16814-125")
        assert r is not None
        assert r["slug"] == "newegg"

    def test_costco(self):
        r = detect_retailer("https://www.costco.com/some-product.product.4000216081.html")
        assert r is not None
        assert r["slug"] == "costco"

    def test_samsclub(self):
        r = detect_retailer("https://www.samsclub.com/p/some-product/12345678")
        assert r is not None
        assert r["slug"] == "samsclub"

    def test_microcenter(self):
        r = detect_retailer("https://www.microcenter.com/product/690840/amd-ryzen-5")
        assert r is not None
        assert r["slug"] == "microcenter"

    def test_woot(self):
        r = detect_retailer("https://www.woot.com/offers/some-deal")
        assert r is not None
        assert r["slug"] == "woot"

    def test_unknown_url(self):
        r = detect_retailer("https://www.randomshop.com/product/123")
        assert r is None

    def test_not_url(self):
        r = detect_retailer("hello world")
        assert r is None

    def test_no_protocol(self):
        r = detect_retailer("www.amazon.com/dp/B09V3KXJPB")
        assert r is None


class TestExtractProductId:
    def test_bestbuy_sku(self):
        r = {"product_id_regex": r"(?:/|skuId=)(\d{7})"}
        assert extract_product_id("https://www.bestbuy.com/site/p/1234567.p?skuId=1234567", r) == "1234567"

    def test_amazon_asin(self):
        r = {"product_id_regex": r"/(?:dp|gp/product)/([A-Z0-9]{10})"}
        assert extract_product_id("https://www.amazon.com/dp/B09V3KXJPB", r) == "B09V3KXJPB"

    def test_walmart_ip(self):
        r = {"product_id_regex": r"/ip/(?:[^/]+/)?(\d+)"}
        assert extract_product_id("https://www.walmart.com/ip/Prod/123456789", r) == "123456789"

    def test_target_tcin(self):
        r = {"product_id_regex": r"A-(\d+)"}
        assert extract_product_id("https://www.target.com/p/x/-/A-87654321", r) == "87654321"

    def test_costco_id(self):
        r = {"product_id_regex": r"\.(\d+)\.html"}
        assert extract_product_id("https://www.costco.com/product.4000216081.html", r) == "4000216081"

    def test_samsclub_id(self):
        r = {"product_id_regex": r"/p/[^/]+/(\d+)"}
        assert extract_product_id("https://www.samsclub.com/p/product/12345678", r) == "12345678"

    def test_microcenter_id(self):
        r = {"product_id_regex": r"/product/(\d+)"}
        assert extract_product_id("https://www.microcenter.com/product/690840/amd-ryzen", r) == "690840"

    def test_no_regex(self):
        r = {}
        assert extract_product_id("https://example.com/123", r) is None

    def test_no_match(self):
        r = {"product_id_regex": r"/product/(\d+)"}
        assert extract_product_id("https://example.com/category/list", r) is None
