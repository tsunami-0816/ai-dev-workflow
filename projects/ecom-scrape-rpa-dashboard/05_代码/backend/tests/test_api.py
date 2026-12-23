# -*- coding: utf-8 -*-
"""API 层单测（T33 / D-87；T24 / D-66~D-72、T32 env）：TestClient + monkeypatch db.query，不连库不出网。"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.api.common as common
import app.api.main as main


def _rows(name: str) -> list[dict]:
    if name == "trend":
        return [{"date": date(2026, 12, 23), "price": Decimal("154.68"),
                 "sales_num": 3200, "anomaly_flag": 0}]
    if name == "platform_compare":
        return [{"platform": "mock", "sku_count": 108, "avg_price": Decimal("154.68"),
                 "min_price": Decimal("20.90"), "max_price": Decimal("290.90"), "sum_sales": 120000}]
    if name == "platform_compare_category":
        return []
    if name == "top_changes":
        return [{"sku_id": "mo100000", "title": "通用样品", "platform": "mock",
                 "prev_price": Decimal("100"), "curr_price": Decimal("150"), "change_pct": Decimal("50")}]
    if name == "health_daily":
        return [{"date": date(2026, 12, 23), "platform": "mock", "req_cnt": 10,
                 "success_cnt": 9, "blocked_cnt": 1, "p95_latency_ms": 120}]
    if name == "tasks":
        return [{"task_id": 7, "name": "mock 采集", "platform": "mock", "status": "ok",
                 "cursor": '{"page": 4}', "started_at": "2026-12-23 02:00:00",
                 "finished_at": "2026-12-23 02:01:00", "snapshot_cnt": 120, "error": None}]
    if name == "latest_rpa.json":
        return []
    return []


FILTER: dict = {"empty": set()}


@pytest.fixture()
def client(monkeypatch):
    FILTER["empty"] = set()
    monkeypatch.setattr(main.db, "read_sql", lambda name: name)

    def fake_query(sql, params=None, pool=None):
        if sql in FILTER["empty"]:
            return []
        assert pool == "ro"  # 只读接口必须走只读池
        return _rows(sql)

    monkeypatch.setattr(main.db, "query", fake_query)
    monkeypatch.setattr(main, "log_event", lambda *a, **k: None)
    return TestClient(main.app)


def test_openapi_lists_five_read_endpoints(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = set(r.json()["paths"].keys())
    assert {"/api/trend", "/api/platform-compare", "/api/top-changes",
            "/api/health", "/api/tasks"} <= paths


def test_trend_missing_required_params_returns_40001(client):
    r = client.get("/api/trend")
    assert r.status_code == 400
    j = r.json()
    assert j["code"] == 40001 and j["env"] == "mock" and j["data"] is None
    assert re.fullmatch(r"[0-9a-f]{8}", j["trace_id"])
    assert r.headers.get("x-trace-id") == j["trace_id"]


def test_trend_invalid_platform_and_days(client):
    assert client.get("/api/trend?sku_id=x&platform=taobao").json()["code"] == 40001
    j = client.get("/api/trend?sku_id=x&platform=mock&days=3").json()
    assert j["code"] == 40001 and "days" in j["message"]


def test_trend_ok_and_second_call_hits_cache(client):
    r1 = client.get("/api/trend?sku_id=mo100000&platform=mock&days=7")
    j1 = r1.json()
    assert r1.status_code == 200 and j1["code"] == 0 and j1["cached"] is False
    assert j1["env"] == "mock"
    assert j1["data"][0] == {"date": "2026-12-23", "price": 154.68,
                             "sales_num": 3200, "anomaly_flag": 0}
    j2 = client.get("/api/trend?sku_id=mo100000&platform=mock&days=7").json()
    assert j2["cached"] is True and j2["data"] == j1["data"]


def test_trend_unknown_sku_returns_40401(client):
    FILTER["empty"].add("trend")
    r = client.get("/api/trend?sku_id=__nope__&platform=mock&days=7")
    assert r.status_code == 404
    j = r.json()
    assert j["code"] == 40401 and j["trace_id"]


def test_platform_compare_ok(client):
    j = client.get("/api/platform-compare?date=2026-12-23").json()
    assert j["code"] == 0 and j["data"][0]["platform"] == "mock"
    assert j["data"][0]["avg_price"] == 154.68


def test_platform_compare_bad_date_returns_40001(client):
    assert client.get("/api/platform-compare?date=2026/12/23").json()["code"] == 40001


def test_top_changes_ok_and_param_guards(client):
    j = client.get("/api/top-changes?days=7&direction=up&limit=5").json()
    assert j["code"] == 0 and j["data"][0]["change_pct"] == 50.0
    assert client.get("/api/top-changes?direction=sideways").json()["code"] == 40001
    assert client.get("/api/top-changes?limit=51").json()["code"] == 40001
    assert client.get("/api/top-changes?limit=0").json()["code"] == 40001


def test_health_aggregates_rates(client):
    j = client.get("/api/health?days=7").json()
    assert j["code"] == 0
    d = j["data"]
    assert d["req_cnt"] == 10
    assert d["success_rate"] == pytest.approx(0.9)
    assert d["blocked_rate"] == pytest.approx(0.1)
    assert d["p95_latency_ms"] == 120
    assert len(d["series"]) == 1 and d["series"][0]["date"] == "2026-12-23"


def test_health_days_allowed_and_platform_guard(client):
    assert client.get("/api/health?days=1").json()["code"] == 0
    assert client.get("/api/health?days=2").json()["code"] == 40001
    assert client.get("/api/health?platform=taobao").json()["code"] == 40001


def test_tasks_parses_cursor_json(client):
    j = client.get("/api/tasks?limit=5").json()
    assert j["code"] == 0
    t = j["data"][0]
    assert t["task_id"] == 7 and t["cursor"] == {"page": 4} and t["rpa"] is None


def test_db_not_ready_maps_to_50301(client, monkeypatch):
    def boom(sql, params=None, pool=None):
        raise main.db.DbNotReady("down")
    monkeypatch.setattr(main.db, "query", boom)
    r = client.get("/api/platform-compare?date=2026-12-23")
    assert r.status_code == 503
    j = r.json()
    assert j["code"] == 50301 and j["data"] is None


def test_env_label_switches_with_mock_mode(monkeypatch):
    import app.config as cfg
    from app.api import common as c2
    monkeypatch.setattr(cfg, "settings", lambda: SimpleNamespace(mock_mode=0))
    assert c2.env_label() == "real"
    assert c2.ok_envelope({"a": 1}, "t")["env"] == "real"
    monkeypatch.setattr(cfg, "settings", lambda: SimpleNamespace(mock_mode=1))
    assert c2.env_label() == "mock"
    assert c2.ok_envelope({"a": 1}, "t")["env"] == "mock"
    assert c2.err_envelope(40001, "x", "t")["env"] == "mock"


def test_cache_ttl_expires(monkeypatch):
    common.cache_clear()
    now = [1000.0]
    monkeypatch.setattr(common.time, "monotonic", lambda: now[0])
    common.cache_set("k", {"v": 1})
    assert common.cache_get("k") == {"v": 1}
    now[0] += common.CACHE_TTL_SECONDS + 1
    assert common.cache_get("k") is None


def test_jsonable_converts_decimal_date_datetime():
    from datetime import datetime
    out = common.jsonable({"p": Decimal("1.50"), "d": date(2026, 12, 23),
                           "t": datetime(2026, 12, 23, 8, 0, 0), "l": (Decimal("2"),)})
    assert out == {"p": 1.5, "d": "2026-12-23", "t": "2026-12-23 08:00:00", "l": [2.0]}