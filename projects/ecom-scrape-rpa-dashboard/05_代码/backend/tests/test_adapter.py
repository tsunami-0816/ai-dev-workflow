# -*- coding: utf-8 -*-
"""适配器层单测（T33 / D-87）：归一化、内嵌 JSON 解析、CSS 选择器解析、URL 指纹、风控识别。

全部离线：只用 tests/fixtures/mock_list.html 快照与内存 HTML，不出网、不连库。
"""
from __future__ import annotations

from app.adapters.base import FetchContext, url_fingerprint
from app.adapters.mock import MockAdapter
from app.antibot.observability import detect_block
from app.clean.normalize import normalize_title, parse_price, parse_sales, sales_unit


# ---------------------------------------------------------------- 归一化
def test_parse_price_currency_comma():
    assert parse_price("¥1,299.00") == 1299.0
    assert parse_price("1299元") == 1299.0
    assert parse_price("1,299") == 1299.0


def test_parse_price_dirty_values_return_none():
    for raw in ("面议", "--", "", None, "暂无报价"):
        assert parse_price(raw) is None


def test_parse_sales_wan_and_plain():
    assert parse_sales("1.3万+人付款") == 13000
    assert parse_sales("3200+人付款") == 3200
    assert parse_sales("--") is None
    assert parse_sales(None) is None


def test_sales_unit_enum():
    assert sales_unit("1.3万+人付款") == "万"
    assert sales_unit("3200+人付款") == "件"
    assert sales_unit("--") is None


def test_normalize_title_strips_marketing_and_fullwidth():
    t = normalize_title("通用超薄样品 91号 【限时特价】全角ＴＥＳＴ")
    assert t == "通用超薄样品 91号 全角TEST"
    assert normalize_title("包邮 官方旗舰店 秒杀 正品促销 折扣 商品") == "商品"
    assert normalize_title("  ") == ""


# ---------------------------------------------------------------- URL 指纹（去重，D-22）
def test_url_fingerprint_strips_tracking_params():
    a = url_fingerprint("https://item.jd.com/1.html?sku=1&utm_source=x&spm=y&track=z")
    b = url_fingerprint("https://item.jd.com/1.html?sku=1")
    assert a == b
    assert len(a) == 40


def test_url_fingerprint_sorts_query_and_normalizes_host():
    a = url_fingerprint("https://ITEM.jd.com/1.html?b=2&a=1")
    b = url_fingerprint("https://item.jd.com/1.html?a=1&b=2")
    assert a == b


def test_url_fingerprint_changes_with_path():
    assert url_fingerprint("https://item.jd.com/1.html") != url_fingerprint("https://item.jd.com/2.html")


# ---------------------------------------------------------------- 解析（快照）
def test_mock_adapter_list_url_points_to_local_mock_site():
    ad = MockAdapter(FetchContext())
    url = ad.list_url("避孕套 超薄", 1)
    assert url.startswith("http://127.0.0.1:5190/list?platform=mock")
    assert "page=1" in url
    assert "%E9%81%BF%E5%AD%95%E5%A5%97" in url  # quote 编码


def test_parse_list_snapshot_reads_embedded_json(mock_list_html):
    ad = MockAdapter(FetchContext())
    items = ad.parse_list(mock_list_html)
    assert len(items) == 30
    first = items[0]
    assert first.platform == "mock"
    assert first.sku_id.startswith("mo")
    assert first.price is not None and first.price > 0
    assert first.url.startswith("http://127.0.0.1:5190/detail")
    assert first.url_hash and len(first.url_hash) == 40


def test_parse_list_snapshot_keeps_dirty_price_as_none(mock_list_html):
    ad = MockAdapter(FetchContext())
    items = ad.parse_list(mock_list_html)
    dirty = [it for it in items if it.raw_price_text in ("面议", "--")]
    assert dirty, "快照里应含脏价格样本（面议/--）"
    assert all(it.price is None for it in dirty)


def test_parse_list_embedded_json_takes_priority_over_css():
    html = ('<html><body><div class="item-card" data-sku="x1">css</div>'
            '<script type="application/json" id="items-data">'
            '{"items":[{"sku_id":"j1","title":"JSON 商品","price_text":"¥12.50",'
            '"sales_text":"100+人付款","shop":"s","url":"/d/1"}]}</script></body></html>')
    ad = MockAdapter(FetchContext())
    items = ad.parse_list(html)
    assert len(items) == 1
    assert items[0].sku_id == "j1"
    assert items[0].price == 12.5
    assert items[0].sales_num == 100


def test_parse_list_bad_json_falls_back_to_css_empty_without_crash():
    html = '<html><body><div class="item-card" data-sku="x1"><a class="title">x</a></div>' \
           '<script type="application/json" id="items-data">{not json</script></body></html>'
    ad = MockAdapter(FetchContext())
    assert ad.parse_list(html) == []


def test_to_item_maps_fields():
    ad = MockAdapter(FetchContext())
    it = ad.to_item({"sku_id": "m1", "title": "标题", "price_text": "¥9.90",
                     "sales_text": "2万+人付款", "shop": "店", "url": "/detail?sku=m1"})
    assert (it.sku_id, it.price, it.sales_num, it.raw_sales_text) == ("m1", 9.9, 20000, "2万+人付款")
    assert it.url == "http://127.0.0.1:5190/detail?sku=m1"


# ---------------------------------------------------------------- 风控识别（假 200）
def test_detect_block_200_with_captcha_is_blocked():
    blocked, reason = detect_block(200, {}, "<html>亲，请完成下方验证码后继续访问</html>")
    assert blocked is True and reason == "captcha"


def test_detect_block_429_and_login_redirect():
    assert detect_block(429, {}, "") == (True, "rate_limit")
    assert detect_block(302, {"location": "https://passport.jd.com/login"}, "") == (True, "login_redirect")


def test_detect_block_normal_page_not_blocked():
    assert detect_block(200, {}, "<html><body>正常商品列表</body></html>") == (False, None)