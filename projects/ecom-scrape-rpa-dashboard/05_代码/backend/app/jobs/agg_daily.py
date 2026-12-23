# -*- coding: utf-8 -*-
"""平台日聚合（L6 / T21 / D-53~D-55、ADR-09）。

把当日 price_snapshot（价格维度）与 antibot_metrics（请求/封禁/P95）合成
`agg_daily_platform` 一行/平台，供 /api/platform-compare 与 /api/health 直接读（免实时聚合）。
附带孤儿快照检查（T21 验收：孤儿快照 0 条）。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app import db
from app.config import log_event, now_cn, today_cn

AGG_UPSERT_SQL = (
    "INSERT INTO agg_daily_platform "
    "(stat_date, platform, sku_count, avg_price, min_price, max_price, sum_sales, "
    " req_cnt, success_cnt, blocked_cnt, p95_latency_ms, computed_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
    "ON DUPLICATE KEY UPDATE sku_count=VALUES(sku_count), avg_price=VALUES(avg_price), "
    "min_price=VALUES(min_price), max_price=VALUES(max_price), sum_sales=VALUES(sum_sales), "
    "req_cnt=VALUES(req_cnt), success_cnt=VALUES(success_cnt), blocked_cnt=VALUES(blocked_cnt), "
    "p95_latency_ms=VALUES(p95_latency_ms), computed_at=VALUES(computed_at)"
)


def orphan_count() -> int:
    """孤儿快照检查：price_snapshot 无对应 product 的行数（必须 0）。"""
    return int(db.query(db.read_sql("orphan_snapshots"), None, pool="ro")[0]["orphan_cnt"])


def build_agg(stat_date: date | None = None) -> dict:
    """生成/刷新某日 agg_daily_platform（幂等 upsert）。"""
    stat_date = stat_date or today_cn()
    day_start = datetime.combine(stat_date, time.min)
    day_end = day_start + timedelta(days=1)

    price_rows = db.query(db.read_sql("agg_price_daily"), {"d": stat_date}, pool="rw")
    ab_rows = db.query(db.read_sql("agg_antibot_daily"),
                       {"day_start": day_start, "day_end": day_end}, pool="rw")
    price_by = {r["platform"]: r for r in price_rows}
    ab_by = {r["platform"]: r for r in ab_rows}
    platforms = sorted(set(price_by) | set(ab_by))

    now = now_cn()
    seq = []
    for p in platforms:
        pr = price_by.get(p, {})
        ab = ab_by.get(p, {})
        seq.append((
            stat_date, p,
            int(pr.get("sku_count") or 0),
            pr.get("avg_price"), pr.get("min_price"), pr.get("max_price"),
            int(pr.get("sum_sales") or 0),
            int(ab.get("req_cnt") or 0),
            int(ab.get("success_cnt") or 0),
            int(ab.get("blocked_cnt") or 0),
            ab.get("p95_latency_ms"),
            now,
        ))
    db.execute_many(AGG_UPSERT_SQL, seq, pool="rw")

    # D-72 / Q-008：agg_daily_platform 已提交 → 主动失效 API 当日缓存键（health/compare 立即读新值）
    try:
        from app.api.common import invalidate_after_write

        invalidate_after_write(f"agg:{stat_date}")
    except Exception as e:  # noqa: BLE001 —— 缓存失效旁路失败不影响聚合结果
        log_event("agg", level="warn", event="CACHE_INVALIDATE_FAILED",
                  date=str(stat_date), error=f"{type(e).__name__}: {e}"[:200])

    orphans = orphan_count()
    if orphans > 0:
        log_event("alerts", level="warn", event="ORPHAN_SNAPSHOTS", date=str(stat_date), cnt=orphans)

    out = {"stat_date": str(stat_date), "platforms": len(platforms), "orphan_cnt": orphans}
    log_event("agg", event="AGG_DONE", **out)
    return out