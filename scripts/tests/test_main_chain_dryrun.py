# -*- coding: utf-8 -*-
"""Q20 主链干跑测试：在临时根目录里把生产线 19 步从 init 一路 wf gate / wf done 到交付，
不碰真实 projects/ 与运行日志。"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "workflow_cli" / "cli.py"

# 生产线 19 个步骤（设计模块 0.1-0.5 无项目看板，不在干跑范围）
PROD_STEPS = ["1", "2", "3", "4", "5A", "5B", "5.5", "6", "6.5", "7", "7.5", "8", "8.5", "9", "10", "10.0", "10.5", "10.6", "11"]


def _run(tmp_root: Path, *args):
    p = subprocess.run([sys.executable, str(CLI), *args], cwd=str(tmp_root),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert p.returncode == 0, f"命令失败: {args}\n{p.stdout}\n{p.stderr}"
    return p.stdout


def test_main_chain_dryrun(tmp_path):
    # 最小可用根目录：根标记 + steps.yaml（含 stages/gates）+ 模板项目
    (tmp_path / "WORKFLOW_工作流主控.md").write_text("# stub\n", encoding="utf-8")
    (tmp_path / "workflow").mkdir()
    shutil.copy(ROOT / "workflow" / "steps.yaml", tmp_path / "workflow" / "steps.yaml")
    shutil.copytree(ROOT / "projects" / "_TEMPLATE_新项目", tmp_path / "projects" / "_TEMPLATE_新项目")

    # 1) 开工：生产路线应裁掉 F*/I* 行
    _run(tmp_path, "init", "dryrun-demo", "--desc", "干跑", "--route", "生产")
    board = tmp_path / "projects" / "dryrun-demo" / "_项目状态.md"
    bt = board.read_text(encoding="utf-8")
    assert "| 1 |" in bt and "| 11 |" in bt
    assert "| F0 |" not in bt and "| I0 |" not in bt

    # 2) 5.5 隔离校验：没有独立声明报告时 wf done 应拒绝
    p_bad = subprocess.run([sys.executable, str(CLI), "done", "dryrun-demo", "--step", "5.5"],
                           cwd=str(tmp_path), capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert p_bad.returncode != 0

    # 3) 逐子步：有闸门的先 wf gate pass，再无 force 收口
    import yaml
    gates = (yaml.safe_load((ROOT / "workflow" / "steps.yaml").read_text(encoding="utf-8")) or {}).get("gates") or {}
    for sid in PROD_STEPS:
        if sid == "5.5":
            rdir = tmp_path / "projects" / "dryrun-demo" / "05.5_代码Review"
            rdir.mkdir(parents=True, exist_ok=True)
            (rdir / "代码Review报告.md").write_text(
                "# 第 5.5 步 独立代码 Review 报告\n- 结论：🟢 通过\n- reviewer 上下文：新对话（未参与 5A/5B 编写）\n",
                encoding="utf-8")
        if sid in gates:
            _run(tmp_path, "gate", "dryrun-demo", "--step", sid, "--result", "pass", "--note", "干跑")
        _run(tmp_path, "done", "dryrun-demo", "--step", sid, "--product", f"artifact/{sid}.md", "--minutes", "1")

    # 4) 收口状态：阶段=已交付、总体状态=已交付、看板全部步骤完成、运行日志写入
    bt = board.read_text(encoding="utf-8")
    assert "已交付" in bt
    rows = [l for l in bt.splitlines() if l.startswith("| ") and l.split("|")[1].strip() in PROD_STEPS]
    assert len(rows) == len(PROD_STEPS)
    assert all("已完成" in l for l in rows)
    log = (tmp_path / "projects" / "_生产运行日志.md").read_text(encoding="utf-8")
    assert "dryrun-demo" in log and log.count("| dryrun-demo |") >= len(PROD_STEPS)


def test_review_pack_and_isolation(tmp_path):
    (tmp_path / "WORKFLOW_工作流主控.md").write_text("# stub\n", encoding="utf-8")
    (tmp_path / "workflow").mkdir()
    shutil.copy(ROOT / "workflow" / "steps.yaml", tmp_path / "workflow" / "steps.yaml")
    shutil.copytree(ROOT / "projects" / "_TEMPLATE_新项目", tmp_path / "projects" / "_TEMPLATE_新项目")
    _run(tmp_path, "init", "pack-demo", "--desc", "x")
    pdir = tmp_path / "projects" / "pack-demo"
    (pdir / "05_代码" / "backend").mkdir(parents=True, exist_ok=True)
    (pdir / "05_代码" / "backend" / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (pdir / "_设计实施映射表.md").write_text("| D-1 | P0 | 登录 | ✅ |\n", encoding="utf-8")
    _run(tmp_path, "review-pack", "pack-demo")
    pack = (pdir / "05.5_代码Review" / "评审输入包.md").read_text(encoding="utf-8")
    assert "隔离声明" in pack and "backend/app.py" in pack and "D-1" in pack