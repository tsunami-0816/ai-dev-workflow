# -*- coding: utf-8 -*-
"""Excel 日报单测（T33 / D-87；T22 / D-57~D-62）：sheet 结构、公式、条件格式、图表、mock 环境页脚。

不连库：monkeypatch excel.db.read_sql/query/execute 返回固定行集，输出目录指向 tmp_path。
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest

import app.report.excel as excel

D = date(2026, 12, 23)


def _raw_rows():
    return [
        {"platform": "mock", "sku_id": "mo100000", "title": "通用样品", "shop": "mock自营",
         "url": "http://127.0.0.1:5190/detail?sku=mo100000", "raw_price_text": "¥154.68",
         "price": 154.68, "raw_sales_text": "3200+人付款", "sales_num": 3200,
         "captured_date": D, "crawled_at": "2026-12-23 02:00:00", "cleaned_flag": 1},
        {"platform": "mock", "sku_id": "mo100007", "title": "通用组合装", "shop": "mock自营",
         "url": "http://127.0.0.1:5190/detail?sku=mo100007", "raw_price_text": "面议",
         "price": None, "raw_sales_text": "--", "sales_num": None,
         "captured_date": D, "crawled_at": "2026-12-23 02:00:01", "cleaned_flag": 0},
    ]


def _clean_rows():
    return [
        {"platform": "mock", "sku_id": "mo100000", "title": "通用样品", "category": "个护健康",
         "shop": "mock自营", "url": "http://127.0.0.1:5190/detail?sku=mo100000", "list_price": 170.0,
         "price": 154.68, "sales_tag": "3200+人付款", "sales_num": 3200, "imputed": 0,
         "anomaly_flag": 0, "anomaly_reason": None, "captured_date": D,
         "crawled_at": "2026-12-23 02:00:00"},
        {"platform": "mock", "sku_id": "mo100007", "title": "通用组合装", "category": "个护健康",
         "shop": "mock自营", "url": "http://127.0.0.1:5190/detail?sku=mo100007", "list_price": 100.0,
         "price": 180.0, "sales_tag": "--", "sales_num": None, "imputed": 0,
         "anomaly_flag": 1, "anomaly_reason": "price_up:80%", "captured_date": D,
         "crawled_at": "2026-12-23 02:00:01"},
    ]


CANNED = {
    "report_raw": _raw_rows(),
    "report_clean": _clean_rows(),
    "clean_prev_prices": [{"platform": "mock", "sku_id": "mo100000", "price": 150.0}],
    "report_prev_platform_avg": [{"platform": "mock", "avg_price": Decimal("150.00")}],
    "report_anomaly": [{"platform": "mock", "sku_id": "mo100007", "title": "通用组合装",
                        "price": 180.0, "prev_price": 100.0, "change_pct": 80.0,
                        "anomaly_reason": "price_up:80%"}],
    "report_issues": [{"platform": "mock", "sku_id": "mo100099", "rule": "required_price",
                       "field": "price", "raw_value": "面议", "detail": "缺价且无历史可沿用"}],
    "report_trend": [
        {"platform": "mock", "sku_id": "mo100000", "title": "通用样品",
         "captured_date": date(2026, 12, 22), "price": 150.0, "sales_num": 3000},
        {"platform": "mock", "sku_id": "mo100000", "title": "通用样品",
         "captured_date": D, "price": 154.68, "sales_num": 3200},
        {"platform": "mock", "sku_id": "mo100007", "title": "通用组合装",
         "captured_date": D, "price": 180.0, "sales_num": 100},
    ],
    "report_platform_agg": [{"platform": "mock", "sku_count": 2, "avg_price": 167.34, "anomaly_cnt": 1}],
}


@pytest.fixture()
def patched(monkeypatch, tmp_path):
    writes: list = []
    monkeypatch.setattr(excel, "settings", lambda: SimpleNamespace(mock_mode=1, report_dir=tmp_path))
    monkeypatch.setattr(excel, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(excel.db, "read_sql", lambda name: name)
    monkeypatch.setattr(excel.db, "query", lambda sql, params=None, pool=None: CANNED.get(sql, []))
    monkeypatch.setattr(excel.db, "execute", lambda sql, params=None, pool=None: writes.append((sql, params)))
    return SimpleNamespace(tmp=tmp_path, writes=writes)


def test_sheets_order_and_constants():
    assert excel.SHEETS == ["原始明细", "清洗后明细", "透视汇总", "异常清单", "趋势"]
    assert excel.ROW_PLAT_HDR == 11 and excel.ROW_PLAT_START == 12


def test_float_helper_and_report_path(patched):
    assert excel._f(Decimal("154.68")) == 154.68
    assert excel._f(None) is None and excel._f("bad") is None
    assert excel.report_path(D).endswith("ecom_report_20261223.xlsx")


def test_generate_report_full_workbook(patched):
    out = excel.generate_report(D)
    assert out["status"] == "ok" and out["sheets"] == excel.SHEETS
    assert out["rows"]["清洗后明细"] == 2
    assert out["rows"]["异常清单"] == 2  # 1 突变 + 1 拦截
    path = patched.tmp / "ecom_report_20261223.xlsx"
    assert path.exists()

    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == excel.SHEETS

    pivot = wb["透视汇总"]
    assert pivot["D1"].value == "mock 环境"
    assert "COUNTIF" in str(pivot["B5"].value)
    assert "AVERAGEIF" in str(pivot["B7"].value)
    assert pivot["A12"].value == "mock"
    assert "VLOOKUP" in str(pivot["F12"].value)   # 上一日均价：VLOOKUP 取 J:K 小表
    assert "ROUND" in str(pivot["G12"].value)     # 涨跌%：对 F 列公式计算

    clean = wb["清洗后明细"]
    assert clean.freeze_panes == "A2"
    cf_ranges = [str(rng.sqref) for rng in clean.conditional_formatting]
    assert "Q2:Q3" in cf_ranges
    assert "ROUND" in str(clean["Q2"].value)

    trend = wb["趋势"]
    assert len(trend._charts) == 2  # LineChart + BarChart

    # report_file upsert：status=ok 且带 rows_json
    assert patched.writes, "应登记 report_file"
    params = patched.writes[0][1]
    assert params[2] == "ok"
    assert out["byte_size"] > 0


def test_report_footer_marks_mock_env_on_every_sheet(patched):
    excel.generate_report(D)
    wb = openpyxl.load_workbook(patched.tmp / "ecom_report_20261223.xlsx")
    for ws in wb.worksheets:
        text = ws.oddFooter.center.text
        assert "mock 环境" in text and "MOCK_MODE=1" in text, ws.title
        assert "统计日期 2026-12-23" in text


def test_report_footer_real_env_when_mock_mode_off(patched, monkeypatch):
    monkeypatch.setattr(excel, "settings", lambda: SimpleNamespace(mock_mode=0, report_dir=patched.tmp))
    excel.generate_report(D)
    wb = openpyxl.load_workbook(patched.tmp / "ecom_report_20261223.xlsx")
    for ws in wb.worksheets:
        text = ws.oddFooter.center.text
        assert "real 环境" in text and "mock 环境" not in text
    assert wb["透视汇总"]["D1"].value == "real"


def test_generate_report_failure_records_failed(patched, monkeypatch):
    def boom(sql, params=None, pool=None):
        raise RuntimeError("db down")
    monkeypatch.setattr(excel.db, "query", boom)
    with pytest.raises(RuntimeError):
        excel.generate_report(D)
    # 失败也要登记 report_file status=failed
    assert patched.writes and patched.writes[-1][1][2] == "failed"


def test_platform_block_rows_reads_platform_rows(patched):
    excel.generate_report(D)
    wb = openpyxl.load_workbook(patched.tmp / "ecom_report_20261223.xlsx")
    rows = excel.platform_block_rows(wb["透视汇总"])
    assert rows.get("mock") == excel.ROW_PLAT_START


def test_pick_top5_orders_by_sales_desc():
    rows = [
        {"sku_id": "a", "captured_date": str(D), "sales_num": 10},
        {"sku_id": "b", "captured_date": str(D), "sales_num": 50},
        {"sku_id": "c", "captured_date": str(D), "sales_num": 30},
        {"sku_id": "d", "captured_date": str(D), "sales_num": None},
        {"sku_id": "e", "captured_date": str(D), "sales_num": 20},
        {"sku_id": "f", "captured_date": str(D), "sales_num": 5},
        {"sku_id": "old", "captured_date": "2026-12-22", "sales_num": 9999},
    ]
    assert excel._pick_top5(rows, D) == ["b", "c", "e", "a", "f"]