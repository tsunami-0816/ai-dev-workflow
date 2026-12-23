# -*- coding: utf-8 -*-
"""突变检测与同款聚合（L5 / T17 / D-45、D-46）。

- 突变：同 (platform, sku_id) 与上一有效快照比较，|Δ|/prev > 30% → anomaly_flag=1
  （标记不拦截：异常是业务信号，不是脏数据）。
- 同款：同品类内 difflib.SequenceMatcher 标题相似度 > 0.8 → 并查集聚组 same_group_id，
  供跨平台比价表使用。
"""
from __future__ import annotations

import difflib
import hashlib

ANOMALY_THRESHOLD = 0.30
SAME_GROUP_THRESHOLD = 0.80


def detect_anomaly(
    price: float,
    prev_price: float | None,
    threshold: float = ANOMALY_THRESHOLD,
) -> tuple[int, str | None]:
    """返回 (anomaly_flag, anomaly_reason)。没有上一有效价（首日）不算突变。"""
    if prev_price is None:
        return 0, None
    prev = float(prev_price)
    if prev <= 0:
        return 0, None
    delta = (float(price) - prev) / prev
    if abs(delta) > threshold:
        direction = "up" if delta > 0 else "down"
        return 1, f"price_{direction}:{abs(delta) * 100:.0f}%"
    return 0, None


def assign_same_groups(rows: list[dict], threshold: float = SAME_GROUP_THRESHOLD) -> None:
    """原地写 row["same_group_id"]：同 category 内两两相似度 > 0.8 的进同一组。

    组 id = "g" + sha1(组内字典序最小 title_norm)[:10]（同组内确定性一致）。
    仅 1 条成员的组不写 id（None），留给跨天/跨批的后续扫描。
    """
    n = len(rows)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(n):
        ti = rows[i].get("title_norm") or ""
        ci = rows[i].get("category")
        if not ti:
            continue
        for j in range(i + 1, n):
            tj = rows[j].get("title_norm") or ""
            if not tj or ci != rows[j].get("category"):
                continue
            if difflib.SequenceMatcher(None, ti, tj).ratio() > threshold:
                union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    for members in groups.values():
        if len(members) < 2:
            rows[members[0]]["same_group_id"] = None
            continue
        names = sorted((rows[m].get("title_norm") or "") for m in members)
        gid = "g" + hashlib.sha1(names[0].encode("utf-8")).hexdigest()[:10]
        for m in members:
            rows[m]["same_group_id"] = gid