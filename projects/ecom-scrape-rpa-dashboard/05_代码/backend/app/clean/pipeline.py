# -*- coding: utf-8 -*-
"""清洗主流程（L5 / T18 / D-47）—— `price_snapshot` 的唯一写入口。

纪律（ADR-10）：全项目只有本文件对 `price_snapshot` 执行 INSERT/UPDATE。
执行顺序（架构 §3 L5）：
  取批 → 归一化 → 必填 → 缺价沿用 → 范围 → 枚举 → 批内唯一
  → 突变检测 → 同款聚合 → upsert product + price_snapshot（500 行/批）
  → clean_report（1 行/日）+ clean_issue（拦截明细）→ stg.cleaned_flag=1。
失败与降级：整批不写 price_snapshot（事务回滚），clean_report.status=failed，日志留证，异常上抛。
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date

from app import db
from app.clean import anomaly, rules
from app.config import load_targets, log_event, now_cn, today_cn

BATCH_SIZE = 500


def _invalidate_api_cache(scope: str) -> None:
    """D-72 / Q-008：写后主动失效 API 当日缓存键（共享 data 卷 epoch+1）；失效信号失败只降级记日志。"""
    try:
        from app.api.common import invalidate_after_write

        invalidate_after_write(scope)
    except Exception as e:  # noqa: BLE001 —— 缓存失效是旁路，不能回滚已提交的清洗结果
        log_event("clean", level="warn", event="CACHE_INVALIDATE_FAILED", scope=scope,
                  error=f"{type(e).__name__}: {e}"[:200])

PRODUCT_UPSERT_SQL = (
    "INSERT INTO product "
    "(platform, sku_id, title, title_norm, shop, category, url, url_hash, same_group_id, "
    " first_seen_at, last_seen_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
    "ON DUPLICATE KEY UPDATE title=VALUES(title), title_norm=VALUES(title_norm), shop=VALUES(shop), "
    "category=VALUES(category), url=VALUES(url), url_hash=VALUES(url_hash), "
    "same_group_id=COALESCE(VALUES(same_group_id), same_group_id), last_seen_at=VALUES(last_seen_at)"
)

# ★ 唯一写入口（T18 验收：全库 INSERT INTO price_snapshot 仅此 1 处）
PRICE_SNAPSHOT_UPSERT_SQL = (
    "INSERT INTO price_snapshot "
    "(product_id, platform, sku_id, price, list_price, sales_tag, sales_num, imputed, "
    " anomaly_flag, anomaly_reason, run_id, captured_date, crawled_at) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
    "ON DUPLICATE KEY UPDATE product_id=VALUES(product_id), price=VALUES(price), "
    "list_price=VALUES(list_price), sales_tag=VALUES(sales_tag), sales_num=VALUES(sales_num), "
    "imputed=VALUES(imputed), anomaly_flag=VALUES(anomaly_flag), "
    "anomaly_reason=VALUES(anomaly_reason), run_id=VALUES(run_id), crawled_at=VALUES(crawled_at)"
)

CLEAN_ISSUE_INSERT_SQL = (
    "INSERT INTO clean_issue (run_date, platform, sku_id, rule, field, raw_value, detail) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s)"
)

CLEAN_REPORT_UPSERT_SQL = (
    "INSERT INTO clean_report "
    "(run_date, status, total, passed, blocked, imputed, anomaly, reasons_json, elapsed_ms) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
    "ON DUPLICATE KEY UPDATE status=VALUES(status), total=VALUES(total), passed=VALUES(passed), "
    "blocked=VALUES(blocked), imputed=VALUES(imputed), anomaly=VALUES(anomaly), "
    "reasons_json=VALUES(reasons_json), elapsed_ms=VALUES(elapsed_ms)"
)


def _product_tuple(r: dict, now) -> tuple:
    url = (r.get("url") or "")[:512]
    url_hash = (r.get("url_hash") or hashlib.sha1(url.encode("utf-8")).hexdigest())[:40]
    return (
        r["platform"],
        r["sku_id"],
        (r["title"] or "")[:255],
        (r.get("title_norm") or "")[:255] or None,
        (r.get("shop") or "")[:128] or None,
        r.get("category"),
        url,
        url_hash,
        r.get("same_group_id"),
        now,
        now,
    )


def _snapshot_tuple(r: dict, product_id: int, now) -> tuple:
    return (
        product_id,
        r["platform"],
        r["sku_id"],
        round(float(r["price"]), 2),
        None,  # list_price：stg 无划价字段，留空不编造
        (r.get("raw_sales_text") or "")[:64] or None,
        r.get("sales_num"),
        int(r.get("imputed", 0)),
        int(r.get("anomaly_flag", 0)),
        r.get("anomaly_reason"),
        r.get("run_id"),
        r.get("captured_date"),
        r.get("crawled_at") or now,
    )


def run_clean(run_date: date | None = None) -> dict:
    """清洗当日（或指定日）stg → product + price_snapshot；返回 clean_report 同结构 dict。"""
    started = time.monotonic()
    run_date = run_date or today_cn()
    log_event("clean", event="CLEAN_START", run_date=str(run_date))

    try:
        # 0 取批（stg 当日全量；批内重复交给 duplicate 规则）
        raw_rows = db.query(db.read_sql("clean_batch"), {"d": run_date}, pool="rw")
        category_of = {t.platform: t.category for t in load_targets().platforms}

        # 1 归一化
        norm_rows = []
        for r in raw_rows:
            row = rules.normalize_row(r)
            row["category"] = category_of.get(row.get("platform"))
            norm_rows.append(row)

        # 上一有效快照（缺价沿用 + 突变检测共用，一次查完）
        prev_rows = db.query(db.read_sql("clean_prev_prices"), {"d": run_date}, pool="rw")
        prev_prices = {(r["platform"], r["sku_id"]): r["price"] for r in prev_rows}

        # 2~6 四类规则 + 缺价沿用
        passed, blocked, issues, reasons = rules.apply_rules(norm_rows, prev_prices, run_date)

        # 7 突变检测（标记不拦截）—— 用上一有效快照价（进库前），与本次价格比
        anomaly_cnt = 0
        for row in passed:
            flag, reason = anomaly.detect_anomaly(
                float(row["price"]), prev_prices.get((row["platform"], row["sku_id"]))
            )
            row["anomaly_flag"], row["anomaly_reason"] = flag, reason
            anomaly_cnt += flag

        # 8 跨平台同款聚合（同 category 内标题相似度 >0.8）
        anomaly.assign_same_groups(passed)

        imputed_cnt = sum(1 for r in passed if r.get("imputed") == 1)
        now = now_cn()

        # 9 写库：单事务里完成（product → price_snapshot → clean_issue → clean_report → stg 标记）
        with db.transaction() as conn:
            with conn.cursor() as cur:
                if passed:
                    cur.executemany(PRODUCT_UPSERT_SQL, [_product_tuple(r, now) for r in passed])

                    # 回读 product_id
                    pid: dict[tuple, int] = {}
                    for p in sorted({r["platform"] for r in passed}):
                        skus = [r["sku_id"] for r in passed if r["platform"] == p]
                        ph = ",".join(["%s"] * len(skus))
                        cur.execute(
                            f"SELECT id, platform, sku_id FROM product WHERE platform=%s AND sku_id IN ({ph})",
                            [p] + skus,
                        )
                        for x in cur.fetchall():
                            pid[(x["platform"], x["sku_id"])] = int(x["id"])

                    snap_rows = [_snapshot_tuple(r, pid[(r["platform"], r["sku_id"])], now) for r in passed]
                    for i in range(0, len(snap_rows), BATCH_SIZE):
                        cur.executemany(PRICE_SNAPSHOT_UPSERT_SQL, snap_rows[i:i + BATCH_SIZE])

                # 同日重跑幂等：clean_issue 先清后写
                cur.execute("DELETE FROM clean_issue WHERE run_date=%s", (run_date,))
                if issues:
                    cur.executemany(CLEAN_ISSUE_INSERT_SQL, [it.as_tuple() for it in issues])

                elapsed_ms = int((time.monotonic() - started) * 1000)
                cur.execute(CLEAN_REPORT_UPSERT_SQL, (
                    run_date, "ok", len(norm_rows), len(passed), len(blocked),
                    imputed_cnt, anomaly_cnt, json.dumps(reasons, ensure_ascii=False), elapsed_ms,
                ))

                # 已处理标记（失败时不会走到这里 → cleaned_flag 保持 0，可重跑）
                cur.execute("UPDATE stg_price_item SET cleaned_flag=1 WHERE captured_date=%s", (run_date,))

        # D-72 / Q-008：price_snapshot 已提交 → 主动失效 API 当日缓存键（跨进程 epoch+1）
        _invalidate_api_cache(f"clean:{run_date}")

        out = {
            "run_date": str(run_date),
            "status": "ok",
            "total": len(norm_rows),
            "passed": len(passed),
            "blocked": len(blocked),
            "imputed": imputed_cnt,
            "anomaly": anomaly_cnt,
            "reasons": reasons,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        log_event("clean", event="CLEAN_DONE", **out)
        return out
    except Exception as e:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        try:
            db.execute(CLEAN_REPORT_UPSERT_SQL, (
                run_date, "failed", 0, 0, 0, 0, 0,
                json.dumps({k: 0 for k in rules.RULES}, ensure_ascii=False), elapsed_ms,
            ))
        except Exception:  # noqa: BLE001 —— 失败报告写不进去也不能盖掉根因
            pass
        log_event("clean", level="error", event="CLEAN_FAILED", run_date=str(run_date),
                  error=f"{type(e).__name__}: {e}"[:500])
        raise