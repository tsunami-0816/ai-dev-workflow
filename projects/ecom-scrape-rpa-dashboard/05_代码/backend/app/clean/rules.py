# -*- coding: utf-8 -*-
"""清洗规则（L5 / T16 / D-40~D-44）。

固定顺序（顺序即优先级，架构 §3 L5）：必填 → 缺价沿用 → 范围 → 枚举 → 批内唯一。
本模块只做「判定 + 理由」，不写库；写库统一走 clean/pipeline.py 唯一写入口（D-47）。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.clean import normalize
from app.config import VALID_PLATFORMS

PRICE_MIN = 0.01
PRICE_MAX = 99999.0
TITLE_MAX = 255
SALES_UNITS = {"件", "万", None}

# 与 clean_report.reasons_json 的键一一对应（C06 证据）
RULES = ("required", "required_price", "range", "enum", "duplicate", "unexpected")


@dataclass
class Issue:
    """一条拦截明细（clean_issue 一行）。"""

    run_date: object
    platform: str
    sku_id: str | None
    rule: str
    field: str | None = None
    raw_value: str | None = None
    detail: str | None = None

    def as_tuple(self) -> tuple:
        return (
            self.run_date,
            self.platform,
            self.sku_id,
            self.rule,
            self.field,
            (self.raw_value or "")[:255] or None,
            (self.detail or "")[:255] or None,
        )


def normalize_row(row: dict) -> dict:
    """归一化（T15，与适配器同源）：raw_price_text → price、raw_sales_text → sales_num+unit、title → title_norm。"""
    out = dict(row)
    out["title"] = (row.get("title") or "").strip()
    out["title_norm"] = normalize.normalize_title(out["title"])
    price = row.get("price")
    if price is None:
        price = normalize.parse_price(row.get("raw_price_text"))
    out["price"] = round(float(price), 2) if price is not None else None
    out["sales_unit"] = normalize.sales_unit(row.get("raw_sales_text"))
    sales_num = row.get("sales_num")
    if sales_num is None:
        sales_num = normalize.parse_sales(row.get("raw_sales_text"))
    out["sales_num"] = int(sales_num) if sales_num is not None else None
    out["imputed"] = 0
    return out


def _is_blank(v) -> bool:
    return v is None or str(v).strip() == ""


def _latest_per_key(rows: list[dict]) -> set[int]:
    """批内 (platform, sku_id, captured_date) 唯一：保留 crawled_at 最晚一条，返回保留行的 id() 集合。"""
    latest: dict[tuple, dict] = {}
    for r in rows:
        key = (r.get("platform"), r.get("sku_id"), str(r.get("captured_date")))
        cur = latest.get(key)
        if cur is None or (str(r.get("crawled_at") or ""), int(r.get("id") or 0)) >= (
            str(cur.get("crawled_at") or ""),
            int(cur.get("id") or 0),
        ):
            latest[key] = r
    return {id(v) for v in latest.values()}


def apply_rules(
    rows: list[dict],
    prev_prices: dict[tuple, float],
    run_date,
) -> tuple[list[dict], list[dict], list[Issue], dict]:
    """四类规则 + 缺价沿用。返回 (通过行, 拦截行, issues, reasons 计数)。

    rows 必须是 normalize_row() 的输出；prev_prices: {(platform, sku_id): 上一有效价}。
    一行只记第一条命中的规则（固定优先级），因此 blocked 数 == issues 数（T18 验收）。
    """
    reasons = {r: 0 for r in RULES}
    issues: list[Issue] = []
    passed: list[dict] = []
    blocked: list[dict] = []
    keep_ids = _latest_per_key(rows)

    def _block(row: dict, rule: str, fld: str | None = None, raw=None, detail: str | None = None) -> None:
        reasons[rule] = reasons.get(rule, 0) + 1
        issues.append(Issue(
            run_date=run_date,
            platform=str(row.get("platform") or ""),
            sku_id=row.get("sku_id"),
            rule=rule,
            field=fld,
            raw_value=None if raw is None else str(raw),
            detail=detail,
        ))
        blocked.append(row)

    for row in rows:
        try:
            # 2 必填校验
            if _is_blank(row.get("platform")) or _is_blank(row.get("sku_id")) or not (row.get("title") or "").strip():
                fld = "platform" if _is_blank(row.get("platform")) else (
                    "sku_id" if _is_blank(row.get("sku_id")) else "title")
                _block(row, "required", fld, row.get(fld), f"{fld} 为空")
                continue

            # 3 价格缺失策略（ADR-06）：有历史则沿用并标 imputed，无历史则拦截，绝不编造
            if row.get("price") is None:
                prev = prev_prices.get((row["platform"], row["sku_id"]))
                if prev is not None:
                    row["price"] = round(float(prev), 2)
                    row["imputed"] = 1
                else:
                    _block(row, "required_price", "price", row.get("raw_price_text"), "缺价且无历史可沿用")
                    continue

            # 4 范围校验
            price = float(row["price"])
            if price < PRICE_MIN or price > PRICE_MAX:
                _block(row, "range", "price", row.get("raw_price_text"),
                       f"price={price} 超出 [{PRICE_MIN}, {PRICE_MAX}]")
                continue
            if row.get("sales_num") is not None and int(row["sales_num"]) < 0:
                _block(row, "range", "sales_num", row.get("raw_sales_text"), "sales_num < 0")
                continue
            if len(row.get("title") or "") > TITLE_MAX or len(row.get("title_norm") or "") > TITLE_MAX:
                _block(row, "range", "title", (row.get("title") or "")[:100], f"title 长度超过 {TITLE_MAX}")
                continue

            # 5 枚举校验
            if row.get("platform") not in VALID_PLATFORMS:
                _block(row, "enum", "platform", row.get("platform"), "platform 不在合法枚举内")
                continue
            if row.get("sales_unit") not in SALES_UNITS:
                _block(row, "enum", "sales_unit", row.get("raw_sales_text"), "sales_unit 非法")
                continue

            # 6 批内唯一校验：(platform, sku_id, captured_date) 重复 → 只留 crawled_at 最晚一条
            if id(row) not in keep_ids:
                _block(row, "duplicate", "sku_id", row.get("sku_id"), "批内重复，保留 crawled_at 最晚一条")
                continue

            passed.append(row)
        except Exception as e:  # noqa: BLE001 —— 单行异常只拦该行，不炸整批（L5 失败与降级）
            _block(row, "unexpected", None, None, f"{type(e).__name__}: {e}")

    return passed, blocked, issues, reasons