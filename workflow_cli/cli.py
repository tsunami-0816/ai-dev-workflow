#!/usr/bin/env python3
"""
wf — 从 0 到 1 项目自动工作流命令行工具

命令：
  wf init <项目名> [--desc "原始描述" | --desc-file 路径]   从模板创建新项目
  wf list                                                    列出所有项目
  wf status [项目名]                                          查看项目进度看板
  wf next [项目名]                                            当前步骤 + 应使用的提示词模板
  wf prompt <步骤号>                                          打印指定步骤的提示词模板（如 wf prompt 6 / wf prompt 8.5 / wf prompt 0.1）
  wf step <步骤号>                                            单步卡：本步 SOP 原文 + 提示词路径 + 必交产物（只读本步）
  wf doctor                                                  一键体检：steps/queue/sop视图三检 + git 工作区 + 失败日志审计
  wf retro [--write]                                         自迭代复盘：失败日志根因 + 未结 backlog → 改进提案
  wf iterate start --reason ... --evidence ... / finish --summary ... / abort   自动迭代闭环（全绿自动提交+记日志，不绿自动回滚）
  wf history [-n 10]                                         查看 WORKFLOW_自动迭代日志.md 最近 N 条
  wf reflect                                                 反思入口：失败日志新增行 → 反思卡 + 待反思表（wf log 自动调用）
  wf digest                                                  自动迭代日报 → docs/自动迭代/日报_YYYYMMDD.md
  wf advance <项目名> <阶段描述>                              更新看板「当前阶段」
  wf queue [--sync | --check [--allow-missing]]               队列事实列：从看板+门禁推导 / 回写 / 校验
  wf log <项目名> --step N --category ... --desc ...         记录失败日志
  wf check deps <路径>                                       依赖版本真实性校验
  wf check secrets <路径>                                    硬编码密钥扫描
  wf check contract export <url> <输出路径>                  导出后端 OpenAPI 契约
  wf check contract check <契约路径> <前端目录>               校验前端调用符合契约
  wf check regression <p0_cases.json>                        P0 自动化回归测试

工作流根目录识别：从当前目录向上查找含 WORKFLOW_工作流主控.md 的目录。
"""

import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_MARKER = "WORKFLOW_工作流主控.md"
TEMPLATE_NAME = "_TEMPLATE_新项目"
QUEUE_FILE = "WORKFLOW_项目队列.md"

# 2026-11-09：主控已瘦身为 <100 行指针文件，规则正文拆到专项文件。
# 一致性校验的事实源随之改到下面四份文件，主控只保留「总执行顺序」流程图。
# 改章节标题时，必须同步改本文件的解析正则，否则 wf steps --check 会整片报红。
STEPDEF_FILE = "WORKFLOW_步骤定义.md"
RULEBOOK_FILE = "WORKFLOW_规则库.md"
GATE_FILE = "WORKFLOW_卡点协议.md"
EXEC_FILE = "WORKFLOW_执行约定.md"

# 设计模块 0.1~0.5：不写进 steps.yaml 的 steps 列表（没有项目看板，走 projects/_队列/），
# steps.yaml 的 design_module 段登记它；此处是段缺失时的兜底，命名与 WORKFLOW_步骤定义.md 一致。
DESIGN_MODULE_FALLBACK = [
    {"id": "0.1", "name": "JD 结构化拆解", "prompt": "step00_1_拆解JD.md"},
    {"id": "0.2", "name": "作品集画像扫描", "prompt": "step00_2_建画像库.md"},
    {"id": "0.3", "name": "缺口分析", "prompt": None},
    {"id": "0.4", "name": "候选选题矩阵", "prompt": "step00_3_选题设计.md"},
    {"id": "0.5", "name": "一页纸项目设计书", "prompt": None},
]
DESIGN_MODULE_IDS = {str(d["id"]) for d in DESIGN_MODULE_FALLBACK}
# 迭代线复用段：I2/I3 复用生产线中段/尾段，不登记 steps.yaml，步骤定义表里出现但不参与双向集合校验
REUSE_SEGMENT_IDS = {"I2", "I3"}
# WORKFLOW_步骤定义.md 步骤表里反引号包着的提示词文件名（只认 prompts/ 下的 stepXX_*.md）
PROMPT_REF_RE = re.compile(r"`(step[^`\s/]*\.md)`")
# 规则引用 R<数字> / R-<数字>（前后不能沾字母数字，避免误伤 CR2 这类标识）
RULE_REF_RE = re.compile(r"(?<![A-Za-z0-9_])R(-?\d+)(?!\d)")
# 区间写法 R1~R25（~ 或全角 ～）
RULE_RANGE_RE = re.compile(r"(?<![A-Za-z0-9_])R(\d+)\s*[~～]\s*R(\d+)(?!\d)")
# P1-2：区间校验同时接受半角连字符（R1-R25），上限必须等于现行最大规则号
RULE_RANGE_STRICT_RE = re.compile(r"(?<![A-Za-z0-9_])R(\d+)\s*[~～-]\s*R(\d+)(?!\d)")
# P1-1：规则副本四载体（AGENTS.md 为正文，其余三份只许是同构指针）
RULE_CARRIERS = [
    "AGENTS.md",
    ".github/copilot-instructions.md",
    ".trae/rules/project_rules.md",
    ".cursor/rules/workflow.mdc",
]
RULE_CARRIER_REQUIRED = ["step00 卡点1", "第 11 步", "R-1", "R-2", "R-3", "机器校验优先"]
RULE_CARRIER_STALE = ["主控 §", "§2 步骤表", "§5 卡点", "§6 循环", "§7 看板", "§8 核心规则"]


def find_root() -> Path:
    """从当前目录向上查找工作流根目录"""
    d = Path.cwd().resolve()
    for _ in range(10):
        if (d / ROOT_MARKER).exists():
            return d
        if d.parent == d:
            break
        d = d.parent
    print(f"❌ 未找到工作流根目录（缺少 {ROOT_MARKER}）。请在工作流目录内运行，或 cd 到该目录。")
    sys.exit(1)


def project_dir(root: Path, name: str) -> Path:
    p = root / "projects" / name
    if not p.exists():
        print(f"❌ 项目不存在：{p}")
        sys.exit(1)
    return p


def _load_config(root: Path) -> dict:
    """读取 workflow/steps.yaml 全文（步骤单一事实源）。"""
    f = root / "workflow" / "steps.yaml"
    if not f.exists():
        return {}
    try:
        import yaml
    except ImportError:
        print("❌ 缺少 PyYAML，请先 pip install pyyaml")
        sys.exit(2)
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {}


def _load_steps(root: Path) -> list:
    """读取 workflow/steps.yaml 的 steps 段。"""
    return _load_config(root).get("steps") or []


def _design_module(root: Path) -> list:
    """读取 steps.yaml 的 design_module 段（设计模块 0.1~0.5）；未登记时用内置兜底。"""
    dm = _load_config(root).get("design_module")
    return dm if isinstance(dm, list) and dm else list(DESIGN_MODULE_FALLBACK)


def step_to_prompt(root: Path, step: str) -> Path:
    """步骤号 -> prompts/ 下的模板文件（优先读 steps.yaml，未登记时按命名兜底）"""
    # 设计模块 0.1~0.5 不在 steps 列表里，先查 design_module 段，不能因 0.x 未登记 steps 就报错
    for dm in _design_module(root):
        if str(dm.get("id", "")).upper() == step.upper():
            name = dm.get("name") or "设计模块"
            if not dm.get("prompt"):
                print(f"第 {step} 步（{name}）无模板，按 WORKFLOW_步骤定义.md §3.1 执行（基于上游产物直接分析）。")
                sys.exit(0)
            f = root / "prompts" / dm["prompt"]
            if f.exists():
                return f
            print(f"❌ 第 {step} 步（{name}）声明的提示词不存在：{f}")
            sys.exit(1)

    for s in _load_steps(root):
        if str(s["id"]).upper() == step.upper():
            if not s.get("prompt"):
                print(f"第 {step} 步（{s['name']}）无提示词模板，按 WORKFLOW_步骤定义.md 步骤表用脚本/命令执行。")
                sys.exit(0)
            f = root / "prompts" / s["prompt"]
            if f.exists():
                return f
            print(f"❌ 第 {step} 步在 steps.yaml 中声明的提示词不存在：{f}")
            sys.exit(1)

    prompts = root / "prompts"
    if step.upper() in ("5A", "5B"):
        f = prompts / ("step05A_后端开发.md" if step.upper() == "5A" else "step05B_前端开发.md")
        if f.exists():
            return f
    if step in ("8.5",):
        f = prompts / "step08_5_安全扫描.md"
        if f.exists():
            return f
    matches = sorted(prompts.glob(f"step{int(float(step)):02d}_*.md"))
    if matches:
        return matches[0]
    print(f"❌ 找不到第 {step} 步的提示词模板（先用 wf steps 看已登记步骤）")
    sys.exit(1)


# ---------- 队列事实列推导 ----------

def _load_gate_module(root: Path):
    """复用门禁脚本的产物清单与检查逻辑，避免第二份 GATE_ITEMS。"""
    sys.path.insert(0, str(root / "scripts"))
    import workflow_completion_check as gate  # noqa: E402
    return gate


def _read_board(pdir: Path) -> dict:
    """从看板提取推导状态所需的事实：当前阶段、第 11 步是否完成、完成日期、卡点、搁置标记。"""
    info = {"exists": False, "stage": "", "step11_done": False,
            "dates": [], "checkpoint": "", "shelved": False, "closed": False}
    board = pdir / "_项目状态.md"
    if not board.exists():
        return info
    info["exists"] = True
    text = board.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"当前阶段：\*\*(.+?)\*\*", text)
    info["stage"] = m.group(1) if m else ""
    # 搁置判定只看「总体状态」与「当前阶段」两行，不做全文子串匹配：
    # 全文匹配会把「开工前已补做上个搁置项目的体检」这类正常叙述误判为搁置（2026-11-18 实证，
    # 本项目首次 --sync 即被误推成「已搁置」）。与 #103 BOARD_STALE 行级解析同口径。
    status_line = ""
    for line in text.splitlines():
        ms = re.match(r"\s*-?\s*\**总体状态\**：\s*(.+)", line)
        if ms:
            status_line = ms.group(1)
            break
    info["shelved"] = ("搁置" in status_line) or ("搁置" in info["stage"])

    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) < 5:
            continue
        if cells[0] in ("10.0", "10", "11"):
            d = re.search(r"\d{4}-\d{2}-\d{2}", cells[4] if len(cells) > 4 else "")
            if d:
                info["dates"].append(d.group(0))
            if cells[0] == "11" and "完成" in cells[2]:
                info["step11_done"] = True

    block = re.search(r"## 当前卡点（需要用户做什么）\s*\n(.*?)(?=\n## |\Z)", text, re.S)
    if block:
        # 忽略以 > 开头的说明性引用行，只取真实卡点内容
        body = " ".join(
            l.strip().lstrip("-").strip()
            for l in block.group(1).strip().splitlines()
            if l.strip() and not l.strip().startswith(">")
        )
        info["checkpoint"] = "" if (not body or "无卡点" in body or body == "无") else body[:60].replace("|", "／")
    # 2026-11-22 修：原用全文子串判 closed，看板备注里一句「门禁全绿」就把在产项目判成已完成。
    # 改为行级：只认「总体状态」行或「当前阶段」行里明确写交付/闭环。
    info["closed"] = False
    m_overall = re.search(r"- 总体状态：(.+)", text)
    if m_overall:
        val = m_overall.group(1).strip()
        # 模板占位行形如「未开始 / 进行中 / 卡在人工 / 已交付」，含斜杠说明还没填，不能当已交付
        if "/" not in val and any(w in val for w in ("已交付", "已闭环")):
            info["closed"] = True
    if info["stage"] and any(w in info["stage"] for w in ("项目已交付", "已闭环")):
        info["closed"] = True
    return info


