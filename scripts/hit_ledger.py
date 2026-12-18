# -*- coding: utf-8 -*-
"""选题命中台账：把「项目 → 简历描述/面试问答库 → 投递/面试/Offer」串起来，
回答"做的这些项目到底有没有带来面试"（Q17）。

用法：
  py -3.11 scripts/hit_ledger.py sync
  py -3.11 scripts/hit_ledger.py log <项目> --event 投递|面试|offer --note "公司/岗位"
  py -3.11 scripts/hit_ledger.py show
台账：WORKFLOW_选题命中台账.md（事实数据，人工事件靠 log 记，sync 不覆盖计数）
"""
import argparse
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER = ROOT / "WORKFLOW_选题命中台账.md"
PROJ = ROOT / "projects"

HEADER = """# 选题命中台账

> 目的：验证「按 JD 选题 → 做项目 → 拿面试」这条链路有没有闭环（Q17）。
> 项目/简历列由 `scripts/hit_ledger.py sync` 从 `projects/<名>/10_交付/` 自动扫描；**投递/面试/Offer 计数只能通过 `hit_ledger.py log` 追加**（sync 不覆盖）。
> 使用：`py -3.11 scripts/hit_ledger.py log <项目> --event 投递|面试|offer --note "公司/岗位"`

| 项目 | 能力簇/来源 | 简历描述 | 面试问答库 | 投递数 | 面试数 | Offer数 | 面试命中率 | 最近更新 | 备注 |
|---|---|---|---|---|---|---|---|---|---|
"""


def _queue_sources():
    m = {}
    q = ROOT / "WORKFLOW_项目队列.md"
    if not q.exists():
        return m
    for line in q.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(c) == 9 and c[0] not in ("项目名", "") and not set(c[0]) <= set("-: "):
            m[c[0].strip("`")] = c[5][:40]
    return m


def _proj_rows():
    sources = _queue_sources()
    out = []
    if not PROJ.exists():
        return out
    for d in sorted(PROJ.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        resume = d / "10_交付" / "简历项目描述.md"
        qa = d / "10_交付" / "面试问答库.md"
        if not (resume.exists() or qa.exists()):
            continue
        out.append({"name": d.name, "resume": resume.exists(), "qa": qa.exists(),
                    "cluster": sources.get(d.name, "—")})
    return out


def _parse():
    rows = {}
    if not LEDGER.exists():
        return rows
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 10 or cells[0] in ("项目",) or set(cells[0]) <= set("-: "):
            continue
        rows[cells[0]] = cells
    return rows


def _rate(applied, interviews):
    try:
        a, i = int(applied), int(interviews)
    except Exception:
        return "—"
    return f"{i / a * 100:.0f}%" if a else "—"


def _write(rows: dict):
    lines = [HEADER.rstrip("\n")]
    for name in sorted(rows):
        c = rows[name]
        lines.append("| " + " | ".join(c) + " |")
    LEDGER.write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_sync(_a):
    old = _parse()
    rows = {}
    for p in _proj_rows():
        n = p["name"]
        prev = old.get(n)
        applied = prev[4] if prev and len(prev) > 4 else "0"
        inter = prev[5] if prev and len(prev) > 5 else "0"
        offer = prev[6] if prev and len(prev) > 6 else "0"
        note = prev[9] if prev and len(prev) > 9 else ""
        upd = prev[8] if prev and len(prev) > 8 else "—"
        rows[n] = [n, p["cluster"] or "—", "✅" if p["resume"] else "—", "✅" if p["qa"] else "—",
                   applied, inter, offer, _rate(applied, inter), upd, note or "—"]
    # 保留台账里已有但当前扫不到的项目（历史项目），避免丢数据
    for n, c in old.items():
        if n not in rows:
            rows[n] = c
    _write(rows)
    print(f"🟢 选题命中台账已同步：{len(rows)} 个项目（新增 {len([k for k in rows if k not in old])} 个）→ {LEDGER.name}")


def cmd_log(a):
    rows = _parse()
    if a.project not in rows:
        print(f"❌ 台账里没有项目 {a.project}（先跑 sync；名称须与 projects/ 下目录一致）")
        sys.exit(1)
    c = rows[a.project]
    while len(c) < 10:
        c.append("—")
    idx = {"投递": 4, "面试": 5, "offer": 6}[a.event]
    try:
        c[idx] = str(int(c[idx]) + 1)
    except Exception:
        c[idx] = "1"
    c[7] = _rate(c[4], c[5])
    c[8] = date.today().isoformat()
    if a.note:
        c[9] = (a.note if c[9] in ("—", "", None) else c[9] + "；" + a.note)[:120]
    rows[a.project] = c
    _write(rows)
    print(f"✅ 已记：{a.project} {a.event} +1（投递 {c[4]} / 面试 {c[5]} / Offer {c[6]}，命中率 {c[7]}）")


def cmd_show(_a):
    print(LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else "台账不存在，先跑 sync")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sync")
    p.set_defaults(fn=cmd_sync)
    p = sub.add_parser("log")
    p.add_argument("project")
    p.add_argument("--event", required=True, choices=["投递", "面试", "offer"])
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_log)
    p = sub.add_parser("show")
    p.set_defaults(fn=cmd_show)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()