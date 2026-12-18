# -*- coding: utf-8 -*-
"""项目自动推进·槽位计划器（2026-12-18 · 六维优化 #8）

规则（与 WORKFLOW_SOP §5.8 / WORKFLOW_项目队列「产能规则」一致）：
  - 槽位数只看 _生产运行日志.md 最新档位：tier=1 单槽 / tier=2 双槽（1 运行 + 1 生成）/ tier=3 三槽；
  - 生成槽空出 → 自动从「待开工」按能解锁 JD 数（同 slots.py 排序）补位、直接 init 进项目目录；
  - 碰到人工卡点 / 阻塞 / 缺设计书 → 停，不绕过卡点；
  - 设计队列（缺口项目队列 待设计）每轮自动出设计书入队（≤2 份，由 auto_pilot 设计批负责）；
  - 只在「今日求职 / 自动开工」这一轮里跑，不常驻、不后台轮询。
  - 本脚本只读队列 + 只做 init；不改各项目进展、不跳过人工卡点。

用法：
  py -3.11 autodrive.py            # 人读计划
  py -3.11 autodrive.py --json     # 机器读
  py -3.11 autodrive.py --apply    # 有空格就自动开工（wf init + queue --sync + 看板归档）
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GAP_QUEUE = Path(r"D:\lg\resume\缺口项目队列.md")

sys.path.insert(0, str(HERE))
import slots  # noqa: E402

SLOTS_BY_TIER = {1: 1, 2: 2, 3: 3}
DESIGN_BATCH = 2
PY = "py -3.11"


def gap_pending():
    """缺口队列里 state=待设计 的条目（P1 在前）。"""
    out = []
    if not GAP_QUEUE.exists():
        return out
    for line in GAP_QUEUE.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 6 or not re.match(r"^G\d+$", cells[0]):
            continue
        if cells[4] == "待设计":
            out.append({"id": cells[0], "cluster": cells[1][:40], "priority": cells[3],
                        "jd": cells[2][:30]})
    out.sort(key=lambda x: (0 if x["priority"].startswith("P1") else 1, x["id"]))
    return out


def make_plan():
    tier = slots._read_tier()
    total = SLOTS_BY_TIER.get(tier, 1)
    run_cap = 1
    gen_cap = max(0, total - run_cap)

    rows = slots.parse_queue()
    doing = [r for r in rows if r["status"].startswith("进行中")]
    todo = [r for r in rows if r["status"] == "待开工"]

    for r in doing:
        b = slots.board(r["name"])
        r["b"] = b
        r["blocked"] = slots.human_blocked(b)
        r["run"] = any(k in b.get("stage", "") for k in slots.RUN_HINT)

    run_used = [r for r in doing if r["run"]][:run_cap]
    gen_used = [r for r in doing if (not r["run"]) and (not r["blocked"])][:gen_cap]
    free_gen = max(0, gen_cap - len(gen_used))
    free_run = max(0, run_cap - len(run_used))

    todo_sorted = sorted(todo, key=lambda r: (-slots.cover(r), r["name"]))
    ready = [r for r in todo_sorted
             if (slots.QUEUE_DIR / r["name"] / "00_项目设计书.md").exists()]
    no_design = [r["name"] for r in todo_sorted if r not in ready]
    start = ready[:free_gen]

    blocked = [{"name": r["name"], "stage": r["b"].get("stage", ""),
                "next": r["b"].get("next", r["block"])} for r in doing if r["blocked"]]
    gaps = gap_pending()

    stops = []
    for b in blocked:
        stops.append("人工卡点：%s（%s）" % (b["name"], b["stage"][:40]))
    if free_gen == 0:
        stops.append("生成槽已满：%s" % ("、".join(r["name"] for r in gen_used) or "被占用"))
    if free_run == 0 and run_used:
        stops.append("运行槽被占：%s" % "、".join(r["name"] for r in run_used))
    if no_design:
        stops.append("待开工缺设计书 %d 个：%s" % (len(no_design), "、".join(no_design[:3])))
    if not todo_sorted:
        stops.append("待开工队列为空")
    if free_gen > 0 and not ready and not blocked:
        stops.append("无可用设计书可开工")

    if start:
        action = "自动开工：%s（空生成槽 %d）" % ("、".join(r["name"] for r in start), free_gen)
    elif free_gen == 0:
        action = "本轮不开了新项目：生成槽满（等槽空出自动补位）"
    else:
        action = "本轮无可自动开工项目（原因见 stops）"

    return {
        "tier": tier, "slots": total, "run_cap": run_cap, "gen_cap": gen_cap,
        "free_gen": free_gen, "free_run": free_run,
        "doing": [{"name": r["name"], "stage": r["b"].get("stage", ""),
                   "blocked": r["blocked"], "run": r["run"]} for r in doing],
        "todo": len(todo_sorted),
        "start": [{"name": r["name"], "cover": slots.cover(r)} for r in start],
        "blocked": blocked,
        "design_pending": len(gaps),
        "design_take": gaps[:DESIGN_BATCH],
        "stops": stops,
        "action": action,
    }


def apply_plan(plan):
    started = []
    for it in plan.get("start") or []:
        name = it["name"]
        r = subprocess.run([PY, "-m", "workflow_cli.cli", "init", name],
                           cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print("  ✗ 开工失败 %s：%s" % (name, (r.stdout or r.stderr or "").strip()[:160]))
            continue
        subprocess.run([PY, "-m", "workflow_cli.cli", "queue", "--sync"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
        subprocess.run([PY, str(HERE / "slots.py"), "--archive"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
        started.append(name)
    return started


def main():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    plan = make_plan()
    if "--apply" in sys.argv:
        started = apply_plan(plan)
        plan["started_now"] = started
        if started:
            plan = make_plan()
            plan["started_now"] = started
    if "--json" in sys.argv:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    print("档位 tier=%d｜总槽 %d（运行 1 + 生成 %d）｜生成空槽 %d｜待开工 %d" % (
        plan["tier"], plan["slots"], plan["gen_cap"], plan["free_gen"], plan["todo"]))
    for d in plan["doing"]:
        print("  · 进行中 %s：%s%s" % (d["name"], d["stage"][:50],
                                    "  [人工卡点]" if d["blocked"] else ""))
    print("  → " + plan["action"])
    if plan.get("started_now"):
        print("  已自动开工：" + "、".join(plan["started_now"]))
    for s in plan["stops"]:
        print("  ! 停：" + s)
    print("缺口设计：待设计 %d 条，本轮自动出设计书 ≤%d：%s" % (
        plan["design_pending"], DESIGN_BATCH,
        "、".join("%s %s" % (g["id"], g["cluster"][:16]) for g in plan["design_take"]) or "无"))
    return 0


if __name__ == "__main__":
    sys.exit(main())