def _infer_facts(root: Path, name: str, gate, current_state: str = "") -> dict:
    """推导队列事实列。date/checkpoint 为 None 表示沿用原值（如待开工项目的计划备注）。
    current_state 为队列行现有状态；若为「已搁置」且项目无生产目录，保留已搁置不覆盖。
    完成判据与 10.0 门禁同口径：产物齐套 + 问题台账收敛 + 设计→实施映射 100%，
    任一不 OK 都不得推导为「已完成」（禁止只看产物存在就算完成）。"""
    pdir = root / "projects" / name
    if not pdir.exists():
        # 预备仓库项目（projects/_队列/<名>/）：若无生产目录且队列已标「已搁置」，保留
        qdir = root / "projects" / "_队列" / name
        if current_state.strip() == "已搁置":
            return {"state": "已搁置", "date": None, "checkpoint": None}
        if not qdir.exists():
            return {"state": "待开工", "date": None, "checkpoint": None}
        # 预备仓库有待开工项目
        return {"state": "待开工", "date": None, "checkpoint": None}
    b = _read_board(pdir)
    if b["shelved"]:
        return {"state": "已搁置", "date": None, "checkpoint": "见看板搁置说明"}

    # 豁免项目：直接返回，不跑门禁
    is_exempt, exempt_reason = gate._is_exempt(root, name)
    if is_exempt:
        date = b["dates"][0] if b["dates"] else None
        return {"state": "已豁免", "date": date, "checkpoint": exempt_reason or "见豁免清单"}

    # 门禁项与 10.0 脚本同口径：生产线全部 items；路线=翻新追加翻新线专属 items；
    # 路线=迭代追加迭代线专属 items（I0/I1）
    gate_items = list(gate.GATE_ITEMS)
    route_fn = getattr(gate, "_read_project_route", None)
    refurb_fn = getattr(gate, "load_refurbish_gate_items", None)
    route = route_fn(pdir) if route_fn is not None else ""
    if route == "翻新" and refurb_fn is not None:
        gate_items.extend(refurb_fn())
    incremental_fn = getattr(gate, "load_incremental_gate_items", None)
    if route == "迭代" and incremental_fn is not None:
        gate_items.extend(incremental_fn())
    artifacts_ok = all(gate.check_one(pdir, it)["status"] == "OK" for it in gate_items)
    board_status = gate.check_board_consistency(pdir)["status"]

    # 复用完成门禁脚本的门禁项：问题台账（P0/P1 必须收敛）+ 设计→实施映射（100%）
    created_fn = getattr(gate, "_read_project_create_date", None)
    created = created_fn(pdir) if created_fn is not None else ""
    ledger_res = gate.check_ledger(pdir, created)
    mapping_res = gate.check_mapping(pdir, created)
    gate_reds = []
    if ledger_res["status"] != "OK":
        gate_reds.append("问题台账未过：" + (ledger_res.get("details") or ledger_res["status"]))
    if mapping_res["status"] != "OK":
        gate_reds.append("映射表未过：" + (mapping_res.get("details") or mapping_res["status"]))

    date = b["dates"][0] if b["dates"] else None
    if artifacts_ok and gate_reds:
        # 产物看似齐了，但台账/映射门禁没绿——不能算完成，把红色原因写进卡点列
        checkpoint = "；".join(gate_reds)[:60].replace("|", "／")
        return {"state": "⚠ 门禁未通过", "date": date, "checkpoint": checkpoint}
    if artifacts_ok and board_status == "BOARD_STALE":
        return {"state": "⚠ 看板未同步", "date": date, "checkpoint": "产物已齐但看板未回写"}
    if artifacts_ok:
        return {"state": "已完成", "date": date, "checkpoint": "无（门禁全绿）"}
    if b["closed"]:
        # 门禁脚本上线（2026-10-27）之前完成的项目：看板明确已交付，但凑不齐当前 11 项产物
        return {"state": "已完成（未过门禁）", "date": date,
                "checkpoint": "历史项目，未跑完成门禁"}
    stage = b["stage"] or "未知阶段"
    return {"state": f"进行中（{stage}）", "date": None,
            "checkpoint": b["checkpoint"] or "—"}


def _queue_rows(root: Path):
    """解析队列表：返回 (文件路径, 原始行, [(行号, 单元格列表)])。
    9 列：项目名 | 路线 | 业务一句话 | 设计书路径 | 状态 | 来源 JD | 启动日期 | 完成日期 | 当前卡点。"""
    path = root / QUEUE_FILE
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = []
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        cells = line.split("|")[1:-1]
        if len(cells) != 9:
            continue
        name = cells[0].strip()
        if not name or name == "项目名" or set(name) <= set("-: "):
            continue
        rows.append((i, cells))
    return path, lines, rows


BOARD_REL = Path("projects") / "_生产并行看板.md"
SLOTS_REL = Path("scripts") / "slots.py"


def _board_problems(root: Path, rows):
    """校验 projects/_生产并行看板.md 是否还是旧快照。

    看板由 scripts/slots.py 只读生成，只在有人主动跑脚本时刷新；
    项目从第 8 步走到收口、队列改成「已完成」后若不重跑，看板会一直停在旧步骤。
    """
    p = root / BOARD_REL
    if not p.exists():
        return ["看板 projects/_生产并行看板.md 不存在（跑 py -3.11 scripts/slots.py）"]
    t = p.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"> 队列：进行中 (\d+) / 待开工 (\d+) / 已搁置 (\d+) / 已完成 (\d+)", t)
    if not m:
        return ["看板缺少「队列：进行中 X / 待开工 Y / 已搁置 Z / 已完成 W」计数行"]
    want = {"进行中": 0, "待开工": 0, "已搁置": 0, "已完成": 0}
    for _, cells in rows:
        st = cells[4].strip()
        if st.startswith("进行中"):
            want["进行中"] += 1
        elif st == "待开工":
            want["待开工"] += 1
        elif "搁置" in st:
            want["已搁置"] += 1
        elif st.startswith("已完成") or "豁免" in st:
            want["已完成"] += 1
    got = {"进行中": int(m.group(1)), "待开工": int(m.group(2)),
           "已搁置": int(m.group(3)), "已完成": int(m.group(4))}
    probs = []
    if got != want:
        probs.append("看板计数 进行中%d/待开工%d/已搁置%d/已完成%d ≠ 队列 %d/%d/%d/%d"
                     % (got["进行中"], got["待开工"], got["已搁置"], got["已完成"],
                        want["进行中"], want["待开工"], want["已搁置"], want["已完成"]))
    for _, cells in rows:
        name = cells[0].strip().strip("`")
        st = cells[4].strip()
        if not name:
            continue
        if st.startswith("进行中") and ("`%s`" % name) not in t and ("**%s**" % name) not in t:
            probs.append("进行中项目 %s 不在看板上" % name)
        if st.startswith("已完成") or "搁置" in st:
            if ("`%s`" % name) in t:
                probs.append("%s 队列已是「%s」，看板仍列在工位上（旧快照）" % (name, st))
    return probs


def _regenerate_board(root: Path):
    """重建生产并行看板（调用 scripts/slots.py，不改任何项目状态）。"""
    sp = root / SLOTS_REL
    if not sp.exists():
        return False
    import contextlib
    import io
    import runpy
    old = sys.argv
    sys.argv = [str(sp)]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                runpy.run_path(str(sp), run_name="__main__")
            except SystemExit:
                pass
    finally:
        sys.argv = old
    return True


def _print_missing(missing):
    """--allow-missing：汇总跳过的本地不存在项目（不算失败）。"""
    if missing:
        print(f"ℹ️ 跳过 {len(missing)} 个本地不存在的项目（--allow-missing）：{'、'.join(missing)}")


def cmd_queue(args):
    root = find_root()
    gate = _load_gate_module(root)
    path, lines, rows = _queue_rows(root)
    diffs = []
    missing = []
    for idx, cells in rows:
        name = cells[0].strip()
        # CI 用：projects/ 下没有该目录的队列行不参与比对（prepare 仓库/异地检出常见），不算失败
        if args.allow_missing and not (root / "projects" / name).exists():
            missing.append(name)
            continue
        current_state = cells[4].strip() if len(cells) > 4 else ""
        if args.check and current_state == "已搁置":
            continue  # 已搁置是人工判断，--check 不做推导比对（改进建议 #67）
        facts = _infer_facts(root, name, gate, current_state)
        new_cells = list(cells)
        changed = []
        if cells[4].strip() != facts["state"]:
            changed.append(("状态", cells[4].strip(), facts["state"]))
            new_cells[4] = f" {facts['state']} "
        if facts["date"] and cells[7].strip() != facts["date"]:
            changed.append(("完成日期", cells[7].strip(), facts["date"]))
            new_cells[7] = f" {facts['date']} "
        if facts["checkpoint"] and cells[8].strip() != facts["checkpoint"]:
            changed.append(("当前卡点", cells[8].strip(), facts["checkpoint"]))
            new_cells[8] = f" {facts['checkpoint']} "
        if changed:
            diffs.append((name, changed))
            if args.sync:
                lines[idx] = "|" + "|".join(new_cells) + "|"

    if args.check:
        if not diffs:
            board_probs = _board_problems(root, rows)
            if board_probs:
                print("🔴 生产并行看板已过期（scripts/slots.py 只在主动跑时刷新）：")
                for pr in board_probs:
                    print(f"   - {pr}")
                print("   → 运行 wf queue --sync（回写队列并自动重建看板），或 py -3.11 scripts/slots.py --archive")
                _print_missing(missing)
                sys.exit(1)
            print("🟢 队列事实列与看板/门禁一致。")
            print("🟢 生产并行看板与队列一致（无旧快照）。")
            _print_missing(missing)
            sys.exit(0)
        print("🔴 队列事实列已过期（状态/完成日期/当前卡点禁止手改）：")
        for name, changed in diffs:
            for field, old, new in changed:
                print(f"   - {name} · {field}：表里是「{old}」，推导应为「{new}」")
        print("   → 运行 wf queue --sync 回写")
        _print_missing(missing)
        sys.exit(1)

    if args.sync:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"✅ 队列已回写：{path.name}（事实列 {len(diffs)} 处更新）")
        for name, changed in diffs:
            print(f"   - {name}：" + "；".join(f"{f}: {o} → {n}" for f, o, n in changed))
        if _regenerate_board(root):
            print("✅ 生产并行看板已按队列重建（projects/_生产并行看板.md）")
        else:
            print("⚠️ 未找到 scripts/slots.py，看板未重建")
        # 闭环自动复盘：状态刚变为「已完成」的项目 → 自动写一份 retro 复盘
        newly_closed = []
        for name, changed in diffs:
            for f, old, new in changed:
                if f == "状态" and not old.startswith("已完成") and new.startswith("已完成"):
                    newly_closed.append(name)
        if newly_closed:
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M")
            for name in newly_closed:
                print(f"📝 检测到项目闭环：{name} → 自动触发复盘")
            _retro_write(root, f"retro_{ts}.md")
        _print_missing(missing)
        return

    for name, changed in diffs:
        print(f"  {name}：" + "；".join(f"{f}: {o} → {n}" for f, o, n in changed))
    print(f"\n共 {len(diffs)} 个项目的事实列与看板不一致。运行 wf queue --sync 回写，或 --check 用于 CI。")
    _print_missing(missing)


