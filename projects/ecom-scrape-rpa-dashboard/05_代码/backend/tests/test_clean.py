# -*- coding: utf-8 -*-
"""清洗规则单测（T33 / D-87）：归一化 + 必填/缺价沿用/范围/枚举/批内唯一 + 优先级。"""
from __future__ import annotations

from datetime import date

from app.clean.rules import Issue, apply_rules, normalize_row

D = date(2026, 12, 23)


def _row(**kw):
    base = {"id": 1, "platform": "mock", "sku_id": "mo100000", "title": "通用超薄样品",
            "raw_price_text": "¥100.00", "raw_sales_text": "3200+人付款",
            "crawled_at": "2026-12-23 02:00:00", "captured_date": D}
    base.update(kw)
    return normalize_row(base)


def test_normalize_row_parses_raw_texts():
    r = _row(raw_price_text="¥1,299.00", raw_sales_text="1.3万+人付款",
             title="【限时特价】通用 超薄")
    assert r["price"] == 1299.0
    assert r["sales_num"] == 13000 and r["sales_unit"] == "万"
    assert r["title_norm"] == "通用 超薄"
    assert r["imputed"] == 0


def test_required_rule_blocks_missing_title():
    r = _row(title="  ")
    passed, blocked, issues, reasons = apply_rules([r], {}, D)
    assert not passed and len(blocked) == 1
    assert issues[0].rule == "required" and issues[0].field == "title"
    assert reasons["required"] == 1


def test_required_rule_blocks_missing_sku():
    r = _row(sku_id="")
    _, blocked, issues, _ = apply_rules([r], {}, D)
    assert len(blocked) == 1 and issues[0].rule == "required" and issues[0].field == "sku_id"


def test_missing_price_with_prev_is_imputed_not_blocked():
    r = _row(raw_price_text="面议")
    assert r["price"] is None
    passed, blocked, issues, reasons = apply_rules([r], {("mock", "mo100000"): 88.5}, D)
    assert len(passed) == 1 and not blocked and not issues
    assert passed[0]["price"] == 88.5 and passed[0]["imputed"] == 1
    assert reasons["required_price"] == 0


def test_missing_price_without_prev_is_blocked_required_price():
    r = _row(raw_price_text="--")
    passed, blocked, issues, reasons = apply_rules([r], {}, D)
    assert not passed and len(blocked) == 1
    assert issues[0].rule == "required_price"
    assert reasons["required_price"] == 1


def test_range_rule_price_too_large_or_zero():
    for bad in ("999999", "0"):
        r = _row(raw_price_text=bad)
        # 0 会被 parse_price 解析成 0.0 < PRICE_MIN
        _, blocked, issues, _ = apply_rules([r], {}, D)
        assert len(blocked) == 1, bad
        assert issues[0].rule == "range" and issues[0].field == "price"


def test_range_rule_title_too_long():
    r = _row(title="测" * 256)
    _, blocked, issues, _ = apply_rules([r], {}, D)
    assert len(blocked) == 1 and issues[0].rule == "range" and issues[0].field == "title"


def test_range_rule_negative_sales():
    r = _row(raw_sales_text="1")
    r["sales_num"] = -3  # normalize 后手工造负值
    _, blocked, issues, _ = apply_rules([r], {}, D)
    assert len(blocked) == 1 and issues[0].rule == "range" and issues[0].field == "sales_num"


def test_enum_rule_invalid_platform():
    r = _row(platform="taobao")
    _, blocked, issues, reasons = apply_rules([r], {}, D)
    assert len(blocked) == 1 and issues[0].rule == "enum" and issues[0].field == "platform"
    assert reasons["enum"] == 1


def test_duplicate_rule_keeps_latest_crawled_at():
    older = _row(id=1, crawled_at="2026-12-23 02:00:00", raw_price_text="¥100.00")
    newer = _row(id=2, crawled_at="2026-12-23 03:00:00", raw_price_text="¥120.00")
    passed, blocked, issues, reasons = apply_rules([newer, older], {}, D)
    assert len(passed) == 1 and passed[0]["price"] == 120.0
    assert len(blocked) == 1 and blocked[0]["price"] == 100.0
    assert issues[0].rule == "duplicate" and reasons["duplicate"] == 1


def test_duplicate_tie_breaks_by_id_desc():
    a = _row(id=1, crawled_at="2026-12-23 02:00:00", raw_price_text="¥100.00")
    b = _row(id=2, crawled_at="2026-12-23 02:00:00", raw_price_text="¥110.00")
    passed, blocked, _, _ = apply_rules([a, b], {}, D)
    assert len(passed) == 1 and passed[0]["price"] == 110.0


def test_different_day_same_sku_is_not_duplicate():
    d1 = _row(id=1, captured_date=date(2026, 12, 22))
    d2 = _row(id=2, captured_date=date(2026, 12, 23), crawled_at="2026-12-23 02:00:00")
    passed, blocked, _, _ = apply_rules([d1, d2], {}, D)
    assert len(passed) == 2 and not blocked


def test_unexpected_exception_blocks_only_that_row():
    good = _row(id=1, sku_id="mo100001")
    bad = _row(id=2, sku_id="mo100002", platform="mock")
    bad["price"] = "not-a-number"  # float() 在 apply_rules 内抛 ValueError → unexpected
    passed, blocked, issues, reasons = apply_rules([good, bad], {}, D)
    assert len(passed) == 1 and len(blocked) == 1
    assert issues[0].rule == "unexpected" and reasons["unexpected"] == 1


def test_reasons_sum_equals_blocked_and_issue_count():
    rows = [
        _row(id=1, sku_id="a", title=""),
        _row(id=2, sku_id="b", raw_price_text="--"),
        _row(id=3, sku_id="c", platform="bad"),
        _row(id=4, sku_id="d", raw_price_text="100"),
        _row(id=5, sku_id="e", raw_price_text="100"),
        _row(id=6, sku_id="e", raw_price_text="101", crawled_at="2026-12-23 04:00:00"),
    ]
    passed, blocked, issues, reasons = apply_rules(rows, {}, D)
    assert sum(reasons.values()) == len(blocked) == len(issues)
    assert len(passed) == 2  # d + e(最新)


def test_issue_as_tuple_truncates_raw_value():
    it = Issue(run_date=D, platform="mock", sku_id="x", rule="range", field="price",
               raw_value="x" * 400, detail="d" * 400)
    t = it.as_tuple()
    assert len(t[5]) == 255 and len(t[6]) == 255