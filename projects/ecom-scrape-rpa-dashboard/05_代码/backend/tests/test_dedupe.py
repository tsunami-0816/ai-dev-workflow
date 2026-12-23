# -*- coding: utf-8 -*-
"""去重单测（T33 / D-87；D-22 URL 指纹去重 / 批内唯一键）。"""
from __future__ import annotations

from datetime import date

from app.adapters.base import url_fingerprint
from app.clean.rules import apply_rules, normalize_row


# ---------------------------------------------------------------- URL 指纹去重（D-22）
def test_url_fingerprint_same_url_same_hash():
    u = "http://127.0.0.1:5190/list?platform=mock&keyword=abc&page=1"
    assert url_fingerprint(u) == url_fingerprint(u)


def test_url_fingerprint_ignores_utm_and_track():
    base = "http://127.0.0.1:5190/list?platform=mock&page=1"
    dirty = base + "&utm_source=douyin&utm_medium=cpc&track_id=9&spm=xx&scm=yy&psid=1&union_uid=2"
    assert url_fingerprint(base) == url_fingerprint(dirty)


def test_url_fingerprint_keeps_business_params():
    a = "http://127.0.0.1:5190/list?platform=mock&page=1"
    b = "http://127.0.0.1:5190/list?platform=mock&page=2"
    assert url_fingerprint(a) != url_fingerprint(b)


def test_url_fingerprint_order_independent():
    a = "http://127.0.0.1:5190/list?platform=mock&keyword=x&page=1"
    b = "http://127.0.0.1:5190/list?page=1&keyword=x&platform=mock"
    assert url_fingerprint(a) == url_fingerprint(b)


def test_url_fingerprint_host_case_and_default_port_insensitive():
    a = url_fingerprint("https://Item.JD.com/100.html?b=2&a=1")
    b = url_fingerprint("https://item.jd.com/100.html?a=1&b=2")
    assert a == b


# ---------------------------------------------------------------- 批内唯一键（清洗 duplicate 规则）
def _row(**kw):
    base = {"id": 1, "platform": "mock", "sku_id": "mo100000", "title": "通用样品",
            "raw_price_text": "¥100.00", "raw_sales_text": "3200+人付款",
            "crawled_at": "2026-12-23 02:00:00", "captured_date": date(2026, 12, 23)}
    base.update(kw)
    return normalize_row(base)


def test_duplicate_same_key_keeps_latest_and_blocks_older():
    older = _row(id=1, crawled_at="2026-12-23 02:00:00", raw_price_text="¥100.00")
    newer = _row(id=2, crawled_at="2026-12-23 03:00:00", raw_price_text="¥120.00")
    passed, blocked, issues, reasons = apply_rules([older, newer], {}, date(2026, 12, 23))
    assert len(passed) == 1 and passed[0]["price"] == 120.0
    assert len(blocked) == 1 and issues[0].rule == "duplicate"
    assert reasons["duplicate"] == 1


def test_duplicate_same_timestamp_keeps_higher_id():
    a = _row(id=1, crawled_at="2026-12-23 02:00:00", raw_price_text="¥100.00")
    b = _row(id=2, crawled_at="2026-12-23 02:00:00", raw_price_text="¥110.00")
    passed, blocked, _, _ = apply_rules([a, b], {}, date(2026, 12, 23))
    assert len(passed) == 1 and passed[0]["price"] == 110.0


def test_duplicate_key_includes_platform_and_date():
    r1 = _row(id=1, platform="mock", captured_date=date(2026, 12, 22))
    r2 = _row(id=2, platform="jd", captured_date=date(2026, 12, 23))
    r3 = _row(id=3, platform="mock", captured_date=date(2026, 12, 23), crawled_at="2026-12-23 03:00:00")
    passed, blocked, _, _ = apply_rules([r1, r2, r3], {}, date(2026, 12, 23))
    assert len(passed) == 3 and not blocked