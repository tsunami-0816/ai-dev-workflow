# -*- coding: utf-8 -*-
"""突变样本生成器（T34 / D-91 / C07）。

用途：写「前一日基准价」→ 写「当日 10 条突变」→ 走真实清洗 run_clean() → 断言
anomaly_flag=1 计数 ≥ 10 且 10 个 SKU 全命中（10/10）。

实现（不绕唯一写入口）：两天的数据都以 stg 行 + run_clean() 落入 price_snapshot：
  - 基准日 D-1：10 个 SKU（platform=mock，sku=anom_seed_00..09），基准价 100+i*5；
  - 目标日 D  ：同 10 个 SKU，价格 = 基准价 × 1.45（+45%，超过 30% 阈值 → 必标异常）；
  - 若 D 或 D-1 已有其它来源数据：先对已有数据跑一遍 run_clean（先清理再种），
    本脚本 10 个 SKU 的 (platform, sku_id, captured_date) 唯一键与其它数据互不重叠 → 不重复计数；
  - 固定 run_id（900101 基准 / 900102 目标）→ stg 唯一键 upsert 幂等，重跑不新增、不删数据。

用法（cwd = 05_代码/backend，DB 需在跑）：
  py -3.11 scripts/seed_anomaly.py
  py -3.11 scripts/seed_anomaly.py --date 2026-12-18 --json-out data/reports/seed_anomaly.json
退出码：0 达标（10/10 全命中且 anomaly_flag=1 计数 ≥10）；1 未达标；2 参数/环境不满足。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

RUN_BASE_DAY = 900101   # 前一日基准价批次
RUN_TARGET_DAY = 900102  # 当日突变批次
PLATFORM = "mock"
N_SKUS = 10
DEFAULT_DATE = "2026-12-18"
JUMP = 1.45  # +45% > 30% 阈值

UPSERT_SQL = (
    "INSERT INTO stg_price_item "
    "(run_id, platform, sku_id, title, shop, url, url_hash, raw_price_text, price, "
    " raw_sales_text, sales_num, captured_date, crawled_at, cleaned_flag) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0) "
    "ON DUPLICATE KEY UPDATE title=VALUES(title), price=VALUES(price), "
    " raw_price_text=VALUES(raw_price_text), captured_date=VALUES(captured_date), "
    " crawled_at=VALUES(crawled_at), cleaned_flag=0"
)


def build_rows(day: date, run_id: int, prices: dict[str, float], hour: int) -> list[dict]:
    rows = []
    ts = datetime(day.year, day.month, day.day, hour, 0, 0)
    for i, sku in enumerate(sorted(prices)):
        p = round(float(prices[sku]), 2)
        rows.append((
            run_id, PLATFORM, sku, f"突变样本 {i:02d} 商品", "anom_shop",
            f"/detail?platform={PLATFORM}&sku={sku}", f"anom{run_id}{i:04d}".ljust(40, "0")[:40],
            f"¥{p}", p, "88人付款", None, day, ts + timedelta(seconds=i),
        ))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="10 条突变样本：基准价 → 当日 +45% → 真实清洗标记（D-91）")
    ap.add_argument("--date", default=DEFAULT_DATE, help=f"突变发生日（默认 {DEFAULT_DATE}）")
    ap.add_argument("--json-out", default="", help="结果 JSON 输出路径（可选）")
    args = ap.parse_args(argv)

    try:
        target = datetime.strptime(args.date, "%Y-%m-%d").date()
    except ValueError:
        print(f"[seed_anomaly] 日期非法：{args.date}", file=sys.stderr)
        return 2
    base_day = target - timedelta(days=1)

    from app import db
    from app.clean.pipeline import run_clean

    skus = [f"anom_seed_{i:02d}" for i in range(N_SKUS)]
    base_prices = {s: round(100.0 + i * 5.0, 2) for i, s in enumerate(skus)}
    target_prices = {s: round(p * JUMP, 2) for s, p in base_prices.items()}

    # 「该日已有数据 → 先清理再种」：先对两天已有 stg 跑一遍 clean，避免脏数据滞留/漏算
    pre_cleaned = {}
    for d in (base_day, target):
        exists = db.query(
            "SELECT COUNT(*) c FROM stg_price_item WHERE captured_date=%(d)s "
            "AND run_id NOT IN (%(r1)s, %(r2)s)",
            {"d": d, "r1": RUN_BASE_DAY, "r2": RUN_TARGET_DAY}, pool="rw",
        )[0]["c"]
        if int(exists) > 0:
            pre_cleaned[str(d)] = {"existing_rows": int(exists), "clean": run_clean(d)}

    # 1) 前一日基准价 → stg → clean（写入 price_snapshot 作为 prev）
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, build_rows(base_day, RUN_BASE_DAY, base_prices, 3))
    rep_base = run_clean(base_day)

    # 2) 当日 10 条突变 → stg → clean（detect_anomaly 对比 prev）
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, build_rows(target, RUN_TARGET_DAY, target_prices, 3))
    rep_target = run_clean(target)

    # 3) 落库核对：10 个 SKU 全命中 anomaly_flag=1
    rows = db.query(
        "SELECT sku_id, price, anomaly_flag, anomaly_reason FROM price_snapshot "
        "WHERE platform=%(p)s AND sku_id LIKE 'anom_seed_%%' AND captured_date=%(d)s "
        "ORDER BY sku_id",
        {"p": PLATFORM, "d": target}, pool="rw",
    )
    flagged = [r for r in rows if int(r["anomaly_flag"] or 0) == 1]
    flagged_skus = sorted(r["sku_id"] for r in flagged)
    all_hit = flagged_skus == skus

    # 目标日全部 anomaly_flag=1 计数（含其它来源）
    total_flag = db.query(
        "SELECT COUNT(*) c FROM price_snapshot WHERE captured_date=%(d)s AND anomaly_flag=1",
        {"d": target}, pool="rw",
    )[0]["c"]

    ok = all_hit and len(flagged) >= N_SKUS and int(total_flag) >= N_SKUS
    out = {
        "base_date": str(base_day), "target_date": str(target),
        "jump": f"+{(JUMP - 1) * 100:.0f}%",
        "base_clean": {k: rep_base.get(k) for k in ("total", "passed", "blocked", "anomaly")},
        "target_clean": {k: rep_target.get(k) for k in ("total", "passed", "blocked", "anomaly")},
        "pre_cleaned_existing": pre_cleaned,
        "seed_rows_target": len(rows),
        "flagged_seed": len(flagged),
        "skus_hit": f"{len(flagged_skus)}/{N_SKUS}",
        "flagged_skus": flagged_skus,
        "target_day_total_anomaly_flag": int(total_flag),
        "pass": ok,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())