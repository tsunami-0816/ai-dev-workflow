# -*- coding: utf-8 -*-
"""固定种子脏样本生成器（T34 / D-90 / C06）。

用途：用固定种子造 50 条脏 stg 行 → 灌 stg_price_item → 走真实清洗入口 run_clean()
→ 断言 blocked ≥ 45（本脚本构造为 47 拦 / 3 过），且重复执行结果完全一致。

设计：
  - 50 条 = 44 条必拦 + 6 条组成 3 对批内重复（每对只拦较早一条 = 3 拦，3 过）。
  - 拦住来源：required(6) / required_price(6) / range price(8) / range sales(12)
    / enum platform(12)；重复 duplicate(3)。
  - 固定 SEED 打乱类别顺序（同种子 → 同顺序同结果）；SKU 固定 dirty_000..dirty_049。
  - 专用 run_id（900001 / 重复对用 900002 存较早一条）避免与真实采集 run 冲突；
    stg 唯一键 (run_id, platform, sku_id) → 重跑 ON DUPLICATE KEY UPDATE 幂等，不删任何数据。
  - 日期默认 2026-12-19（独立空白日）；若该日已有非本脚本 stg 行 → 拒绝执行（退出码 2），
    防止把真实数据混进 50 条口径。

用法（cwd = 05_代码/backend，DB 需在跑）：
  py -3.11 scripts/gen_dirty.py
  py -3.11 scripts/gen_dirty.py --date 2026-12-19 --json-out data/reports/gen_dirty.json
退出码：0 达标（total=50 且 blocked≥45）；1 未达标；2 参数/环境不满足。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

SEED = 20261223
N_ROWS = 50
RUN_BASE = 900001
RUN_DUP_EARLY = 900002  # 重复对里「较早」那条的 run_id（stg 唯一键含 run_id）
DEFAULT_DATE = "2026-12-19"
BLOCK_TARGET = 45

# 44 条必拦类别（数量总和 44）
CATEGORY_PLAN = [
    ("required", 6),
    ("required_price", 6),
    ("range_price", 8),
    # 注：stg.title 列宽 varchar(255) 与 TITLE_MAX=255 同宽，超长标题存不进 stg，
    # 故 range 类拦截全部用价格越界/负销量两类承载（各 8 / 12 条）
    ("range_sales", 12),
    ("enum_platform", 12),
]
DUPLICATE_PAIRS = 3  # 6 行 → 3 对

VALID_PLATFORMS = ["jd", "tmall", "pdd", "douyin", "mock"]

UPSERT_SQL = (
    "INSERT INTO stg_price_item "
    "(run_id, platform, sku_id, title, shop, url, url_hash, raw_price_text, price, "
    " raw_sales_text, sales_num, captured_date, crawled_at, cleaned_flag) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0) "
    "ON DUPLICATE KEY UPDATE title=VALUES(title), shop=VALUES(shop), url=VALUES(url), "
    "url_hash=VALUES(url_hash), raw_price_text=VALUES(raw_price_text), price=VALUES(price), "
    "raw_sales_text=VALUES(raw_sales_text), sales_num=VALUES(sales_num), "
    "captured_date=VALUES(captured_date), crawled_at=VALUES(crawled_at), cleaned_flag=0"
)


def build_rows(day: date, seed: int = SEED) -> tuple[list[dict], dict[str, str]]:
    """返回 (50 行 stg dict, {sku_id: 期望命中规则})；纯函数，同种子同结果。"""
    rng = random.Random(seed)
    cats: list[str] = []
    for name, cnt in CATEGORY_PLAN:
        cats.extend([name] * cnt)
    assert len(cats) == 44
    for k in range(DUPLICATE_PAIRS):
        cats.extend([f"dup_late_{k}", f"dup_early_{k}"])
    assert len(cats) == N_ROWS
    rng.shuffle(cats)

    base_ts = datetime(day.year, day.month, day.day, 3, 0, 0)
    rows: list[dict] = []
    expect: dict[str, str] = {}

    dup_skus = [f"dirty_dup_{k:02d}" for k in range(DUPLICATE_PAIRS)]
    for i, cat in enumerate(cats):
        sku = f"dirty_{i:03d}"
        ts = base_ts + timedelta(seconds=10 + i)  # 顺序确定：后出现的 crawled_at 更晚
        platform = VALID_PLATFORMS[i % len(VALID_PLATFORMS)]
        price = round(60.0 + rng.randint(0, 400) + 0.9, 2)
        row = {
            "run_id": RUN_BASE,
            "platform": platform,
            "sku_id": sku,
            "title": f"脏样本 {i:02d} 测试商品 【限时特价】",
            "shop": "dirty_shop",
            "url": f"/detail?platform={platform}&sku={sku}",
            "url_hash": f"{seed:08x}{i:032d}"[:40],
            "raw_price_text": f"¥{price}",
            "price": price,
            "raw_sales_text": "120人付款",
            "sales_num": None,
            "captured_date": day,
            "crawled_at": ts,
        }
        if cat == "required":
            row["title"] = "   "  # 必填：标题为空
            expect[sku] = "required"
        elif cat == "required_price":
            row["price"] = None
            row["raw_price_text"] = "面议"
            expect[sku] = "required_price"
        elif cat == "range_price":
            bad = (0.0, -5.0, 999999.0)[i % 3]
            row["price"] = bad
            row["raw_price_text"] = str(bad)
            expect[sku] = "range"
        elif cat == "range_sales":
            row["sales_num"] = -rng.randint(1, 99)
            row["raw_sales_text"] = "销量为负"
            expect[sku] = "range"
        elif cat == "range_title":
            row["title"] = "超长标题" * 70  # 280 字 > 255
            expect[sku] = "range"
        elif cat == "enum_platform":
            row["platform"] = "taobao"  # 合法枚举只有 jd/tmall/pdd/douyin/mock
            row["url"] = f"/detail?platform=taobao&sku={sku}"
            expect[sku] = "enum"
        elif cat.startswith("dup_early_") or cat.startswith("dup_late_"):
            k = int(cat.rsplit("_", 1)[1])
            row["sku_id"] = dup_skus[k]
            row["platform"] = VALID_PLATFORMS[k % len(VALID_PLATFORMS)]  # 同一对必须同 platform 才构成批内重复
            row["url"] = f"/detail?platform={row['platform']}&sku={dup_skus[k]}"
            row["url_hash"] = f"dup{k:02d}{seed:08x}"[:40]
            if cat.startswith("dup_early_"):
                row["run_id"] = RUN_DUP_EARLY
                # 固定时间：earlier = base+200s+2k，later = base+201s+2k（与打乱顺序无关）
                row["crawled_at"] = base_ts + timedelta(seconds=200 + 2 * k)
                expect[dup_skus[k]] = "duplicate"
            else:
                row["crawled_at"] = base_ts + timedelta(seconds=201 + 2 * k)
        rows.append(row)
    return rows, expect


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="固定种子 50 条脏样本 → 灌 stg → 真实清洗（D-90）")
    ap.add_argument("--date", default=DEFAULT_DATE, help=f"样本日期（默认 {DEFAULT_DATE}，空白独立日）")
    ap.add_argument("--json-out", default="", help="结果 JSON 输出路径（可选）")
    args = ap.parse_args(argv)

    try:
        day = datetime.strptime(args.date, "%Y-%m-%d").date()
    except ValueError:
        print(f"[gen_dirty] 日期非法：{args.date}", file=sys.stderr)
        return 2

    from app import db
    from app.clean.pipeline import run_clean

    # 防混口径：该日若已有非本脚本 stg 行 → 拒绝
    other = db.query(
        "SELECT COUNT(*) c FROM stg_price_item WHERE captured_date=%(d)s AND run_id NOT IN (%(r1)s, %(r2)s)",
        {"d": day, "r1": RUN_BASE, "r2": RUN_DUP_EARLY}, pool="rw",
    )[0]["c"]
    if int(other) > 0:
        print(f"[gen_dirty] {day} 已有 {other} 条其它来源的 stg 行；请换空白日期（如 2026-12-19），"
              f"避免混入 50 条口径", file=sys.stderr)
        return 2

    rows, expect = build_rows(day, SEED)
    with db.transaction() as conn:
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, [
                (r["run_id"], r["platform"], r["sku_id"], r["title"], r["shop"], r["url"], r["url_hash"],
                 r["raw_price_text"], r["price"], r["raw_sales_text"], r["sales_num"],
                 r["captured_date"], r["crawled_at"])
                for r in rows
            ])

    report = run_clean(day)
    reasons = report.get("reasons", {})
    blocked = int(report.get("blocked", 0))
    total = int(report.get("total", 0))
    ok = total == N_ROWS and blocked >= BLOCK_TARGET

    # 落库明细核对（clean_issue）
    issue_rows = db.query(
        "SELECT rule, COUNT(*) c FROM clean_issue WHERE run_date=%(d)s GROUP BY rule ORDER BY rule",
        {"d": day}, pool="rw",
    )
    out = {
        "date": str(day), "seed": SEED, "rows": len(rows),
        "clean": {"total": total, "passed": report.get("passed"), "blocked": blocked,
                  "imputed": report.get("imputed"), "anomaly": report.get("anomaly"),
                  "reasons": reasons, "elapsed_ms": report.get("elapsed_ms")},
        "clean_issue_by_rule": {r["rule"]: int(r["c"]) for r in issue_rows},
        "blocked_rate": f"{blocked}/{total}",
        "pass_threshold": f"blocked >= {BLOCK_TARGET}",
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