def cmd_steps(args):
    """列出 / 校验 steps.yaml：提示词、fallback、看板模板与各专项文件是否对得上。

    事实源（2026-11-09 起，主控瘦身为指针文件后）：
      步骤表 / 翻新线协议 → WORKFLOW_步骤定义.md
      8.0 登记表 / 规则正文 / 休眠区 → WORKFLOW_规则库.md
      R-1/R-2 卡点落点 → WORKFLOW_卡点协议.md
      总执行顺序流程图 → WORKFLOW_工作流主控.md
    """
    root = find_root()
    steps = _load_steps(root)
    if not steps:
        print("❌ workflow/steps.yaml 缺失或为空")
        sys.exit(2)

    if not args.check:
        print(f"{'步骤':<6}{'owner':<9}{'名称':<26}提示词")
        for s in steps:
            print(f"{str(s['id']):<6}{str(s.get('owner','')):<9}{s['name']:<26}{s.get('prompt') or '—'}")
        return

    errors = []

    def _read(name):
        p = root / name
        if not p.exists():
            errors.append(f"专项文件缺失：{name}（一致性校验无法进行）")
            return ""
        return p.read_text(encoding="utf-8")

    main_text = _read(ROOT_MARKER)
    stepdef_text = _read(STEPDEF_FILE)
    rulebook_text = _read(RULEBOOK_FILE)
    gates_text = _read(GATE_FILE)
    exec_text = _read(EXEC_FILE)
    ids = [str(s["id"]) for s in steps]
    if len(ids) != len(set(ids)):
        errors.append("步骤 id 重复")
    id_set = set(ids)
    design = _design_module(root)
    design_ids = {str(d.get("id")) for d in design}
    if design_ids != DESIGN_MODULE_IDS:
        errors.append("design_module 段的步骤 id 必须正好是 0.1~0.5，实际：" + "、".join(sorted(design_ids)))
    design_prompt_files = {dm["prompt"] for dm in design if dm.get("prompt")}
    for dm in design:
        if dm.get("prompt") and not (root / "prompts" / dm["prompt"]).exists():
            errors.append(f"设计模块 {dm.get('id')}: 提示词不存在 prompts/{dm['prompt']}")
    for s in steps:
        sid = str(s["id"])
        for fb in s.get("fallback") or []:
            if str(fb) not in id_set:
                errors.append(f"{sid}: fallback 指向未登记步骤 {fb}")
        p = s.get("prompt")
        if p and not (root / "prompts" / p).exists():
            errors.append(f"{sid}: 提示词不存在 prompts/{p}")
        for art in s.get("artifacts") or []:
            if not art.get("path"):
                errors.append(f"{sid}: artifacts 缺少 path")
            if art.get("keywords") and not art.get("forbid"):
                errors.append(
                    f"{sid}/{art.get('path', '?')}: 带 keywords 的产物必须配 forbid"
                    "（防「未通过」命中「通过」的否定式绕过）"
                )

    # 步骤编排表 ↔ steps.yaml/design_module 双向集合：多行少行都报红
    # 事实源 = WORKFLOW_步骤定义.md「一、生产线」+「二、翻新线」+「三、迭代线」三张表
    step_tables = re.search(r"^## 一、.*?(?=^## 四、)", stepdef_text, re.M | re.S)
    step2_ids = set()
    if not step_tables:
        errors.append(
            "步骤编排表解析失败（找不到 WORKFLOW_步骤定义.md 的「一、生产线步骤编排表」~「四、双模块协议」区间）"
        )
    else:
        for line in step_tables.group(0).splitlines():
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if not cells:
                continue
            first = cells[0].replace("**", "").strip()
            if re.fullmatch(r"F\d+|I\d+|\d+(?:\.\d+)?[AB]?", first):
                step2_ids.add(first)
        # I2/I3 为复用段，不登记 steps.yaml，不参与双向集合比对
        step2_ids -= REUSE_SEGMENT_IDS
        expected_ids = id_set | design_ids
        if not step2_ids:
            errors.append("步骤编排表解析失败（未识别到任何步骤 id）")
        else:
            only_main = sorted(step2_ids - expected_ids)
            only_yaml = sorted(expected_ids - step2_ids)
            if only_main:
                errors.append("步骤定义表有但 steps.yaml/design_module 未登记：" + "、".join(only_main))
            if only_yaml:
                errors.append("steps.yaml/design_module 有但步骤定义表缺行：" + "、".join(only_yaml))
        # 提示词存在性：步骤表里反引号包着的 stepXX_*.md 必须真在 prompts/ 下
        # （design_module 段已单独校验过的文件不重复报）
        for fname in sorted(set(PROMPT_REF_RE.findall(step_tables.group(0)))):
            if fname in design_prompt_files:
                continue
            if not (root / "prompts" / fname).exists():
                errors.append(f"步骤定义表引用的提示词不存在：prompts/{fname}")

    # 问题台账：模板里必须有该文件，fallback 必须指向已登记步骤
    ledger = _load_config(root).get("ledger") or {}
    if ledger:
        lp = ledger.get("path")
        if not lp:
            errors.append("ledger 段缺少 path")
        elif not (root / "projects" / TEMPLATE_NAME / lp).exists():
            errors.append(f"ledger: 模板项目缺少 {lp}")
        for fb in ledger.get("fallback") or []:
            if str(fb) not in id_set:
                errors.append(f"ledger: fallback 指向未登记步骤 {fb}")

    # 8.0 登记表 vs 规则实体（正文活跃 ∪ 休眠区）一致。
    # 关键：休眠不是删除——规则休眠后从正文移入休眠区（条目标题 "R<id> …（休眠于…）"），
    # 登记表行必须保留（id 不回收）。三方 id 集合必须相等，缺一报红。
    table_ids = set(re.findall(r"^\| R(\d+) \|", rulebook_text, re.M))
    section_rules = re.search(r"^## 规则正文.*?(?=^### 休眠规则|\Z)", rulebook_text, re.M | re.S)
    body_ids, dormant_ids = set(), set()
    if section_rules:
        # 正文活跃规则标题 "N. **"，休眠区已用前瞻排除
        body_ids = set(re.findall(r"^(\d+)\. \*\*", section_rules.group(0), re.M))
    dormant_block = re.search(r"^### 休眠规则.*", rulebook_text, re.M | re.S)
    if dormant_block:
        for line in dormant_block.group(0).splitlines():
            if line.strip().startswith(">"):  # 跳过说明性引用行（含 "R1–R25" 这类口径说明）
                continue
            dormant_ids.update(re.findall(r"\bR(\d+)\b", line))
    entity_ids = body_ids | dormant_ids
    if not table_ids or not section_rules:
        errors.append("规则登记表或规则正文解析失败（WORKFLOW_规则库.md）")
    elif table_ids != entity_ids:
        only_table = sorted(table_ids - entity_ids, key=int)
        only_entity = sorted(entity_ids - table_ids, key=int)
        if only_table:
            errors.append(
                f"8.0 登记表有 R{','.join(only_table)} 但正文和休眠区都没有"
                "（id 不回收：要么移回正文，要么移入休眠区，不许只删正文）"
            )
        if only_entity:
            errors.append(
                f"正文/休眠区有 R{','.join(only_entity)} 但 8.0 登记表缺行"
                "（新增/休眠规则必须先补登记表）"
            )

    # 规则引用 lint：主控 / 专项文件 / prompts / steps.yaml / scripts 里出现的 R<id>
    # （含 R-1 这类负号 id）必须都在 8.0 登记表里；允许 R1~R25 区间写法（展开后逐个校验）。
    sec80 = re.search(r"^## 8\.0 .*?(?=^## )", rulebook_text, re.M | re.S)
    rule_ids = set()
    if not sec80:
        errors.append("8.0 规则登记表解析失败（找不到 WORKFLOW_规则库.md 的 ## 8.0 小节）")
    else:
        rule_ids = set(re.findall(r"^\| (R-?\d+) \|", sec80.group(0), re.M))
        if not rule_ids:
            errors.append("8.0 规则登记表解析失败（未识别到任何 R<id> 行）")

    # 路线专属卡点规则单独校验：8.0 必须有登记行，且步骤定义协议段 / 卡点协议卡点表都要有落点引用
    # R-1/R-2 落在步骤定义 §3.4 翻新线协议；R-3 落在 §3.5 迭代线协议
    ROUTE_RULE_PROTOCOL = {
        "R-1": ("步骤定义 §3.4", r"^### 3\.4 .*?(?=^## |^### )"),
        "R-2": ("步骤定义 §3.4", r"^### 3\.4 .*?(?=^## |^### )"),
        "R-3": ("步骤定义 §3.5", r"^### 3\.5 .*?(?=^## |^### )"),
    }
    for rid in ("R-1", "R-2", "R-3"):
        if rid not in rule_ids:
            errors.append(f"8.0 登记表缺少路线专属规则 {rid} 行（id 不回收，路线卡点同样要登记）")
            continue
        proto_label, proto_pat = ROUTE_RULE_PROTOCOL[rid]
        for label, sec_pat, text in (
            (proto_label, proto_pat, stepdef_text),
            ("卡点协议 人工卡点表", r"^## 一、.*?(?=^## 二、|^### )", gates_text),
        ):
            sec = re.search(sec_pat, text, re.M | re.S)
            if not sec:
                errors.append(f"{label} 章节解析失败")
            elif rid not in sec.group(0):
                errors.append(f"{label} 未引用路线卡点 {rid}（8.0 登记后必须在协议/卡点章节有落点）")

    if rule_ids:
        text_cache = {
            ROOT_MARKER: main_text,
            STEPDEF_FILE: stepdef_text,
            RULEBOOK_FILE: rulebook_text,
            GATE_FILE: gates_text,
            EXEC_FILE: exec_text,
        }
        probe_files = [
            root / ROOT_MARKER, root / STEPDEF_FILE, root / RULEBOOK_FILE,
            root / GATE_FILE, root / EXEC_FILE, root / "workflow" / "steps.yaml",
        ]
        probe_files += sorted((root / "prompts").glob("*.md"))
        probe_files += sorted((root / "scripts").glob("*.py"))
        for f in probe_files:
            if not f.exists():
                continue
            text = text_cache.get(f.name)
            if text is None:
                text = f.read_text(encoding="utf-8", errors="ignore")
            refs = {"R" + m.group(1) for m in RULE_REF_RE.finditer(text)}
            for m in RULE_RANGE_RE.finditer(text):
                a, b = int(m.group(1)), int(m.group(2))
                if 0 < a <= b and b - a <= 1000:
                    refs.update(f"R{i}" for i in range(a, b + 1))
            unknown = sorted(r for r in refs if r not in rule_ids)
            if unknown:
                try:
                    rel = f.relative_to(root)
                except ValueError:
                    rel = f
                errors.append(
                    f"{rel} 引用了 8.0 未登记的规则 {', '.join(unknown)}"
                    "（新增规则必须先补登记表再引用）"
                )

    # P1-2：规则区间上限必须等于现行最大规则号，防止「R1~R21 原样生效」这类过期口径
    max_rule = max((int(r[1:]) for r in rule_ids if re.fullmatch(r"R\d+", r)), default=0)
    range_files = list(probe_files if rule_ids else []) + [
        root / "WORKFLOW_翻新线设计.md",
        root / "projects" / TEMPLATE_NAME / "_项目状态.md",
    ]
    for f in range_files:
        if not f.exists():
            continue
        text = text_cache.get(f.name)
        if text is None:
            text = f.read_text(encoding="utf-8", errors="ignore")
        for m in RULE_RANGE_STRICT_RE.finditer(text):
            upper = int(m.group(2))
            if max_rule and upper != max_rule:
                try:
                    rel = f.relative_to(root)
                except ValueError:
                    rel = f
                errors.append(
                    f"{rel} 规则区间 {m.group(0)} 已过期（当前应为 R1~R{max_rule}，以 8.0 登记表为准）"
                )

    # P1-1：规则副本一致性（4 个载体必须是同一套「入口 + 4 条底线 + 口令」）
    for rel in RULE_CARRIERS:
        carrier = root / rel
        if not carrier.exists():
            errors.append(f"规则副本缺失：{rel}（4 个载体必须同步，正文以 AGENTS.md 为准）")
            continue
        text = carrier.read_text(encoding="utf-8", errors="ignore")
        missing = [t for t in RULE_CARRIER_REQUIRED if t not in text]
        stale = [t for t in RULE_CARRIER_STALE if t in text]
        if missing:
            errors.append(f"{rel} 规则副本缺关键词：{'、'.join(missing)}（与 AGENTS.md 不同步）")
        if stale:
            errors.append(
                f"{rel} 规则副本仍引用旧版章节：{'、'.join(stale)}"
                "（已废除，改指 WORKFLOW_步骤定义/规则库/卡点协议/执行约定）"
            )

    # 主控「总执行顺序」流程图必须覆盖全部步骤 id（防止步骤表改了流程图没改）
    sec0 = re.search(r"^## 总执行顺序.*?(?=^## )", main_text, re.M | re.S)
    if not sec0:
        errors.append("总执行顺序流程图解析失败（找不到主控「## 总执行顺序」章节）")
    else:
        s0 = sec0.group(0)
        for sid in sorted(id_set | design_ids):
            if not re.search(r"(?<![\w.])" + re.escape(sid) + r"(?![\w.])", s0):
                errors.append(f"总执行顺序流程图缺少步骤 {sid}（步骤定义表与流程图须同步）")

    # 并发闸门脚本兜底：多个进行中项目时，每个的看板当前步骤必须明确
    queue_file = root / QUEUE_FILE
    if queue_file.exists():
        queue_text = queue_file.read_text(encoding="utf-8")
        active_projects = []
        for line in queue_text.splitlines():
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if len(cells) != 9:
                continue
            name = cells[0].strip()
            state = cells[4].strip()
            if not name or name == "项目名" or set(name) <= set("-: "):
                continue
            if state.startswith("进行中"):
                active_projects.append(name)
        if len(active_projects) > 1:
            for pname in active_projects:
                pdir = root / "projects" / pname
                if pdir.exists():
                    b = _read_board(pdir)
                    if not b["stage"] or "未开始" in b["stage"]:
                        errors.append(f"并发项目 {pname}: 看板「当前阶段」为空或「未开始」，并发必须明确当前步骤")

    board_text = (root / "projects" / TEMPLATE_NAME / "_项目状态.md").read_text(encoding="utf-8")
    gate_count = sum(len(s.get("artifacts") or []) for s in steps)
    for sid in ids:
        if f"| {sid} |" not in board_text:
            errors.append(f"{sid}: 看板模板缺少该步骤行")
        if f"| {sid} |" not in stepdef_text:
            errors.append(f"{sid}: WORKFLOW_步骤定义.md 步骤表缺少该步骤行")

    if errors:
        print(f"🔴 steps.yaml 一致性校验失败（{len(errors)} 项）：")
        for e in errors:
            print(f"   - {e}")
        sys.exit(1)

    total_steps = len(id_set | design_ids)
    print(
        f"🟢 steps.yaml 一致：{total_steps} 个步骤 / {len(rule_ids)} 条规则 · {gate_count} 项门禁产物 · "
        "提示词/看板模板/步骤定义/规则库/卡点协议/流程图/规则引用全部对上"
    )


# ---------- 子命令 ----------

