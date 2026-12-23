# -*- coding: utf-8 -*-
"""突变检测 + 同款聚合 单测（T33 / D-87；D-45/D-46）。"""
from __future__ import annotations

from app.clean.anomaly import (
    ANOMALY_THRESHOLD,
    SAME_GROUP_THRESHOLD,
    assign_same_groups,
    detect_anomaly,
)


# ---------------------------------------------------------------- 突变阈值（>30%）
def test_anomaly_first_day_never_flagged():
    assert detect_anomaly(100.0, None) == (0, None)
    assert detect_anomaly(100.0, 0) == (0, None)


def test_anomaly_up_over_threshold():
    flag, reason = detect_anomaly(131.0, 100.0)
    assert flag == 1 and reason == "price_up:31%"


def test_anomaly_down_over_threshold():
    flag, reason = detect_anomaly(69.0, 100.0)
    assert flag == 1 and reason == "price_down:31%"


def test_anomaly_exact_threshold_is_not_flagged():
    assert ANOMALY_THRESHOLD == 0.30
    assert detect_anomaly(130.0, 100.0) == (0, None)
    assert detect_anomaly(70.0, 100.0) == (0, None)


def test_anomaly_within_range_not_flagged():
    assert detect_anomaly(110.0, 100.0) == (0, None)
    assert detect_anomaly(95.0, 100.0) == (0, None)


def test_anomaly_custom_threshold():
    flag, _ = detect_anomaly(110.0, 100.0, threshold=0.05)
    assert flag == 1


# ---------------------------------------------------------------- 同款聚合（相似度 >0.8）
def test_same_group_merges_similar_titles_same_category():
    rows = [
        {"title_norm": "杜蕾斯空气感超薄避孕套 12只装", "category": "避孕套"},
        {"title_norm": "杜蕾斯空气感超薄避孕套 12只装 包邮", "category": "避孕套"},
        {"title_norm": "冈本002薄透避孕套 10只装", "category": "避孕套"},
    ]
    assign_same_groups(rows)
    assert rows[0]["same_group_id"] is not None
    assert rows[0]["same_group_id"] == rows[1]["same_group_id"]
    assert rows[0]["same_group_id"].startswith("g") and len(rows[0]["same_group_id"]) == 11
    assert rows[2]["same_group_id"] is None  # 不相似且单独成组


def test_same_group_respects_category_boundary():
    rows = [
        {"title_norm": "完全一样标题商品", "category": "避孕套"},
        {"title_norm": "完全一样标题商品", "category": "润滑液"},
    ]
    assign_same_groups(rows)
    assert rows[0]["same_group_id"] is None and rows[1]["same_group_id"] is None


def test_same_group_deterministic_across_input_order():
    a = {"title_norm": "杰士邦零感超薄 12只", "category": "避孕套"}
    b = {"title_norm": "杰士邦零感超薄 12只装", "category": "避孕套"}
    r1 = [dict(a), dict(b)]
    r2 = [dict(b), dict(a)]
    assign_same_groups(r1)
    assign_same_groups(r2)
    assert r1[0]["same_group_id"] == r2[0]["same_group_id"] == r2[1]["same_group_id"]


def test_same_group_empty_titles_skipped():
    rows = [{"title_norm": "", "category": "避孕套"}, {"title_norm": "", "category": "避孕套"}]
    assign_same_groups(rows)
    assert all(r["same_group_id"] is None for r in rows)


def test_same_group_threshold_constant():
    assert SAME_GROUP_THRESHOLD == 0.80