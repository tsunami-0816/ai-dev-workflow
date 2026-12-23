# -*- coding: utf-8 -*-
"""FastAPI 入口（L8 / T24 / D-66~D-72）：5 个只读接口 + 统一响应 + 错误码 + 60s 缓存 + /openapi.json。

接口（架构 §5.4）：
  1 GET /api/trend            单品价格走势
  2 GET /api/platform-compare 平台对比
  3 GET /api/top-changes      TOP 变动（days 为对比跨度，取数窗口 +1 天）
  4 GET /api/health           采集健康度（成功率 / 封禁率 / P95）
  5 GET /api/tasks            任务运行记录
统一响应：{code, message, data, trace_id, cached, env}；错误码 40001/40401/50001/50301。env=mock|real（T32/D-86）。
只读：只走 db 的 ro 账号（ecom_ro，SELECT only）。
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, time as dtime, timedelta

import pymysql
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import db
from app.api import common
from app.api.common import ApiError, ERROR_HTTP
from app.config import VALID_PLATFORMS, log_event, today_cn

app = FastAPI(
    title="ecom-scrape-rpa-dashboard API",
    version="1.0.0",
    description="电商采集 RPA 看板 · 5 个只读接口（统一响应 code/message/data/trace_id/cached）",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5187", "http://localhost:5187"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- 公共小件
def _trace(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or common.new_trace_id()


@app.middleware("http")
async def _trace_middleware(request: Request, call_next):
    request.state.trace_id = common.new_trace_id()
    t0 = time.monotonic()
    response = await call_next(request)
    response.headers["X-Trace-Id"] = request.state.trace_id
    log_event("api", trace_id=request.state.trace_id, method=request.method,
              path=str(request.url.path), query=str(request.url.query)[:300],
              status=response.status_code, elapsed_ms=int((time.monotonic() - t0) * 1000))
    return response


@app.exception_handler(ApiError)
async def _on_api_error(request: Request, exc: ApiError):
    trace_id = _trace(request)
    log_event("api", level="warn", trace_id=trace_id, path=str(request.url.path),
              code=exc.code, message=exc.message)
    return JSONResponse(status_code=ERROR_HTTP.get(exc.code, 400),
                        content=common.err_envelope(exc.code, exc.message, trace_id))


@app.exception_handler(RequestValidationError)
async def _on_validation_error(request: Request, exc: RequestValidationError):
    trace_id = _trace(request)
    log_event("api", level="warn", trace_id=trace_id, path=str(request.url.path), code=40001)
    return JSONResponse(status_code=400, content=common.err_envelope(40001, "参数非法", trace_id))


@app.exception_handler(Exception)
async def _on_unhandled(request: Request, exc: Exception):
    trace_id = _trace(request)
    log_event("api", level="error", trace_id=trace_id, path=str(request.url.path),
              code=50001, error=f"{type(exc).__name__}: {exc}"[:500])
    return JSONResponse(status_code=500, content=common.err_envelope(50001, "内部错误", trace_id))


def _q(sql_name: str, params: dict | None = None) -> list[dict]:
    """只读查询（ro 账号）；DB 不可达 → 50301。"""
    try:
        return db.query(db.read_sql(sql_name), params, pool="ro")
    except db.DbNotReady as e:
        raise ApiError(50301, f"数据服务暂不可用: {e}") from e
    except pymysql.err.OperationalError as e:  # 连接失败/超时
        raise ApiError(50301, f"数据服务暂不可用: {e}") from e


def _cached(key: str, loader):
    hit = common.cache_get(key)
    if hit is not None:
        return hit, True
    data = common.jsonable(loader())
    common.cache_set(key, data)
    return data, False


def _int_param(raw, default: int, name: str, allowed: set[int] | None = None,
               min_v: int | None = None, max_v: int | None = None) -> int:
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise ApiError(40001, f"参数 {name} 必须是整数")
    if allowed is not None and v not in allowed:
        raise ApiError(40001, f"参数 {name} 只允许 {sorted(allowed)}")
    if min_v is not None and v < min_v:
        raise ApiError(40001, f"参数 {name} 不能小于 {min_v}")
    if max_v is not None and v > max_v:
        raise ApiError(40001, f"参数 {name} 不能大于 {max_v}")
    return v


def _date_param(raw: str | None, name: str = "date") -> date:
    if not raw:
        return today_cn()
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        raise ApiError(40001, f"参数 {name} 日期格式应为 YYYY-MM-DD")


# ---------------------------------------------------------------- 1 /api/trend
@app.get("/api/trend", tags=["read"])
def api_trend(request: Request, sku_id: str | None = None, platform: str | None = None,
              days: str | None = None):
    """单品价格走势：sku_id*, platform*, days=7|30 → [{date, price, sales_num, anomaly_flag}]。"""
    trace_id = _trace(request)
    if not sku_id or not platform:
        raise ApiError(40001, "缺少必填参数 sku_id / platform")
    if platform not in VALID_PLATFORMS:
        raise ApiError(40001, f"platform 非法：{platform}")
    d = _int_param(days, 7, "days", allowed={7, 30})
    today = today_cn()
    start = today - timedelta(days=d - 1)

    def load():
        rows = _q("trend", {"platform": platform, "sku_id": sku_id, "start": start, "end": today})
        if not rows:
            raise ApiError(40401, f"暂无该商品数据：{platform}/{sku_id}")
        return [{"date": r["date"], "price": r["price"], "sales_num": r["sales_num"],
                 "anomaly_flag": int(r["anomaly_flag"])} for r in rows]

    data, cached = _cached(f"trend:{platform}:{sku_id}:{d}", load)
    return common.ok_envelope(data, trace_id, cached)


# ---------------------------------------------------------------- 2 /api/platform-compare
@app.get("/api/platform-compare", tags=["read"])
def api_platform_compare(request: Request, date: str | None = None, category: str | None = None):
    """平台对比：date=今天, category? → [{platform, sku_count, avg_price, min_price, max_price, sum_sales}]。"""
    trace_id = _trace(request)
    day = _date_param(date)
    cat = (category or "").strip() or None

    def load():
        if cat:
            return _q("platform_compare_category", {"date": day, "category": cat})
        return _q("platform_compare", {"date": day})

    data, cached = _cached(f"compare:{day}:{cat or ''}", load)
    return common.ok_envelope(data, trace_id, cached)


# ---------------------------------------------------------------- 3 /api/top-changes
@app.get("/api/top-changes", tags=["read"])
def api_top_changes(request: Request, days: str | None = None, direction: str | None = None,
                    limit: str | None = None):
    """TOP 变动：days=1（对比跨度，取数窗口 +1 天）, direction=up|down, limit=10。"""
    trace_id = _trace(request)
    d = _int_param(days, 1, "days", min_v=1, max_v=90)
    direction_ = (direction or "up").lower()
    if direction_ not in {"up", "down"}:
        raise ApiError(40001, "参数 direction 只允许 up / down")
    lim = _int_param(limit, 10, "limit", min_v=1, max_v=50)
    today = today_cn()
    start = today - timedelta(days=d - 1)
    base = start - timedelta(days=1)

    def load():
        rows = _q("top_changes", {"base": base, "start": start, "end": today,
                                  "direction": direction_, "limit": lim})
        return [{"sku_id": r["sku_id"], "title": r["title"], "platform": r["platform"],
                 "prev_price": r["prev_price"], "curr_price": r["curr_price"],
                 "change_pct": r["change_pct"]} for r in rows]

    data, cached = _cached(f"changes:{d}:{direction_}:{lim}", load)
    return common.ok_envelope(data, trace_id, cached)


# ---------------------------------------------------------------- 4 /api/health
@app.get("/api/health", tags=["read"])
def api_health(request: Request, days: str | None = None, platform: str | None = None):
    """采集健康度：days=7（1 供探活）, platform? → {success_rate, blocked_rate, p95_latency_ms, req_cnt, series}。"""
    trace_id = _trace(request)
    d = _int_param(days, 7, "days", allowed={1, 7, 30})
    plat = (platform or "").strip() or None
    if plat is not None and plat not in VALID_PLATFORMS:
        raise ApiError(40001, f"platform 非法：{platform}")
    today = today_cn()

    def load():
        rows = _q("health_daily", {
            "start_dt": datetime.combine(today - timedelta(days=d - 1), dtime.min),
            "end_dt": datetime.combine(today + timedelta(days=1), dtime.min),
            "platform": plat,
        })
        # 按日合并（platform 为空时把各平台合成一行/日）
        by_day: dict[str, dict] = {}
        for r in rows:
            day = str(r["date"])
            acc = by_day.setdefault(day, {"date": day, "req": 0, "succ": 0, "blk": 0, "p95": 0})
            acc["req"] += int(r["req_cnt"] or 0)
            acc["succ"] += int(r["success_cnt"] or 0)
            acc["blk"] += int(r["blocked_cnt"] or 0)
            if r["p95_latency_ms"] is not None:
                acc["p95"] = max(acc["p95"], int(r["p95_latency_ms"]))
        series = []
        for day in sorted(by_day):
            a = by_day[day]
            req = a["req"]
            item = {
                "date": day,
                "success_rate": round(a["succ"] / req, 4) if req else 0.0,
                "blocked_rate": round(a["blk"] / req, 4) if req else 0.0,
                "p95_latency_ms": a["p95"],
            }
            if plat is not None:
                item["platform"] = plat
            series.append(item)
        req_total = sum(a["req"] for a in by_day.values())
        succ_total = sum(a["succ"] for a in by_day.values())
        blk_total = sum(a["blk"] for a in by_day.values())
        last_p95 = series[-1]["p95_latency_ms"] if series else 0
        return {
            "success_rate": round(succ_total / req_total, 4) if req_total else 0.0,
            "blocked_rate": round(blk_total / req_total, 4) if req_total else 0.0,
            "p95_latency_ms": last_p95,
            "req_cnt": req_total,
            "series": series,
        }

    data, cached = _cached(f"health:{d}:{plat or ''}", load)
    return common.ok_envelope(data, trace_id, cached)


# ---------------------------------------------------------------- 5 /api/tasks
@app.get("/api/tasks", tags=["read"])
def api_tasks(request: Request, limit: str | None = None):
    """任务运行记录：limit=20 → [{task_id, name, platform, status, cursor, started_at, finished_at, snapshot_cnt, error, rpa}]。"""
    trace_id = _trace(request)
    lim = _int_param(limit, 20, "limit", min_v=1, max_v=50)

    def load():
        rows = _q("tasks", {"limit": lim})
        rpa_rows = _q("latest_rpa.json")
        rpa_obj = None
        if rpa_rows:
            r = rpa_rows[0]
            rpa_obj = {"flow_name": r["flow_name"], "status": r["status"],
                       "steps_ok": int(r["steps_ok"]), "steps_total": int(r["steps_total"]),
                       "screenshot_dir": r["screenshot_dir"]}
        out = []
        for r in rows:
            cur = r["cursor"]
            if isinstance(cur, str):
                try:
                    cur = json.loads(cur)
                except ValueError:
                    cur = None
            out.append({
                "task_id": int(r["task_id"]), "name": r["name"], "platform": r["platform"],
                "status": r["status"], "cursor": cur,
                "started_at": r["started_at"], "finished_at": r["finished_at"],
                "snapshot_cnt": int(r["snapshot_cnt"]), "error": r["error"], "rpa": rpa_obj,
            })
        return out

    data, cached = _cached(f"tasks:{lim}", load)
    return common.ok_envelope(data, trace_id, cached)


@app.get("/", include_in_schema=False)
def root():
    return {"service": "ecom-scrape-rpa-dashboard/api", "docs": "/docs", "openapi": "/openapi.json"}