def cmd_init(args):
    root = find_root()
    tpl = root / "projects" / TEMPLATE_NAME
    dst = root / "projects" / args.name
    if dst.exists():
        print(f"❌ 项目已存在：{dst}")
        sys.exit(1)
    shutil.copytree(tpl, dst)

    desc = args.desc or ""
    if args.desc_file:
        desc = Path(args.desc_file).read_text(encoding="utf-8")
    if desc:
        (dst / "00_原始项目描述.md").write_text(f"# 原始项目描述 · {args.name}\n\n{desc}\n", encoding="utf-8")

    # 更新看板基本信息
    board = dst / "_项目状态.md"
    text = board.read_text(encoding="utf-8")
    text = text.replace("项目名：<项目名>", f"项目名：{args.name}")
    text = text.replace("创建日期：<YYYY-MM-DD>", f"创建日期：{datetime.date.today().isoformat()}")
    # Q6：按路线裁掉用不到的 F*/I* 死行（模板本身保留全部行供 wf steps --check 校验）
    route = (getattr(args, "route", None) or "生产").strip()
    route_label = {"production": "生产", "生产": "生产", "refurb": "翻新", "翻新": "翻新",
                   "iterate": "迭代", "迭代": "迭代"}.get(route, route)
    kept = []
    for line in text.splitlines():
        m = re.match(r"\|\s*([FI]\d+)\s*\|", line)
        if m:
            sid = m.group(1)
            if sid.startswith("F") and route_label != "翻新":
                continue
            if sid.startswith("I") and route_label != "迭代":
                continue
        kept.append(line)
    text = "\n".join(kept) + "\n"
    if route_label != "生产":
        text = re.sub(r"\*\*路线\*\*：.*", f"**路线**：{route_label}", text, count=1)
    board.write_text(text, encoding="utf-8")

    print(f"✅ 项目已创建：{dst}")
    print(f"   下一步：把原始描述发给 AI，或直接运行 wf prompt 1 获取第 1 步提示词")


def cmd_list(_args):
    root = find_root()
    for p in sorted((root / "projects").iterdir()):
        if p.is_dir() and p.name != TEMPLATE_NAME:
            board = p / "_项目状态.md"
            stage = ""
            if board.exists():
                m = re.search(r"当前阶段：\*\*(.+?)\*\*", board.read_text(encoding="utf-8"))
                stage = m.group(1) if m else ""
            print(f"  📁 {p.name}  —  {stage}")


def cmd_status(args):
    root = find_root()
    board = project_dir(root, args.name) / "_项目状态.md"
    print(board.read_text(encoding="utf-8"))


def cmd_next(args):
    root = find_root()
    board = project_dir(root, args.name) / "_项目状态.md"
    text = board.read_text(encoding="utf-8")
    m = re.search(r"当前阶段：\*\*(.+?)\*\*", text)
    stage = m.group(1) if m else "未知"
    print(f"当前阶段：{stage}\n")

    m2 = re.search(r"第\s*([\d.]+[AB]?)\s*步", stage)
    if m2:
        step = m2.group(1)
        prompt = step_to_prompt(root, step)
        print(f"应使用的提示词模板：{prompt.relative_to(root)}")
        print("=" * 50)
        print(prompt.read_text(encoding="utf-8"))

    # 提示卡点
    block = re.search(r"## 当前卡点（需要用户做什么）\n\n(.*?)\n\n## ", text, re.DOTALL)
    if block and "无" not in block.group(1).strip()[:4]:
        print("=" * 50)
        print("⚠️ 当前卡点：")
        print(block.group(1).strip())


def cmd_prompt(args):
    root = find_root()
    prompt = step_to_prompt(root, args.step)
    print(prompt.read_text(encoding="utf-8"))


def _sop_step_excerpt(root: Path, sid: str) -> str:
    """从 WORKFLOW_SOP.md 抽「本步」原文：优先 ### 标题含 step<id>，否则取表格行（翻新/迭代/设计模块）。"""
    sop = root / "WORKFLOW_SOP.md"
    if not sop.exists():
        return ""
    text = sop.read_text(encoding="utf-8")
    pat = re.compile(r"step\s*" + re.escape(sid) + r"(?![\w.])")
    heads = list(re.finditer(r"(?m)^### .*$", text))
    for i, m in enumerate(heads):
        if pat.search(m.group(0)):
            start = m.start()
            rest = text[m.end():]
            nxt = re.search(r"(?m)^#{2,3} ", rest)
            end = m.end() + nxt.start() if nxt else len(text)
            return text[start:end].strip()
    # 表格行兜底：| **F0 迁入建档** | ... / | I0 增量建档 | ... / | 0.1 | ...
    rows = []
    for l in text.splitlines():
        if not l.strip().startswith("|"):
            continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if not cells:
            continue
        first = cells[0].replace("*", "").strip()
        if first == sid or re.match(r"^" + re.escape(sid) + r"[\s·（(]", first):
            rows.append(l.strip())
    if rows:
        return "\n".join(rows)
    return ""


def cmd_step(args):
    """单步卡：只输出「本步规则原文 + 提示词路径 + 必交产物 + 回退」，
    避免每步都整份读 55KB 的 SOP 和整份提示词。"""
    root = find_root()
    sid = str(args.id).strip()
    sid_u = sid.upper()
    entry, kind = None, ""
    for s in _load_steps(root):
        if str(s["id"]).upper() == sid_u:
            entry, kind = s, "step"
            break
    if entry is None:
        for d in _design_module(root):
            if str(d.get("id", "")).upper() == sid_u:
                entry, kind = d, "design"
                break
    if entry is None:
        print(f"❌ steps.yaml 未登记步骤 {sid}（先用 `wf steps` 看已登记步骤）")
        sys.exit(1)

    owner = entry.get("owner")
    print(f"【第 {sid} 步 · {entry.get('name', '')}】" + (f" owner={owner}" if owner else ""))
    prompt = entry.get("prompt")
    if prompt:
        print(f"提示词：prompts/{prompt}（全文用 `wf prompt {sid}`；只读本步，不整段回灌历史）")
    else:
        print("提示词：无（按下方 SOP 原文用脚本/命令执行）")
    if entry.get("input_card"):
        print(f"输入卡：{entry['input_card']}")
    arts = entry.get("artifacts") or []
    if arts:
        print("必交产物：")
        for a in arts:
            extra = ""
            if a.get("keywords"):
                extra += "  keywords=" + "/".join(str(k) for k in a["keywords"])
            if a.get("requires_frontend"):
                extra += "  [仅前端项目]"
            if a.get("optional"):
                extra += "  [可选]"
            print(f"  - {a.get('path')} — {a.get('label', '')}{extra}")
    if entry.get("fallback"):
        print("回退步骤：" + "、".join(str(x) for x in entry["fallback"]))
    print("单步循环：读状态/看板 → 只带本步输入(≤3 份) → 套模板 → 动手 → 落盘 → 过闸 → 回写看板 + run_log")
    excerpt = _sop_step_excerpt(root, sid)
    if excerpt:
        print("\n—— WORKFLOW_SOP.md 本步原文 ——")
        print(excerpt)
    else:
        print(f"\n（SOP 未找到 step {sid} 小节，请查 WORKFLOW_SOP.md §2/§3/§4）")


def _stages(root: Path) -> list:
    return _load_config(root).get("stages") or []


def cmd_stages(_args):
    root = find_root()
    stages = _stages(root)
    if not stages:
        print("❌ steps.yaml 未登记 stages（16 阶段映射）")
        sys.exit(1)
    print("人按 16 阶段推进，机器按 31 子步校验：\n")
    for st in stages:
        print(f"  {int(st['id']):>2}. {st['name']:<16} ← 子步 {' + '.join(str(x) for x in st.get('steps', []))}")
    print(f"\n共 {len(stages)} 个阶段 · 单阶段详情：wf stage <编号>")


def cmd_stage(args):
    root = find_root()
    stages = _stages(root)
    for st in stages:
        if str(st["id"]) == str(args.id):
            print(f"【阶段 {st['id']} · {st['name']}】子步：{' + '.join(str(x) for x in st.get('steps', []))}")
            for sid in st.get("steps", []):
                print(f"\n--- 子步 {sid} ---")
                cmd_step(argparse.Namespace(id=str(sid)))
            return
    print(f"❌ 未找到阶段 {args.id}（wf stages 查看全部）")
    sys.exit(1)


def _gate_reg_path(pdir: Path) -> Path:
    return pdir / "_闸门登记.json"


def _gate_load(pdir: Path) -> dict:
    p = _gate_reg_path(pdir)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _append_run_log(root: Path, project: str, step: str, action: str, product: str = "-",
                    gate: str = "-", exit_code: str = "-", minutes: str = "-",
                    result: str = "通过", note: str = "-"):
    """按 12 列固定格式追加 projects/_生产运行日志.md（与 scripts/run_log.py 同口径）。"""
    log = root / "projects" / "_生产运行日志.md"
    header = ("# 生产运行日志\n\n> 每推进一步追加一行；**没有日志行的推进视为没发生**（`WORKFLOW_项目队列.md` 产能规则）。\n"
              "> 表头固定 12 列，追加写、不改旧行；要纠正错误就新写一行并在「备注」里写\"更正第 N 行\"。\n"
              "> 档位：1=串行 1｜2=双工位（1 运行+1 生成）｜3=三工位（1 运行+2 生成）\n\n"
              "| 时间 | 档位 | 工位 | 项目 | 步骤 | 动作 | 产物 | 闸门 | 退出码 | 耗时(分) | 结果 | 备注 |\n"
              "|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    if not log.exists():
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(header, encoding="utf-8")
    tier = "1"
    for line in log.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("|"):
            cs = [c.strip() for c in s.strip("|").split("|")]
            if len(cs) >= 2 and cs[1] in ("1", "2", "3"):
                tier = cs[1]
    cells = [datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), tier, "B", project, str(step), action,
             (product or "-").replace("|", "／"), (gate or "-").replace("|", "／"), str(exit_code),
             str(minutes if minutes is not None else "-"), result,
             (note or "-").replace("|", "／").replace("\n", " ")]
    with log.open("a", encoding="utf-8") as f:
        f.write("| " + " | ".join(cells) + " |\n")


