# -*- coding: utf-8 -*-
"""T23 / D-65：报表 / MySQL / 看板 API 三方对账 + 孤儿快照检查。

三方同一天同一口径（C09）：
  - Excel：recalc_check 重算后的「透视汇总」公式值（total_rows / 平台块 / anomaly）
  - MySQL：sql/queries/report_totals.sql + report_platform_agg.sql
  - API  ：GET /api/platform-compare?date=YYYY-MM-DD（agg_daily_platform 预聚合）
另附孤儿快照检查（sql/queries/orphan_snapshots.sql，必须 0）。

退出码：0 三方差异 0 条且无缺方；1 有差异或缺方（missing 里列明）；2 报表文件/参数问题；3 重算引擎缺失。

用法：
  py -3.11 scripts/reconcile_check.py --date 2026-12-23 --api http://127.0.0.1:8094
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
for _p in (str(BACKEND), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import recalc_check as rc  # noqa: E402
from app import db  # noqa: E402
from app.config import settings, today_cn  # noqa: E402
from app.report import excel as rx  # noqa: E402

FLOAT_TOL = rc.FLOAT_TOL


def _parse_date(s: str | None):
    if not s:
        return today_cn()
    return datetime.strptime(s, "%Y-%m-%d").date()


def fetch_api_platform_compare(api_base: str, run_date) -> list[dict]:
    import httpx

    url = f"{api_base.rstrip('/')}/api/platform-compare"
    r = httpx.get(url, params={"date": str(run_date)}, timeout=10.0)
    r.raise_for_status()
    body = r.json()
    if body.get("code") != 0:
        raise RuntimeError(f"API code={body.get('code')} message={body.get('message')}")
    return body.get("data") or []


def api_values(rows: list[dict]) -> dict:
    plats = {}
    for r in rows:
        plats[str(r["platform"])] = {
            "count": int(r["sku_count"] or 0),
            "avg": round(float(r["avg_price"] or 0), 2),
        }
    return {"platforms": plats, "total_rows": sum(v["count"] for v in plats.values())}


def compare_three(xl: dict, dbb: dict, api: dict | None) -> list[dict]:
    items: list[dict] = []

    def add(name: str, x, d, a, ok: bool):
        items.append({"item": name, "excel": x, "db": d, "api": a, "ok": bool(ok)})

    # 1) 总行数
    a_total = api["total_rows"] if api else None
    ok = rc._eq_count(xl["total_rows"], dbb["total_rows"]) and (api is None or rc._eq_count(xl["total_rows"], a_total))
    add("总行数", xl["total_rows"], dbb["total_rows"], a_total, ok)

    # 2) 平台分布
    plats = set(xl["platforms"]) | set(dbb["platforms"]) | (set(api["platforms"]) if api else set())
    for p in sorted(plats):
        x = xl["platforms"].get(p, {}).get("count", 0)
        d = dbb["platforms"].get(p, {}).get("count", 0)
        a = api["platforms"].get(p, {}).get("count", 0) if api else None
        ok = rc._eq_count(x, d) and (api is None or rc._eq_count(x, a))
        add(f"平台分布:{p}", x, d, a, ok)

    # 3) 异常数（API 无此字段）
    add("异常数", xl["anomaly"], dbb["anomaly"], None, rc._eq_count(xl["anomaly"], dbb["anomaly"]))

    # 4) 均价（全平台 + 分平台；API 只给分平台均价）
    add("均价(全平台)", xl["avg_all"], dbb["avg_all"], None, rc._eq_float(xl["avg_all"], dbb["avg_all"]))
    for p in sorted(plats):
        x = xl["platforms"].get(p, {}).get("avg", 0)
        d = dbb["platforms"].get(p, {}).get("avg", 0)
        a = api["platforms"].get(p, {}).get("avg", 0) if api else None
        ok = rc._eq_float(x, d) and (api is None or rc._eq_float(x, a))
        add(f"均价:{p}", x, d, a, ok)
    return items


def main(argv: list[str] | None = None) -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    s = settings()
    ap = argparse.ArgumentParser(description="C09 三方对账：Excel / MySQL / 看板 API + 孤儿快照")
    ap.add_argument("--date", default=None, help="报表日期 YYYY-MM-DD（默认今天）")
    ap.add_argument("--api", default=f"http://{s.api_host}:{s.api_port}", help="看板 API 基址")
    ap.add_argument("--engine", default="auto", choices=["auto", "soffice", "excel"])
    ap.add_argument("--file", default=None)
    a = ap.parse_args(argv)
    run_date = _parse_date(a.date)
    xlsx = Path(a.file) if a.file else Path(rx.report_path(run_date))
    if not xlsx.exists():
        print(json.dumps({"ok": False, "error": f"报表文件不存在: {xlsx}"}, ensure_ascii=False))
        return 2

    t0 = time.monotonic()
    try:
        engine, recalc_path, tmpdir = rc.recalc_copy(xlsx, a.engine)
    except rc.EngineMissing as e:
        print(json.dumps({"ok": False, "code": "ENGINE_MISSING", "error": str(e)}, ensure_ascii=False))
        return 3
    try:
        xl = rc.read_excel_values(recalc_path)
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)
    dbb = rc.db_values(run_date)

    missing: list[str] = []
    api = None
    api_err = None
    try:
        api = api_values(fetch_api_platform_compare(a.api, run_date))
    except Exception as e:  # noqa: BLE001 —— 缺方要列明，不静默
        missing.append("api")
        api_err = f"{type(e).__name__}: {e}"[:300]

    orphan = db.query(db.read_sql("orphan_snapshots"), pool="rw")[0]["orphan_cnt"]
    items = compare_three(xl, dbb, api)
    diffs = [it for it in items if not it["ok"]]
    ok = (not diffs) and (not missing) and int(orphan) == 0
    out = {
        "ok": ok,
        "run_date": str(run_date),
        "file": str(xlsx),
        "engine": engine,
        "api": a.api,
        "api_error": api_err,
        "sources": {
            "excel": {"total_rows": xl["total_rows"], "anomaly": xl["anomaly"], "avg_all": xl["avg_all"],
                      "platforms": xl["platforms"]},
            "db": {"total_rows": dbb["total_rows"], "anomaly": dbb["anomaly"], "avg_all": dbb["avg_all"],
                   "platforms": dbb["platforms"]},
            "api": api,
        },
        "orphan_snapshots": int(orphan),
        "items": items,
        "diffs": diffs,
        "missing": missing,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())