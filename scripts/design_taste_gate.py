#!/usr/bin/env python3
"""
前端 taste 审美检测：包装 tasteskill inspect.mjs，在真实浏览器里测页面是否"一眼 AI 模板味"。
和 design_quality_check.py（impeccable 扫硬伤）互补：
  - impeccable：扫对比度/padding/小字等可量化硬伤
  - taste inspect：扫"平均值页面"——居中大标题+三图标卡+柔渐变+等宽卡片这种整体气质

使用方法：
    python scripts/design_taste_gate.py --url http://localhost:5173              # C端/落地页
    python scripts/design_taste_gate.py --url http://localhost:5173 --app        # B端后台（app 模式）
    python scripts/design_taste_gate.py --url http://localhost:5173 --json out.json

第一期策略（R23 配套 taste 软观察，2026-11-05）：
    - 只产报告不阻塞。inspect.mjs 退出码 1（有 FAIL）时本脚本仍退出 0，
      把问题写进报告让人工/AI 决定改不改。
    - 跑 1-2 个项目观察误报率后，再决定是否改成硬卡（退出码 1）。
    - 已知坑：768px 宽度下 Edge 垂直滚动条占 ~15px，media query 断点要留 buffer。
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

# 2026-11-26（改进建议 #136 / 本项目 P5）：按「设计语言」给白名单，而不是全局关规则。
# 本项目实测 17 findings 中 14 条是误报：账本/纸感设计（eyebrow 小标、等宽数字、编号列、
# 发丝线、描边盒、奶油底、3 字体族）被当成「AI 模板特征」。这些是刻意的设计语言，不是缺陷。
DESIGN_LANGUAGES = {
    "default": [],
    "ledger": ["eyebrow", "mono", "numbering", "hairline", "outlined-box",
               "palette-cream", "font-count"],
    "paper": ["eyebrow", "mono", "numbering", "hairline", "outlined-box",
              "palette-cream", "font-count"],
    "glass": ["palette-cream", "font-count"],
}
ALLOW_REASONS = {
    "eyebrow": "小标/栏目眉是有意的排版层级",
    "mono": "等宽数字是账本/数据可读性选择",
    "numbering": "编号列是条目索引，不是装饰",
    "hairline": "发丝线是纸感分隔手段",
    "outlined-box": "描边盒替代阴影，属纸墨语言",
    "palette-cream": "奶油底是纸感底色，非默认白",
    "font-count": "标题/正文/数字三族是有意分工",
}


def run_inspect(url: str, as_app: bool, out_dir: str) -> tuple[int, str, str]:
    """调 node inspect.mjs，返回 (returncode, stdout, stderr)"""
    # taste-skill 仓库在工作流仓库 skills/active/taste-skill/
    repo_root = Path(__file__).resolve().parent.parent
    inspect_js = repo_root / "skills" / "active" / "taste-skill" / "scripts" / "inspect.mjs"

    if not inspect_js.exists():
        print(f"❌ 找不到 inspect.mjs: {inspect_js}")
        return 2, "", "missing inspect.mjs"

    cmd = ["node", str(inspect_js), url, "--out", out_dir, "--json"]
    if as_app:
        cmd.append("--app")

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=180,
            encoding="utf-8",
            errors="replace",
        )
        return result.returncode, result.stdout, result.stderr
    except FileNotFoundError:
        print("❌ 未找到 node，请先安装 Node.js 22+")
        return 2, "", "node not found"
    except subprocess.TimeoutExpired:
        print("❌ taste inspect 超时（180s）")
        return 2, "", "timeout"


def parse_json_output(stdout: str) -> dict | None:
    """inspect.mjs --json 输出 JSON，找到第一个 { 开始解析"""
    if not stdout:
        return None
    # 前面可能有非 JSON 日志行
    for i, ch in enumerate(stdout):
        if ch == "{":
            try:
                return json.loads(stdout[i:])
            except json.JSONDecodeError:
                return None
    return None


def apply_allowlist(findings: list, allow_rules: set[str]) -> tuple[list, list]:
    """把白名单规则标 _allowed，返回 (allowed, 其余)。白名单只在指定设计语言下生效，证据原样保留。"""
    allowed, rest = [], []
    for f in findings:
        rule = ""
        if isinstance(f, dict):
            rule = str(f.get("rule") or f.get("id") or f.get("name") or "")
        if rule and rule in allow_rules:
            if isinstance(f, dict):
                f["_allowed"] = True
                f["_allow_reason"] = ALLOW_REASONS.get(rule, "该设计语言下有意为之")
            allowed.append(f)
        else:
            rest.append(f)
    return allowed, rest


def print_report(data: dict | None, returncode: int, allowed: list | None = None, allow_rules: set[str] | None = None):
    print("\n" + "=" * 60)
    print("前端 taste 审美检测报告")
    print("=" * 60)
    if returncode == 0:
        print("\n✅ inspect.mjs 判定：无 FAIL 级问题")
    elif returncode == 1:
        print("\n⚠️ inspect.mjs 判定：有 FAIL 级问题（第一期只记录不阻塞）")
    else:
        print(f"\n❌ inspect.mjs 运行失败（exit={returncode}）")

    if data:
        # inspect 的 JSON 结构不确定，通用打印
        findings = data.get("fail") or data.get("findings") or data.get("violations") or []
        if findings:
            print(f"\nFAIL 项 {len(findings)} 条（未过白名单）：")
            for f in findings[:20]:
                if isinstance(f, dict):
                    rule = f.get("rule", f.get("name", "?"))
                    why = f.get("why", f.get("reason", f.get("message", "")))
                    print(f"  - [{rule}] {str(why)[:120]}")
                else:
                    print(f"  - {str(f)[:120]}")
    if allowed:
        print(f"\nALLOW 项 {len(allowed)} 条（设计语言白名单放行，证据保留可复核）：")
        for f in allowed[:20]:
            rule = f.get("rule") or f.get("id") or f.get("name") if isinstance(f, dict) else str(f)[:30]
            reason = f.get("_allow_reason", "") if isinstance(f, dict) else ""
            print(f"  - [{rule}] {reason}")
        print(f"  白名单规则：{', '.join(sorted(allow_rules or [])) or '(空)'}")
    print("=" * 60 + "\n")


def main():
    ap = argparse.ArgumentParser(description="前端 taste 审美检测（包装 inspect.mjs）")
    ap.add_argument("--url", required=True, help="运行中的前端页面地址，如 http://localhost:5173")
    ap.add_argument("--app", action="store_true", help="B端后台模式（按 dashboard/admin 规则判）")
    ap.add_argument("--out", default=".taste-skill/inspect", help="截图和报告输出目录")
    ap.add_argument("--json", help="把 JSON 结果写到指定文件")
    ap.add_argument("--project", help="项目名（用于自动记入 WORKFLOW_taste_gate_观察.md）")
    ap.add_argument("--project-type", default="", help="项目类型 b2b-admin/landing/portfolio/internal-tool")
    ap.add_argument("--design-language", default="default",
                    choices=sorted(DESIGN_LANGUAGES),
                    help="设计语言白名单：default=不白名单；ledger/paper=账本纸感；glass=玻璃拟态")
    ap.add_argument("--allow-rules", default="",
                    help="额外白名单规则名，逗号分隔（叠加在 --design-language 之上）")
    args = ap.parse_args()

    print(f"🔍 taste 检测：{args.url} {'(app模式)' if args.app else ''}")
    rc, stdout, stderr = run_inspect(args.url, args.app, args.out)

    if stderr and rc != 0:
        print(f"stderr: {stderr[:500]}")

    data = parse_json_output(stdout)

    allow_rules = set(DESIGN_LANGUAGES.get(args.design_language, []))
    if args.allow_rules.strip():
        allow_rules |= {r.strip() for r in args.allow_rules.split(",") if r.strip()}

    allowed, rest = [], []
    if isinstance(data, dict):
        rows = data.get("fail") or data.get("findings") or data.get("violations") or []
        if isinstance(rows, list) and allow_rules:
            allowed, rest = apply_allowlist(rows, allow_rules)
            # 把白名单结果写回 data，报告与 JSON 口径一致
            for key in ("fail", "findings", "violations"):
                if key in data and isinstance(data[key], list):
                    data[key] = rest
            data["allowed"] = allowed
            data["design_language"] = args.design_language

    print_report(data, rc, allowed=allowed, allow_rules=allow_rules)

    if args.json:
        out = Path(args.json)
        out.write_text(
            json.dumps({"returncode": rc, "design_language": args.design_language,
                        "allow_rules": sorted(allow_rules), "data": data, "stderr": stderr[:500]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"📄 JSON 写入：{out}")

    # 自动追加观察记录到工作流根目录的 WORKFLOW_taste_gate_观察.md
    if args.project:
        log_path = Path(__file__).resolve().parent.parent / "WORKFLOW_taste_gate_观察.md"
        fail_count = "?"
        if isinstance(data, dict):
            findings = data.get("fail") or data.get("findings") or data.get("violations") or []
            fail_count = len(findings) if isinstance(findings, list) else "?"
        import datetime
        now = datetime.datetime.now().strftime("%Y-%m-%d")
        row = f"| {now} | {args.project} | {args.project_type or '?'} | {args.url} | {rc} | {fail_count} | 未看 | |\n"
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(row)
        print(f"📝 已记入观察表：{log_path}")
        print(f"   人工标注：跑完报告后，请把上面这行的「未看」改成「真问题 N / 误报 M」")

    # 第一期：永远返回 0（只记录不阻塞）。观察 1-2 个项目后改成：
    #   sys.exit(1 if rc == 1 else 0)
    sys.exit(0)


def _force_utf8_output():
    """Windows 默认 cp936/GBK 控制台下打印中文/emoji 会 UnicodeEncodeError；入口处统一切 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


if __name__ == "__main__":
    _force_utf8_output()
    main()