def cmd_gate(args):
    root = find_root()
    pdir = project_dir(root, args.name)
    gates = _load_config(root).get("gates") or {}
    sid = str(args.step)
    if sid not in gates:
        print(f"⚠️ steps.yaml 未登记步骤 {sid} 的机器闸门；仍登记结果，但 wf done 不会把它当闸门步骤")
    reg = _gate_load(pdir)
    reg[sid] = {"result": args.result, "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "note": (args.note or "").replace("\n", " ")}
    _gate_reg_path(pdir).write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    label = str(gates.get(sid, sid))
    icon = "✅" if args.result == "pass" else "🔴"
    print(f"{icon} 闸门登记：{args.name} 第 {sid} 步 = {args.result}（{label}）")
    _append_run_log(root, args.name, sid, "闸门", "-", label, "0" if args.result == "pass" else "1",
                    result="通过" if args.result == "pass" else "报红", note=args.note or "-")
    if args.result != "pass":
        # Q12：闸门报红当场自动写失败日志，避免漏记
        try:
            cmd = [sys.executable, str(root / "scripts" / "log_failure.py"), str(pdir),
                   "--step", sid, "--category", "真实运行报错",
                   "--desc", (args.note or f"机器闸门 {sid} 报红")[:120],
                   "--root-cause", "逻辑错误", "--impact-file", "-", "--repro", f"wf gate {args.name} --step {sid}"]
            subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace")
            print("   └ 已自动追加到项目 _失败日志.md（修完用 --result pass 重登记）")
        except Exception as e:
            print(f"   └ 自动写失败日志失败（请手动 wf log）：{e}")
        sys.exit(1)


def _allowed_step_ids(text: str, ids: list) -> list:
    """按看板「路线」决定启用哪些步骤行：生产=剔除 F*/I*；翻新=F* + 生产；迭代=I* + 生产。"""
    m = re.search(r"\*\*路线\*\*：\s*(.+)", text)
    route = (m.group(1) if m else "生产")
    out = []
    for sid in ids:
        if sid.startswith("F") and "翻新" not in route:
            continue
        if sid.startswith("I") and "迭代" not in route:
            continue
        out.append(sid)
    return out


def cmd_done(args):
    """Q7：一键收口——回写看板步骤行（状态/产物/完成时间/备注）+ 推进当前阶段 + 追加运行日志。"""
    root = find_root()
    pdir = project_dir(root, args.name)
    board = pdir / "_项目状态.md"
    if not board.exists():
        print(f"❌ 看板不存在：{board}")
        sys.exit(1)
    text = board.read_text(encoding="utf-8")
    sid = str(args.step)
    gates = _load_config(root).get("gates") or {}
    gate_note = "-"
    if sid == "5.5" and not args.force:
        ok_iso, msg_iso = _check_review_isolation(pdir)
        if not ok_iso:
            print(f"🔴 5.5 独立评审隔离校验未过：{msg_iso}")
            print("   先跑 `wf review-pack %s`，另起新对话/sub-agent 出报告；或 --force 强制收口。" % args.name)
            sys.exit(1)
    if sid in gates and not args.force:
        reg = _gate_load(pdir)
        if reg.get(sid, {}).get("result") != "pass":
            print(f"🔴 第 {sid} 步有机器闸门（{gates[sid]}），尚未 wf gate {args.name} --step {sid} --result pass。")
            print("   先跑闸门脚本并登记结果；确需跳过加 --force（会在运行日志备注记「未过闸」）。")
            sys.exit(1)
        gate_note = str(gates[sid])
    elif sid in gates and args.force:
        gate_note = f"{gates[sid]}（--force 未登记 pass）"

    lines = text.splitlines()
    sec_start, sec_end = None, None
    for i, l in enumerate(lines):
        if l.startswith("## 步骤进度"):
            sec_start = i
        elif sec_start is not None and l.startswith("## ") and i > sec_start:
            sec_end = i
            break
    if sec_start is None:
        print("❌ 看板找不到「## 步骤进度」章节")
        sys.exit(1)
    if sec_end is None:
        sec_end = len(lines)
    ids, name_map = [], {}
    row_idx = {}
    for i in range(sec_start, sec_end):
        l = lines[i].strip()
        if not l.startswith("|"):
            continue
        cells = [c.strip() for c in l.split("|")[1:-1]]
        if len(cells) < 6 or cells[0] in ("步骤", "---") or set(cells[0]) <= set("-: "):
            continue
        ids.append(cells[0])
        name_map[cells[0]] = cells[1]
        row_idx[cells[0]] = i
    if sid not in row_idx:
        print(f"❌ 看板步骤表里没有步骤 {sid} 的行（当前行：{'、'.join(ids)}）")
        sys.exit(1)
    i = row_idx[sid]
    cells = [c.strip() for c in lines[i].strip().split("|")[1:-1]]
    while len(cells) < 6:
        cells.append("")
    today = datetime.date.today().isoformat()
    product = args.product if args.product else cells[3]
    note = cells[5]
    if args.note:
        note = (note + "；" + args.note) if note else args.note
    cells[2], cells[3], cells[4], cells[5] = "已完成", product, today, note
    lines[i] = "| " + " | ".join(cells) + " |"
    new_text = "\n".join(lines) + ("\n" if text.endswith("\n") else "")

    allowed = _allowed_step_ids(new_text, ids)
    nxt = None
    for s in allowed:
        c = [x.strip() for x in new_text.splitlines()[row_idx[s]].strip().split("|")[1:-1]]
        if len(c) > 2 and c[2] != "已完成":
            nxt = s
            break
    if nxt:
        stage = f"第 {nxt} 步 · {name_map[nxt]}（未开始）" if re.fullmatch(r"\d+(?:\.\d+)?[AB]?", nxt) \
            else f"{nxt} · {name_map[nxt]}（未开始）"
        new_text = re.sub(r"(- 当前阶段：\*\*).*?(\*\*)", lambda m: m.group(1) + stage + m.group(2), new_text, count=1)
        if "已搁置" in new_text.split("总体状态：")[1].split("\n")[0]:
            new_text = re.sub(r"(- 总体状态：).*", r"\1进行中", new_text, count=1)
    else:
        new_text = re.sub(r"(- 当前阶段：\*\*).*?(\*\*)", r"\1项目已交付（已闭环）\2", new_text, count=1)
        new_text = re.sub(r"(- 总体状态：).*", r"\1已交付", new_text, count=1)
    board.write_text(new_text, encoding="utf-8")
    _append_run_log(root, args.name, sid, "完成步骤" if not args.force else "完成步骤（未过闸 --force）",
                    product or "-", gate_note, "0", args.minutes if args.minutes is not None else "-",
                    "已完成", args.note or "-")
    print(f"✅ {args.name} 第 {sid} 步已收口：看板已回写 + 运行日志已追加")
    print(f"   下一步：{('第 ' + nxt + ' 步 · ' + name_map[nxt]) if nxt else '项目已交付（已闭环）'}")


def cmd_pause(args):
    root = find_root()
    pdir = project_dir(root, args.name)
    board = pdir / "_项目状态.md"
    text = board.read_text(encoding="utf-8")
    text = re.sub(r"(- 总体状态：).*", r"\1已搁置", text, count=1)
    block = re.search(r"(## 当前卡点（需要用户做什么）\s*\n(?:>.*\n)*\s*\n?)(.*?)(?=\n## |\Z)", text, re.S)
    body = f"- 已暂停：{args.reason or '未写原因'}（恢复：wf resume {args.name}）"
    if block:
        text = text[:block.start(2)] + body + "\n" + text[block.end(2):]
    board.write_text(text, encoding="utf-8")
    _append_run_log(root, args.name, "-", "暂停", "-", "-", "-", "-", "暂停", args.reason or "-")
    print(f"⏸ {args.name} 已标「已搁置」；跑 wf queue --sync 同步队列")


def cmd_resume(args):
    root = find_root()
    pdir = project_dir(root, args.name)
    board = pdir / "_项目状态.md"
    text = board.read_text(encoding="utf-8")
    text = re.sub(r"(- 总体状态：).*", r"\1进行中", text, count=1)
    text = re.sub(r"(## 当前卡点（需要用户做什么）\s*\n(?:>.*\n)*\s*\n?).*?(?=\n## |\Z)",
                  lambda m: m.group(1) + "- 无\n", text, flags=re.S)
    board.write_text(text, encoding="utf-8")
    _append_run_log(root, args.name, "-", "恢复", "-", "-", "-", "-", "通过", args.note or "-")
    print(f"▶️ {args.name} 已恢复「进行中」；跑 wf queue --sync 同步队列")


def cmd_review_pack(args):
    """Q18：生成 5.5 独立评审输入包——把 reviewer 需要的最小文件集固化到一份文档，
    强制「另起上下文只读本包」的隔离边界。"""
    root = find_root()
    pdir = project_dir(root, args.name)
    out_dir = pdir / "05.5_代码Review"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "评审输入包.md"
    exts = {".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".java", ".go", ".rs", ".sql", ".yml", ".yaml", ".json"}
    skip_dirs = {"node_modules", ".venv", "venv", "dist", "build", "__pycache__", ".git", "target", "coverage"}
    rows = []
    code_dir = pdir / "05_代码"
    if code_dir.exists():
        for f in sorted(code_dir.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in exts:
                continue
            if any(part in skip_dirs for part in f.parts):
                continue
            try:
                n = sum(1 for _ in f.open(encoding="utf-8", errors="ignore"))
            except Exception:
                n = 0
            rows.append((str(f.relative_to(pdir)).replace("\\", "/"), n, f.stat().st_size))

    def pick_lines(path: Path, pat: str, limit: int = 40):
        if not path.exists():
            return []
        outl = []
        for l in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if re.search(pat, l):
                outl.append(l.strip()[:160])
            if len(outl) >= limit:
                break
        return outl

    risk = pick_lines(pdir / "04_任务拆解与开发规范.md", r"风险|关键|🔴|高危")
    p0rows = pick_lines(pdir / "_设计实施映射表.md", r"\bP0\b|✅")
    L = []
    L.append(f"# 第 5.5 步 独立代码 Review 输入包 · {args.name}")
    L.append("")
    L.append("> ⚠️ **隔离声明（使用前必读）**：本包由实施者 5A/5B 之外的流程生成，reviewer **必须在全新对话 / 独立 sub-agent** 中执行，")
    L.append("> 只读本包列出的文件与下方清单；**不得读取 5A/5B 的对话历史，不得把实施者的「已完成/已验证/✅」当证据**。")
    L.append("> 报告落盘到 `05.5_代码Review/代码Review报告.md`，其中「reviewer 上下文」一行必须写 `新对话` 或 `sub-agent`（`wf done --step 5.5` 会校验）。")
    L.append("")
    L.append(f"- 生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}")
    L.append("- 评审模板：`prompts/step05_5_代码独立review.md`（只审不改；唯一允许写操作=改映射表状态与证据列）")
    L.append("- 必交报告：`05.5_代码Review/代码Review报告.md`")
    L.append("- 前置结构检查：`python scripts/design_impl_check.py projects/%s --stage 4`" % args.name)
    L.append("")
    L.append("## 一、评审输入范围（只读这些）")
    L.append("")
    L.append("| 文件 | 行数 | 字节 |")
    L.append("|---|---|---|")
    for rel, n, sz in rows:
        L.append(f"| `{rel}` | {n} | {sz} |")
    if not rows:
        L.append("| （05_代码/ 下暂无代码文件） | 0 | 0 |")
    L.append("")
    L.append("上游依据：`04_任务拆解与开发规范.md`、`02_架构设计/`、`06.5_契约/openapi.json`（若有）")
    L.append("")
    L.append("## 二、高风险/关键变更行（来自 04 任务拆解，命中须走 G5）")
    L.append("")
    L += [f"- {x}" for x in risk] or ["- （未提取到风险行，请 reviewer 手动读 04 的「风险级别」列）"]
    L.append("")
    L.append("## 三、映射表 P0 / ✅ 行（逐行核实是否名副其实）")
    L.append("")
    L += [f"- {x}" for x in p0rows] or ["- （_设计实施映射表.md 缺失或无 P0/✅ 行）"]
    L.append("")
    L.append("## 四、交付自检（报告必须逐项回答）")
    L.append("")
    for x in ("reviewer 上下文 = 新对话 / sub-agent（声明未参与 5A/5B 编写）",
              "三层审查（需求正确性 / 系统一致性 / 回归）各有文件:行号或可复现命令",
              "映射表 P0 行抽查结果 + 降级行（逐行列）",
              "测试有效性（G6）：断言是否打真实业务字段/状态，假绿用例列出台账",
              "风险变更确认清单（命中关键/高项时）含 approved_commit"):
        L.append(f"- [ ] {x}")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"✅ 已生成独立评审输入包：{out}")
    print(f"   代码文件 {len(rows)} 个 / 风险行 {len(risk)} 条 / 映射行 {len(p0rows)} 条")
    print("   下一步：另开新对话或独立 sub-agent，只读此包 + prompts/step05_5_代码独立review.md")


def _check_review_isolation(pdir: Path):
    """Q18：5.5 收口前校验评审报告声明的 reviewer 上下文是独立的。返回 (ok, msg)。"""
    rep = pdir / "05.5_代码Review" / "代码Review报告.md"
    if not rep.exists():
        return False, "缺少 05.5_代码Review/代码Review报告.md"
    text = rep.read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"reviewer\s*上下文[:：]?\s*(新对话|新会话|独立上下文|sub-agent)", text):
        return False, "报告未声明 reviewer 上下文为 新对话 / sub-agent（独立评审隔离）"
    if re.search(r"reviewer\s*上下文[:：]?\s*(原上下文|同一上下文|自审)", text):
        return False, "报告声明为原上下文/自审 —— 5.5 作废，必须另起 reviewer 重审"
    return True, "ok"


def cmd_advance(args):
    root = find_root()
    board = project_dir(root, args.name) / "_项目状态.md"
    text = board.read_text(encoding="utf-8")
    text = re.sub(r"- 当前阶段：\*\*.+?\*\*", f"- 当前阶段：**{args.stage}**", text)
    board.write_text(text, encoding="utf-8")
    print(f"✅ 看板已更新：当前阶段 = {args.stage}")


def cmd_doctor(args):
    """一键体检：三检一致 + git 工作区干净 + 失败日志审计。全绿退出 0，否则 1。"""
    root = find_root()
    allow_dirty = bool(getattr(args, "allow_dirty", False))
    rows = []

    def run(label, cmd):
        p = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        out = (p.stdout or "").strip() or (p.stderr or "").strip()
        tail = out.splitlines()[-1] if out else ""
        ok = p.returncode == 0
        rows.append((label, ok, tail))
        return ok

    cli_path = str(root / "workflow_cli" / "cli.py")
    run("steps 一致性", [sys.executable, cli_path, "steps", "--check"])
    run("队列/看板一致", [sys.executable, cli_path, "queue", "--check"])
    run("SOP 视图同步", [sys.executable, str(root / "scripts" / "sop_view.py"), "--check"])

    # git 工作区：忽略嵌套子仓库（projects/<x>/ 自带 .git 的目录是独立项目仓库）
    dirty = []
    try:
        g = subprocess.run(["git", "status", "--porcelain"], cwd=str(root), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        for l in (g.stdout or "").splitlines():
            if not l.strip():
                continue
            rel = l[3:].strip().strip('"')
            parts = rel.replace("\\", "/").split("/")
            if len(parts) >= 2 and parts[0] == "projects" and (root / "projects" / parts[1] / ".git").exists():
                continue
            dirty.append(l)
    except Exception as e:  # git 不可用时只告警
        rows.append(("git 工作区", True, f"跳过（git 不可用：{e}）"))
    else:
        if allow_dirty:
            rows.append(("git 工作区", True, "进行中自动迭代（允许未提交改动）"))
        else:
            rows.append(("git 工作区", not dirty,
                         "干净" if not dirty else f"{len(dirty)} 项未提交/未跟踪（{dirty[0][:60]}）"))

    # 失败日志审计（信息项，不参与红绿）
    logs = sorted((root / "projects").glob("*/_失败日志.md"))
    total = 0
    cause = {}
    for p in logs:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not re.match(r"^\|\s*\d{4}-\d{2}-\d{2}", line):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            total += 1
            if len(cells) > 7:
                c = cells[7] or "其他"
                cause[c] = cause.get(c, 0) + 1
    top = "、".join(f"{k}×{v}" for k, v in sorted(cause.items(), key=lambda kv: -kv[1])[:3])
    rows.append(("失败日志审计", True, f"{len(logs)} 份项目日志 / 共 {total} 条返工"
                                      + (f"；根因 Top3：{top}" if top else "")))

    # Q3 停滞感知 + Q4 留痕检查（信息项：黄灯提示，不破全绿）
    try:
        _path, _lines, qrows = _queue_rows(root)
        log_file = root / "projects" / "_生产运行日志.md"
        log_text = log_file.read_text(encoding="utf-8", errors="ignore") if log_file.exists() else ""
        log_dates = re.findall(r"^\|\s*(\d{4}-\d{2}-\d{2})", log_text, re.M)
        log_last = max(log_dates) if log_dates else ""
        today = datetime.date.today()
        active = [(c[0].strip().strip("`"), c[4].strip()) for _, c in qrows if c[4].strip().startswith("进行中")]
        stale, gaps = [], []
        for nm, _st in active:
            bd = root / "projects" / nm / "_项目状态.md"
            if not bd.exists():
                continue
            bt = bd.read_text(encoding="utf-8", errors="ignore")
            done_dates = []
            for l in bt.splitlines():
                if l.strip().startswith("|"):
                    cs = [x.strip() for x in l.strip().strip("|").split("|")]
                    if len(cs) >= 5 and "已完成" in cs[2]:
                        d = re.search(r"\d{4}-\d{2}-\d{2}", cs[4])
                        if d:
                            done_dates.append(d.group(0))
            last = max(done_dates) if done_dates else datetime.date.fromtimestamp(bd.stat().st_mtime).isoformat()
            days = (today - datetime.date.fromisoformat(last)).days
            if days >= 3:
                stale.append(f"{nm} 已停 {days} 天（最后推进 {last}）")
            if last > (log_last or ""):
                gaps.append(f"{nm} 看板推进到 {last}，运行日志最新只到 {log_last or '无'}")
        rows.append(("停滞感知", True, ("⚠️ " + "；".join(stale)) if stale else
                     ("进行中项目均在 3 天内有推进" if active else "无进行中项目")))
        rows.append(("运行日志留痕", not gaps,
                     "有推进无日志行：" + "；".join(gaps) if gaps else f"运行日志最新 {log_last or '无'}（无缺失）"))
    except Exception as e:
        rows.append(("停滞感知", True, f"跳过（{e}）"))

    # Q19 文档口径单源校验：README 里的步骤数 / 脚本数必须与实况一致
    try:
        readme = (root / "README.md").read_text(encoding="utf-8")
        actual_steps = len(_load_steps(root)) + len(_design_module(root))
        actual_scripts = len(list((root / "scripts").glob("*.py")))
        m_s = re.search(r"(\d+)\s*个步骤 id", readme)
        m_c = re.search(r"(\d+)\s*个脚本", readme)
        bad = []
        if m_s and int(m_s.group(1)) != actual_steps:
            bad.append(f"README 写 {m_s.group(1)} 个步骤 ≠ 实际 {actual_steps}")
        if m_c and int(m_c.group(1)) != actual_scripts:
            bad.append(f"README 写 {m_c.group(1)} 个脚本 ≠ 实际 {actual_scripts}")
        rows.append(("文档数字口径", not bad, "；".join(bad) if bad else
                     f"步骤 {actual_steps} / 脚本 {actual_scripts} 与 README 一致"))
    except Exception as e:
        rows.append(("文档数字口径", True, f"跳过（{e}）"))

    # Q17 选题命中台账 + Q21 一页流程地图
    try:
        led = root / "WORKFLOW_选题命中台账.md"
        mapf = root / "WORKFLOW_一页流程地图.md"
        miss_led = []
        need = [d.name for d in (root / "projects").iterdir()
                if d.is_dir() and not d.name.startswith("_")
                and ((d / "10_交付" / "简历项目描述.md").exists() or (d / "10_交付" / "面试问答库.md").exists())]
        lt = led.read_text(encoding="utf-8", errors="ignore") if led.exists() else ""
        if not led.exists():
            miss_led.append("缺 WORKFLOW_选题命中台账.md（跑 scripts/hit_ledger.py sync）")
        else:
            for nm in need:
                if f"| {nm} |" not in lt:
                    miss_led.append(nm)
        ok_led = not miss_led
        extra = "" if mapf.exists() else "；缺 WORKFLOW_一页流程地图.md"
        rows.append(("选题命中台账", ok_led,
                     ("未覆盖项目：" + "、".join(miss_led) if miss_led else f"已覆盖 {len(need)} 个有简历/问答库的项目") + extra))
    except Exception as e:
        rows.append(("选题命中台账", True, f"跳过（{e}）"))

    print("🩺 workflow doctor")
    reds = 0
    for label, ok, tail in rows:
        print(f"  {'✅' if ok else '🔴'} {label} — {tail}")
        if not ok:
            reds += 1
    if reds:
        print(f"🔴 体检发现 {reds} 项异常")
        print("💡 反思提示：跑 `py -3.11 workflow_cli\\cli.py reflect` 看新增失败反思卡；红灯本身请先修或先回滚")
        sys.exit(1)
    print("🟢 体检全绿")


ITER_LOG = "WORKFLOW_自动迭代日志.md"


def _iter_state_path(root: Path) -> Path:
    return root / ".git" / "workflow_iter_state.json"


def _git(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _untracked(root: Path) -> set:
    p = _git(root, "ls-files", "--others", "--exclude-standard")
    return {l.strip() for l in (p.stdout or "").splitlines() if l.strip()}


def _check_green(root: Path, allow_dirty: bool = False):
    """wf doctor（+ pytest）全绿？返回 (ok, 说明)。"""
    cli_path = str(root / "workflow_cli" / "cli.py")
    dcmd = [sys.executable, cli_path, "doctor"] + (["--allow-dirty"] if allow_dirty else [])
    d = subprocess.run(dcmd, cwd=str(root), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if d.returncode != 0:
        tail = ((d.stdout or "") + (d.stderr or "")).strip().splitlines()
        return False, "wf doctor 未通过：" + (tail[-1] if tail else "")
    t = subprocess.run([sys.executable, "-m", "pytest", "scripts/tests", "-q"], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if t.returncode != 0:
        tail = ((t.stdout or "") + (t.stderr or "")).strip().splitlines()
        return False, "pytest 未通过：" + (tail[-1] if tail else "")
    lines = [l for l in (t.stdout or "").splitlines() if l.strip()]
    return True, lines[-1] if lines else "pytest 通过"


def _append_iter_log(root: Path, row: str):
    p = root / ITER_LOG
    if not p.exists():
        p.write_text(
            "# WORKFLOW 自动迭代日志\n\n"
            "> 每次自动迭代（`wf iterate start → finish/abort`）自动追加一行，只追加不改旧行。\n"
            "> 人类可读口径：改了什么 / 为什么（证据）/ 涉及文件 / 校验结果 / commit / 回滚命令。\n"
            "> 查记录：`wf history` 或直接看本文件；单条详情看对应 git commit（`git show <commit>`）。\n\n"
            "| # | 时间 | 改了什么 | 为什么（证据） | 涉及文件 | 校验 | commit | 回滚命令 |\n"
            "|---|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    txt = p.read_text(encoding="utf-8")
    if not txt.endswith("\n"):
        txt += "\n"
    p.write_text(txt + row + "\n", encoding="utf-8")


def _rollback(root: Path, base: str, base_untracked: list) -> list:
    """回滚到 base：丢弃已跟踪改动 + 删除迭代期间新建的未跟踪文件。返回删掉的文件。"""
    _git(root, "reset", "--hard", base)
    removed = []
    for f in sorted(_untracked(root) - set(base_untracked)):
        p = root / f
        try:
            if p.is_file() or p.is_symlink():
                p.unlink()
                removed.append(f)
        except OSError:
            pass
    return removed


def _retro_write(root: Path, filename: str) -> Path:
    """把 wf retro 的报告写到 docs/自动迭代/<filename>（queue --sync 检测到闭环时自动调用）。"""
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        # 复用 retro 的生成逻辑：临时开关 write 关掉，自己写文件
        ns = argparse.Namespace(write=False)
        cmd_retro(ns)
    text = buf.getvalue().split("\n📝 已落盘")[0].strip() + "\n"
    d = root / AUTO_DIR
    d.mkdir(parents=True, exist_ok=True)
    f = d / filename
    f.write_text(text, encoding="utf-8")
    print(f"📝 已自动生成复盘：{f.relative_to(root)}")
    return f


def cmd_retro(args):
    """自迭代复盘：汇总失败日志根因 + 未结 backlog + 规则体检台账 → 改进提案（--write 落盘）。"""
    root = find_root()
    now = datetime.datetime.now()
    logs = sorted((root / "projects").glob("*/_失败日志.md"))
    total, recent, causes, steps = 0, 0, {}, {}
    for p in logs:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^\|\s*(\d{4}-\d{2}-\d{2})", line)
            if not m:
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            total += 1
            if len(cells) > 7:
                c = cells[7] or "其他"
                causes[c] = causes.get(c, 0) + 1
            if len(cells) > 1:
                s = cells[1] or "?"
                steps[s] = steps.get(s, 0) + 1
            try:
                if (now - datetime.datetime.strptime(m.group(1), "%Y-%m-%d")).days <= 30:
                    recent += 1
            except ValueError:
                pass
    back = root / "WORKFLOW_改进建议.md"
    open_ids = []
    if back.exists():
        open_ids = re.findall(r"^\|\s*\*{0,2}(\d+)\*{0,2}\s*\|", back.read_text(encoding="utf-8"), re.M)
    ledger_line = ""
    lp = root / "WORKFLOW_规则体检台账.md"
    if lp.exists():
        nz = [l.strip() for l in lp.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
        ledger_line = nz[-1][:160] if nz else ""
    top_c = sorted(causes.items(), key=lambda kv: -kv[1])
    top_s = sorted(steps.items(), key=lambda kv: -kv[1])
    hint = {
        "逻辑错误": "给高频步骤补机器闸门/回归用例（step_gate_check / p0_cases）",
        "环境/配置": "补 env_preflight 预检项（依赖/端口/编码/行尾）",
        "沉默的缺失": "补产物存在性 + keywords/forbid 门禁",
        "上下文遗忘": "把易忘约束写进本步提示词开头或 steps.yaml 强制字段",
        "跨文件不一致": "补契约/映射表双向校验",
        "安全问题": "补 security_scan_secrets / 依赖 CVE 扫描",
        "幻觉依赖/版本": "补 dependency_checker 门禁",
        "需求理解偏差": "补输入卡 sources 绑定 + 基线指标对照",
    }
    out = [f"# WORKFLOW 自迭代复盘（wf retro）", "", f"生成时间：{now:%Y-%m-%d %H:%M}", "",
           f"## 1. 失败日志证据（{len(logs)} 份 / {total} 条，近 30 天 {recent} 条）", ""]
    if top_c:
        out.append("根因 Top：" + "、".join(f"{k}×{v}" for k, v in top_c[:5]))
        out.append("")
        out.append("步骤 Top：" + "、".join(f"{k}×{v}" for k, v in top_s[:5]))
    else:
        out.append("（无失败日志记录）")
    out += ["", "## 2. 自动生成的改进提案（按根因 Top 排序）", ""]
    n = 0
    for k, v in top_c[:3]:
        n += 1
        out.append(f"{n}. 【{k}×{v}】{hint.get(k, '复盘该根因，补对应门禁或提示词')}")
    out += ["", f"## 3. 未结 backlog（{len(open_ids)} 条）：" + ("、".join("#" + i for i in open_ids) if open_ids else "无"),
            "", f"## 4. 规则体检台账最近一条", "", ledger_line or "（空）", "",
            "## 5. 落地方式", "",
            "- `wf iterate start --reason \"...\" --evidence \"...\"` → 改文件 → `wf iterate finish --summary \"...\"`",
            "- finish 自动跑 `wf doctor` + `pytest`：全绿自动 commit（`auto-iter:` 前缀）并写入 `WORKFLOW_自动迭代日志.md`；不绿自动回滚并记日志。",
            "- 查记录：`wf history`"]
    text = "\n".join(out)
    print(text)
    if getattr(args, "write", False):
        d = root / "docs" / "自动迭代"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"retro_{now:%Y%m%d_%H%M}.md"
        f.write_text(text + "\n", encoding="utf-8")
        print(f"\n📝 已落盘：{f.relative_to(root)}")


def _iter_changed_files(root: Path) -> list:
    """本次迭代改动的文件（-c core.quotepath=false 保证中文路径不转义；忽略嵌套项目仓库）。"""
    p = subprocess.run(["git", "-c", "core.quotepath=false", "status", "--porcelain"], cwd=str(root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = []
    for l in (p.stdout or "").splitlines():
        if not l.strip():
            continue
        rel = l[3:].strip().strip('"')
        parts = rel.replace("\\", "/").split("/")
        if len(parts) >= 2 and parts[0] == "projects" and (root / "projects" / parts[1] / ".git").exists():
            continue
        out.append(rel)
    return out


def _recent_duplicate_iter(root: Path, summary: str):
    """24h 内已有相同 summary 的自动迭代记录？返回该记录 id 或 None。"""
    p = root / ITER_LOG
    if not p.exists():
        return None
    now = datetime.datetime.now()
    for l in p.read_text(encoding="utf-8").splitlines():
        if not l.startswith("| IT-"):
            continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[2].strip() != summary.strip():
            continue
        try:
            t = datetime.datetime.strptime(cells[1].strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if abs((now - t).total_seconds()) <= 24 * 3600:
            return cells[0]
    return None


def cmd_iterate(args):
    """自动迭代闭环：start（基线须全绿）→ 改文件 → finish（全绿自动提交+记日志；不绿自动回滚）/ abort。"""
    root = find_root()
    st_path = _iter_state_path(root)
    action = args.action
    cli_path = str(root / "workflow_cli" / "cli.py")
    if action == "start":
        if st_path.exists():
            print("❌ 已有未收尾的自动迭代，先 `wf iterate finish --summary ...` 或 `wf iterate abort`")
            sys.exit(1)
        ok, msg = _check_green(root)
        if not ok:
            print("❌ 基线不绿，拒绝开始自动迭代：" + msg)
            sys.exit(1)
        base = _git(root, "rev-parse", "HEAD").stdout.strip()
        state = {
            "id": datetime.datetime.now().strftime("IT-%Y%m%d-%H%M%S"),
            "started": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "base": base,
            "untracked": sorted(_untracked(root)),
            "reason": args.reason,
            "evidence": args.evidence or "",
            "rule": args.rule or "",
        }
        st_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"🟢 自动迭代已开始 {state['id']}（基线 {base[:7]}，doctor+pytest 全绿）")
        print("   现在去改文件；改完运行：wf iterate finish --summary \"改了什么\"")
        print("   放弃改动用：wf iterate abort")
        return
    if not st_path.exists():
        print("❌ 没有进行中的自动迭代（先 `wf iterate start --reason ...`）")
        sys.exit(1)
    state = json.loads(st_path.read_text(encoding="utf-8"))
    it_id, base = state["id"], state["base"]
    why = f"{state['reason']}（证据：{state['evidence'] or '—'}{'；规则 ' + state['rule'] if state.get('rule') else ''}）"
    now_s = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if action == "abort":
        removed = _rollback(root, base, state.get("untracked") or [])
        row = f"| {it_id} | {now_s} | （手动中止） | {why} | 删除 {len(removed)} 个新建文件 | 🟡 已回滚 | — | 回到 `{base[:7]}` |"
        _append_iter_log(root, row)
        _git(root, "add", ITER_LOG)
        _git(root, "commit", "-q", "-m", f"chore(iter-log): 记录 {it_id}（手动中止）")
        st_path.unlink()
        print(f"🟡 自动迭代 {it_id} 已中止并回滚到 {base[:7]}（已记日志）")
        return
    # finish
    summary = args.summary.strip()
    changed = _iter_changed_files(root)
    # L1/L2 自动落地；L3（SOP 底线/卡点/判据松绑）默认拦截，需人工 --l3-ok
    l3_hits = [c for c in changed if c.replace("\\", "/") in L3_PATHS]
    if l3_hits and not getattr(args, "l3_ok", False):
        removed = _rollback(root, base, state.get("untracked") or [])
        row = f"| {it_id} | {now_s} | {summary}（L3 拦截，未落地） | {why} | {', '.join(l3_hits)} | 🔴 涉及 L3 高风险文件，只提案不自动改（人工确认后加 --l3-ok） | — | 已自动回滚到 `{base[:7]}` |"
        _append_iter_log(root, row)
        _git(root, "add", ITER_LOG)
        _git(root, "commit", "-q", "-m", f"chore(iter-log): 记录 {it_id}（L3 拦截）")
        st_path.unlink()
        print(f"🔴 自动迭代 {it_id} 触到 L3 高风险文件：{'、'.join(l3_hits)}，已回滚。按方案只提案不自动改；确需落地请人工确认后加 --l3-ok")
        sys.exit(1)
    # 24h 内同一改法不重复
    dup = _recent_duplicate_iter(root, summary)
    if dup:
        removed = _rollback(root, base, state.get("untracked") or [])
        row = f"| {it_id} | {now_s} | {summary}（24h 重复，跳过） | {why} | — | 🟡 与 {dup} 重复 | — | 已回滚到 `{base[:7]}` |"
        _append_iter_log(root, row)
        _git(root, "add", ITER_LOG)
        _git(root, "commit", "-q", "-m", f"chore(iter-log): 记录 {it_id}（24h 重复跳过）")
        st_path.unlink()
        print(f"🟡 24 小时内已有相同改法（{dup}），本次跳过并回滚")
        sys.exit(1)
    ok, msg = _check_green(root, allow_dirty=True)
    if not ok:
        removed = _rollback(root, base, state.get("untracked") or [])
        row = f"| {it_id} | {now_s} | {summary}（未通过，自动回滚） | {why} | 删除 {len(removed)} 个新建文件 | 🔴 {msg} | — | 已自动回滚到 `{base[:7]}` |"
        _append_iter_log(root, row)
        _set_pending_status(root, state.get("evidence", ""), "已回滚")
        _git(root, "add", ITER_LOG)
        if (root / PENDING_FILE).exists():
            _git(root, "add", PENDING_FILE)
        _git(root, "commit", "-q", "-m", f"chore(iter-log): 记录 {it_id}（校验失败自动回滚）")
        st_path.unlink()
        print(f"🔴 自动迭代 {it_id} 校验未通过，已自动回滚到 {base[:7]}：{msg}")
        sys.exit(1)
    if not changed:
        st_path.unlink()
        print("⚠️ 没有任何文件改动，不提交（迭代结束）")
        return
    _git(root, "add", "-A")
    c = _git(root, "commit", "-m", f"auto-iter: {summary}")
    if c.returncode != 0:
        print("❌ git commit 失败：" + ((c.stderr or c.stdout or "").strip().splitlines() or [""])[-1])
        sys.exit(1)
    h = _git(root, "rev-parse", "--short", "HEAD").stdout.strip()
    files_s = ", ".join(f"`{x}`" for x in changed[:6]) + (f" 等 {len(changed)} 个" if len(changed) > 6 else "")
    row = f"| {it_id} | {now_s} | {summary} | {why} | {files_s} | 🟢 {msg} | `{h}` | `git revert {h}` |"
    _append_iter_log(root, row)
    _set_pending_status(root, state.get("evidence", ""), f"已升级 {h}")
    if (root / PENDING_FILE).exists():
        _git(root, "add", PENDING_FILE)
    _git(root, "add", ITER_LOG)
    _git(root, "commit", "-q", "-m", f"chore(iter-log): 记录 {it_id}")
    st_path.unlink()
    print(f"🟢 自动迭代 {it_id} 已落地：{h}（已写入 {ITER_LOG}；回滚：git revert {h}）")


def cmd_history(args):
    root = find_root()
    p = root / ITER_LOG
    if not p.exists():
        print("（暂无自动迭代记录）")
        return
    lines = p.read_text(encoding="utf-8").splitlines()
    rows = [l for l in lines if l.startswith("| ") and not l.startswith("| # |") and not l.startswith("|---")]
    print(f"自动迭代记录（共 {len(rows)} 条，显示最近 {min(args.n, len(rows))} 条）：")
    for l in rows[-args.n:]:
        print(l)


AUTO_DIR = "docs/自动迭代"
PENDING_FILE = "docs/自动迭代/待反思.md"
SEEN_FILE = "docs/自动迭代/已反思.json"

# 根因 → (自动建议方向, 默认风险等级)。L3 一律只提案，不自动改。
REFLECT_HINT = {
    "逻辑错误": ("给高频步骤补机器闸门/回归用例（step_gate_check / p0_cases）", "L2"),
    "环境/配置": ("补 env_preflight 预检项（依赖/端口/编码/行尾）", "L2"),
    "沉默的缺失": ("补产物存在性 + keywords/forbid 门禁", "L2"),
    "上下文遗忘": ("把易忘约束写进本步提示词开头或 steps.yaml 强制字段", "L1"),
    "跨文件不一致": ("补契约/映射表双向校验", "L2"),
    "安全问题": ("补 security_scan_secrets / 依赖 CVE 扫描", "L2"),
    "幻觉依赖/版本": ("补 dependency_checker 门禁", "L2"),
    "需求理解偏差": ("补输入卡 sources 绑定 + 基线指标对照", "L2"),
}
# L3 保护文件：改到这些 = 改底线/卡点/判据松绑，自动迭代默认拦截（需 --l3-ok 人工确认）
L3_PATHS = {
    "WORKFLOW_SOP.md",
    "workflow/gate_states.yaml",
    "AGENTS.md",
    ".cursor/rules/workflow.mdc",
    ".trae/rules/project_rules.md",
    ".github/copilot-instructions.md",
}


def _reflect_intake(root: Path, quiet: bool = False):
    """扫描 _失败日志.md 新增行 → 生成反思卡（提案）+ 追加待反思表。首次运行只建基线。
    返回新增编号列表。"""
    import hashlib
    d = root / AUTO_DIR
    d.mkdir(parents=True, exist_ok=True)
    seen_path = root / SEEN_FILE
    first_run = not seen_path.exists()
    seen = {}
    if not first_run:
        try:
            seen = json.loads(seen_path.read_text(encoding="utf-8")).get("lines", {})
        except Exception:
            seen = {}
    logs = sorted((root / "projects").glob("*/_失败日志.md"))
    fresh = []
    for p in logs:
        proj = p.parent.name
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^\|\s*(\d{4}-\d{2}-\d{2})", line)
            if not m:
                continue
            h = hashlib.sha1((proj + "|" + line.strip()).encode("utf-8")).hexdigest()[:16]
            if h in seen:
                continue
            seen[h] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            if not first_run:
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                fresh.append((proj, cells))
    if first_run:
        seen_path.write_text(json.dumps({"lines": seen}, ensure_ascii=False, indent=1), encoding="utf-8")
        if not quiet:
            print(f"ℹ️ wf reflect 首次初始化：{len(seen)} 条历史失败记录已登记为基线（不生成反思卡，后续新增才触发）")
        return []
    if not fresh:
        seen_path.write_text(json.dumps({"lines": seen}, ensure_ascii=False, indent=1), encoding="utf-8")
        if not quiet:
            print("🟢 没有新的失败记录需要反思。")
        return []
    pending = root / PENDING_FILE
    if not pending.exists():
        pending.write_text(
            "# 待反思（wf reflect 自动维护）\n\n"
            "> 每条新失败记录自动生成一行 + 一张反思卡 `docs/自动迭代/提案_<编号>.md`。\n"
            "> 状态：待反思 → 已升级 `<commit>` / 已回滚 / 驳回。\n\n"
            "| 编号 | 时间 | 项目 | 步骤 | 根因 | 摘要 | 默认风险 | 状态 |\n"
            "|---|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    ptext = pending.read_text(encoding="utf-8")
    seq = len(re.findall(r"RF-\d{8}-\d+", ptext)) + 1
    day = datetime.datetime.now().strftime("%Y%m%d")
    new_ids = []
    rows_md = []
    for proj, cells in fresh:
        time_s = cells[0] if len(cells) > 0 else ""
        step = cells[1] if len(cells) > 1 else "?"
        cat = cells[2] if len(cells) > 2 else ""
        desc = (cells[3] if len(cells) > 3 else "").replace("|", "/")[:80]
        cause = cells[7] if len(cells) > 7 else "其他"
        hint, level = REFLECT_HINT.get(cause, ("复盘该根因，补对应门禁或提示词", "L2"))
        rf = f"RF-{day}-{seq:02d}"
        seq += 1
        new_ids.append(rf)
        rows_md.append(f"| {rf} | {datetime.datetime.now():%Y-%m-%d %H:%M} | {proj} | {step} | {cause} | {cat}：{desc} | {level} | 待反思 |")
        card = f"""# 反思卡 · {rf}

- **触发**：失败日志（项目 `{proj}` · {step} · {cat}）
- **根因分类**：{cause}
- **原始记录**：{cells[3] if len(cells) > 3 else ''}
- **自动建议方向**：{hint}
- **默认风险等级**：{level}（改 SOP 底线 / 人工卡点 / 判据松绑一律升 **L3**：只提案，不自动改）

## 反思三问（Agent 接手时补齐）

1. 现有规则 / 门禁 / 提示词为什么没兜住？
2. 最小改法是什么（改哪个文件哪一段）？
3. 怎么证明改完有效（补哪条测试 / 门禁用例）？

## 落地

`py -3.11 workflow_cli\\cli.py iterate start --reason "..." --evidence "{rf}"` → 改文件 → `iterate finish --summary "..."`
"""
        (d / f"提案_{rf}.md").write_text(card, encoding="utf-8")
    pending.write_text(ptext.rstrip("\n") + "\n" + "\n".join(rows_md) + "\n", encoding="utf-8")
    seen_path.write_text(json.dumps({"lines": seen}, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        print(f"🆕 新增 {len(new_ids)} 条待反思：" + "、".join(new_ids))
        print(f"   已写入 {PENDING_FILE}；反思卡在 {AUTO_DIR}/提案_<编号>.md")
    return new_ids


def _set_pending_status(root: Path, evidence: str, status: str):
    """把 evidence 里提到的 RF 编号在待反思表里改成指定状态。"""
    ids = re.findall(r"RF-\d{8}-\d+", evidence or "")
    if not ids:
        return
    p = root / PENDING_FILE
    if not p.exists():
        return
    lines = p.read_text(encoding="utf-8").splitlines()
    out = []
    for l in lines:
        for rid in ids:
            if l.startswith(f"| {rid} |"):
                cells = l.strip().strip("|").split("|")
                if len(cells) >= 8:
                    cells[7] = f" {status} "
                l = "|" + "|".join(cells) + "|"
        out.append(l)
    p.write_text("\n".join(out) + "\n", encoding="utf-8")


def cmd_reflect(_args):
    """反思入口：扫描 _失败日志.md 新增行 → 生成反思卡 + 待反思表（wf log/queue --sync 自动调用）。"""
    root = find_root()
    _reflect_intake(root, quiet=False)


def cmd_digest(_args):
    """自动迭代日报：当天自动升级记录 + 待反思 + 体检状态 → docs/自动迭代/日报_YYYYMMDD.md。"""
    root = find_root()
    now = datetime.datetime.now()
    day_s = now.strftime("%Y-%m-%d")
    # 当天 auto-iter 记录
    it_rows = []
    lp = root / ITER_LOG
    if lp.exists():
        for l in lp.read_text(encoding="utf-8").splitlines():
            if l.startswith("| IT-") and day_s in l.split("|")[2]:
                it_rows.append(l)
    # 待反思未结
    pending_open = []
    pp = root / PENDING_FILE
    if pp.exists():
        for l in pp.read_text(encoding="utf-8").splitlines():
            if l.startswith("| RF-") and "待反思" in l:
                pending_open.append(l.split("|")[1].strip())
    out = [f"# 自动迭代日报 · {day_s}", "", f"生成时间：{now:%Y-%m-%d %H:%M}", "",
           f"## 今日自动升级（{len(it_rows)} 条）", ""]
    out += it_rows if it_rows else ["（今天还没有自动迭代落地记录）"]
    out += ["", f"## 待反思（{len(pending_open)} 条）：" + ("、".join(pending_open) if pending_open else "无"), ""]
    out += ["## 怎么看",
            "- 改了什么/为什么/回滚命令：`wf history` 或 `WORKFLOW_自动迭代日志.md`",
            "- 每次自动改动是独立 git commit（`auto-iter:` 前缀）+ 日志 commit（`chore(iter-log):`）",
            "- 高风险（L3）改动不会自动落地，只进提案 / WORKFLOW_改进建议.md 等你确认"]
    d = root / AUTO_DIR
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"日报_{now:%Y%m%d}.md"
    text = "\n".join(out) + "\n"
    f.write_text(text, encoding="utf-8")
    print(text)
    print(f"📝 已落盘：{f.relative_to(root)}")


def cmd_log(args):
    root = find_root()
    script = root / "scripts" / "log_failure.py"
    cmd = [sys.executable, str(script), str(project_dir(root, args.name)),
           "--step", args.step, "--category", args.category,
           "--desc", args.desc, "--ai-error", args.ai_error or "",
           "--human-catch", args.human_catch or "",
           "--rounds", args.rounds, "--root-cause", args.root_cause]
    rc = subprocess.call(cmd)
    if rc == 0:
        try:
            ids = _reflect_intake(root, quiet=True)
            if ids:
                print("📝 已自动生成反思卡：" + "、".join(ids) + f"（见 {AUTO_DIR}/提案_<编号>.md）")
        except Exception as e:
            print(f"⚠️ 反思卡自动生成失败：{e}")
    sys.exit(rc)


def cmd_check(args):
    root = find_root()
    scripts = root / "scripts"
    if args.kind == "contract":
        v = scripts / "api_contract_validator.py"
        if args.action == "export":
            cmd = [sys.executable, str(v), "export", args.url, args.out]
        else:
            cmd = [sys.executable, str(v), "check", args.openapi, args.frontend]
        sys.exit(subprocess.call(cmd))
    path = getattr(args, "path", ".")
    script = {
        "deps": "dependency_checker.py",
        "secrets": "security_scan_secrets.py",
        "regression": "p0_regression_test.py",
    }[args.kind]
    sys.exit(subprocess.call([sys.executable, str(scripts / script), path]))


# ---------- 入口 ----------

def main():
    # 中文 Windows 默认 cp936：emoji/中文输出会 UnicodeEncodeError（改进项）。
    # 入口统一把标准输出/错误切 UTF-8（errors=replace 兜底），不支持 reconfigure 的流跳过。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass

    ap = argparse.ArgumentParser(prog="wf", description="从 0 到 1 项目自动工作流 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="从模板创建新项目")
    p.add_argument("name")
    p.add_argument("--desc", default="")
    p.add_argument("--desc-file", default="")
    p.add_argument("--route", default="生产", help="路线：生产（默认）/ 翻新 / 迭代；决定看板保留哪些 F*/I* 行")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("review-pack", help="生成 5.5 独立评审输入包（隔离边界 + 文件清单 + 风险/P0 行）")
    p.add_argument("name")
    p.set_defaults(fn=cmd_review_pack)

    p = sub.add_parser("stages", help="16 个可感知阶段（阶段↔子步映射见 steps.yaml）")
    p.set_defaults(fn=cmd_stages)

    p = sub.add_parser("stage", help="单阶段卡：该阶段下每个子步的单步卡")
    p.add_argument("id", help="阶段编号 1~16")
    p.set_defaults(fn=cmd_stage)

    p = sub.add_parser("done", help="一键收口：回写看板步骤行 + 推进当前阶段 + 追加运行日志")
    p.add_argument("name")
    p.add_argument("--step", required=True, help="完成的步骤 id，如 1 / 5A / 8.5")
    p.add_argument("--product", default="", help="产物路径（不填保留看板原值）")
    p.add_argument("--note", default="", help="备注")
    p.add_argument("--minutes", type=float, default=None, help="本步耗时（分钟），写入运行日志")
    p.add_argument("--force", action="store_true", help="跳过「闸门须先 pass」检查（会在日志备注记未过闸）")
    p.set_defaults(fn=cmd_done)

    p = sub.add_parser("gate", help="登记机器闸门结果（pass/fail；fail 自动写失败日志）")
    p.add_argument("name")
    p.add_argument("--step", required=True)
    p.add_argument("--result", required=True, choices=["pass", "fail"])
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_gate)

    p = sub.add_parser("pause", help="暂停项目：看板标「已搁置」+ 写暂停原因 + 运行日志")
    p.add_argument("name")
    p.add_argument("--reason", default="")
    p.set_defaults(fn=cmd_pause)

    p = sub.add_parser("resume", help="恢复项目：看板回到「进行中」+ 清卡点 + 运行日志")
    p.add_argument("name")
    p.add_argument("--note", default="")
    p.set_defaults(fn=cmd_resume)

    p = sub.add_parser("list", help="列出所有项目")
    p.set_defaults(fn=cmd_list)

    p = sub.add_parser("status", help="查看项目进度看板")
    p.add_argument("name")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("next", help="当前步骤 + 应使用的提示词模板")
    p.add_argument("name")
    p.set_defaults(fn=cmd_next)

    p = sub.add_parser("prompt", help="打印指定步骤的提示词模板")
    p.add_argument("step")
    p.set_defaults(fn=cmd_prompt)

    p = sub.add_parser("step", help="单步卡：本步 SOP 原文 + 提示词路径 + 必交产物（只读本步）")
    p.add_argument("id", help="步骤号，如 1 / 5A / 6.5 / 8.5 / F0 / I0 / 0.4")
    p.set_defaults(fn=cmd_step)

    p = sub.add_parser("advance", help="更新看板当前阶段")
    p.add_argument("name")
    p.add_argument("stage")
    p.set_defaults(fn=cmd_advance)

    p = sub.add_parser("queue", help="队列事实列：从看板/门禁推导")
    p.add_argument("--sync", action="store_true", help="把推导结果回写队列文件")
    p.add_argument("--check", action="store_true", help="只校验，不一致退出码 1")
    p.add_argument("--allow-missing", action="store_true",
                   help="CI 用：projects/ 下目录不存在的队列行跳过比对并汇总提示，不算失败")
    p.set_defaults(fn=cmd_queue)

    p = sub.add_parser("steps", help="列出/校验 workflow/steps.yaml")
    p.add_argument("--check", action="store_true", help="校验提示词/fallback/看板/主控是否对得上")
    p.set_defaults(fn=cmd_steps)

    p = sub.add_parser("doctor", help="一键体检：steps/queue/sop视图三检 + git 工作区 + 失败日志审计")
    p.add_argument("--allow-dirty", action="store_true", help="自动迭代进行中：跳过 git 工作区干净检查")
    p.set_defaults(fn=cmd_doctor)

    p = sub.add_parser("retro", help="自迭代复盘：失败日志根因 + 未结 backlog → 改进提案")
    p.add_argument("--write", action="store_true", help="落盘到 docs/自动迭代/retro_YYYYMMDD_HHMM.md")
    p.set_defaults(fn=cmd_retro)

    p = sub.add_parser("iterate", help="自动迭代：start → 改文件 → finish（全绿自动提交+记日志；不绿回滚）/ abort")
    it_sub = p.add_subparsers(dest="action", required=True)
    itp = it_sub.add_parser("start", help="开始一次自动迭代（要求基线全绿）")
    itp.add_argument("--reason", required=True, help="为什么要改")
    itp.add_argument("--evidence", default="", help="证据（失败日志/backlog 编号/体检数据）")
    itp.add_argument("--rule", default="", help="涉及规则 id（如 R12）")
    itp.set_defaults(fn=cmd_iterate)
    itf = it_sub.add_parser("finish", help="结束：doctor+pytest 全绿则自动提交并写日志；不绿自动回滚")
    itf.add_argument("--summary", required=True, help="改了什么（一句话；24h 内同句不重复）")
    itf.add_argument("--l3-ok", action="store_true", help="人工已确认：允许本次落 L3 高风险改动（SOP 底线/卡点/判据）")
    itf.set_defaults(fn=cmd_iterate)
    ita = it_sub.add_parser("abort", help="放弃并回滚到迭代前")
    ita.set_defaults(fn=cmd_iterate)

    p = sub.add_parser("reflect", help="反思入口：扫描 _失败日志.md 新增行 → 生成反思卡 + 待反思表")
    p.set_defaults(fn=cmd_reflect)

    p = sub.add_parser("digest", help="自动迭代日报：当天升级记录 + 待反思 → docs/自动迭代/日报_YYYYMMDD.md")
    p.set_defaults(fn=cmd_digest)

    p = sub.add_parser("history", help="查看自动迭代日志（最近 N 条）")
    p.add_argument("-n", type=int, default=10)
    p.set_defaults(fn=cmd_history)

    p = sub.add_parser("log", help="记录失败日志")
    p.add_argument("name")
    p.add_argument("--step", required=True)
    p.add_argument("--category", required=True,
                   choices=["AI产出错误", "真实运行报错", "回归未通过", "人工卡点拦截", "评审打回", "验收不通过"])
    p.add_argument("--desc", required=True)
    p.add_argument("--ai-error", default="")
    p.add_argument("--human-catch", default="")
    p.add_argument("--rounds", default="1")
    p.add_argument("--root-cause", default="其他",
                   choices=["幻觉依赖/版本", "跨文件不一致", "沉默的缺失", "逻辑错误", "需求理解偏差", "上下文遗忘", "安全问题", "环境/配置", "其他"])
    p.set_defaults(fn=cmd_log)

    # 独立子解析器：契约校验的文档写法是 `wf check contract export <url> <out>` /
    # `wf check contract check <openapi> <frontend>`，参数位不能再用 path/action/a/b 平铺（会错位成 TypeError）
    p = sub.add_parser("check", help="机器校验（deps/secrets/contract/regression）")
    check_sub = p.add_subparsers(dest="kind", required=True)
    for kind, kind_help in (
        ("deps", "依赖版本真实性校验"),
        ("secrets", "硬编码密钥扫描"),
        ("regression", "P0 自动化回归测试"),
    ):
        kp = check_sub.add_parser(kind, help=kind_help)
        kp.add_argument("path", nargs="?", default=".")
        kp.set_defaults(fn=cmd_check)
    p_contract = check_sub.add_parser("contract", help="接口契约：导出 OpenAPI / 校验前端调用")
    contract_sub = p_contract.add_subparsers(dest="action", required=True)
    pe = contract_sub.add_parser("export", help="导出后端 OpenAPI 契约")
    pe.add_argument("url")
    pe.add_argument("out")
    pe.set_defaults(fn=cmd_check)
    pc = contract_sub.add_parser("check", help="校验前端调用符合契约")
    pc.add_argument("openapi")
    pc.add_argument("frontend")
    pc.set_defaults(fn=cmd_check)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
