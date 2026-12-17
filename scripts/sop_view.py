#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 WORKFLOW_SOP.md 渲染成单文件可视化网页（SOP视图.html）。

设计原则：
  1. 网页不存规则，只做 SOP 的视图。改 SOP 后重跑本脚本即可，不产生第二份事实源。
  2. 步骤数 / 卡点数 / 闸门数 / 规则数 / 每条步骤"停人还是自动"全部从 SOP 正文算出来，
     不在这里写死；流程图上的着色也来自各步正文里的 👤 / 🤖 标记。
  3. 单文件自包含，无外链、无 CDN，双击即看，断网也能用。

用法：
    py -3.11 scripts/sop_view.py            # 生成/更新 SOP视图.html
    py -3.11 scripts/sop_view.py --check     # 只检查网页是否落后于 SOP，落后则 exit 1
"""

from __future__ import annotations

import argparse
import hashlib
import html
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "WORKFLOW_SOP.md"
OUT = ROOT / "SOP视图.html"


# ---------------------------------------------------------------- markdown 子集

def inline(text: str) -> str:
    """行内：转义 → 代码 → 粗体 → 链接 → 卡点标记。"""
    s = html.escape(text, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    s = s.replace("👤", '<span class="mk mk-human" title="人工卡点">人</span>')
    s = s.replace("🤖", '<span class="mk mk-auto" title="机器闸门">机</span>')
    s = s.replace("⏳", "")
    return s


def split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def is_sep(line: str) -> bool:
    return bool(re.match(r"^\|?[\s:\-|]+\|?$", line)) and "-" in line


def render_table(rows: list[str], cls: str = "") -> str:
    head = split_row(rows[0])
    body = [split_row(r) for r in rows[2:]] if len(rows) > 2 else []
    n = max(1, len(head))
    if n == 6 and head[0].strip() == "#":          # 卡点表：窄列让位给"给什么/回什么"
        widths = [4, 16, 16, 28, 21, 15]
    else:
        widths = [round(100 / n, 3)] * n
    out = [f'<div class="tw"><table class="{cls}" style="table-layout:fixed">', "<colgroup>"]
    out += [f'<col style="width:{w}%">' for w in widths]
    out.append("</colgroup><thead><tr>")
    out += [f"<th>{inline(c)}</th>" for c in head]
    out.append("</tr></thead><tbody>")
    for r in body:
        cells = (r + [""] * n)[:n]
        out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def render_blocks(lines: list[str]) -> str:
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        s = line.strip()

        if not s:
            i += 1
            continue

        if s.startswith("```"):
            buf = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(html.escape(lines[i]))
                i += 1
            i += 1
            out.append("<pre>" + "\n".join(buf) + "</pre>")
            continue

        if s.startswith("|"):
            buf = []
            while i < n and lines[i].strip().startswith("|"):
                buf.append(lines[i])
                i += 1
            out.append(render_table(buf))
            continue

        if s.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip())
                i += 1
            out.append('<div class="note">' + inline(" ".join(x for x in buf if x)) + "</div>")
            continue

        if re.match(r"^[-*]\s+", s):
            items, subs = [], []
            while i < n:
                cur = lines[i]
                cs = cur.strip()
                if re.match(r"^[-*]\s+", cs) and not cur.startswith("  "):
                    items.append(cs[2:].strip())
                    subs.append([])
                elif cur.startswith(("  - ", "    - ")) and items:
                    subs[-1].append(cs[2:].strip())
                else:
                    break
                i += 1
            out.append('<ul class="list">')
            for k, it in enumerate(items):
                deep = ""
                if subs[k]:
                    deep = '<ul class="sub">' + "".join(f"<li>{inline(x)}</li>" for x in subs[k]) + "</ul>"
                out.append(f"<li>{inline(it)}{deep}</li>")
            out.append("</ul>")
            continue

        if re.match(r"^\d+\.\s+", s):
            buf = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                buf.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            out.append('<ol class="list">' + "".join(f"<li>{inline(x)}</li>" for x in buf) + "</ol>")
            continue

        buf = []
        while i < n and lines[i].strip() and not re.match(
            r"^(\||>|```|[-*]\s|\d+\.\s|---)", lines[i].strip()
        ):
            buf.append(lines[i].strip())
            i += 1
        if buf:
            out.append("<p>" + inline(" ".join(buf)) + "</p>")
        else:
            i += 1
    return "\n".join(out)


# ---------------------------------------------------------------- 结构解析

def parse_sections(md: str):
    """切成 [(级别, 标题, 正文行)]，只关心 h2 / h3。"""
    lines = md.splitlines()
    blocks: list[tuple[int, str, list[str]]] = []
    level, title, buf = 1, "", []
    for line in lines:
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            if title:
                blocks.append((level, title, buf))
            level, title, buf = len(m.group(1)), m.group(2).strip(), []
        else:
            buf.append(line)
    if title:
        blocks.append((level, title, buf))
    return blocks


def gate_of(text: str) -> str:
    """从步骤正文自己判断这一步停人还是自动（不另建映射表）。"""
    human = "👤" in text
    auto = ("🤖" in text) or ("自动闸" in text) or ("不停人" in text) or ("自动验收" in text)
    if human and not auto:
        return "human"
    if human and auto:
        return "mixed"
    if auto:
        return "auto"
    return "none"


GATE_LABEL = {"human": "停人", "mixed": "停人", "auto": "自动", "none": "—"}
GATE_CLASS = {"human": "g-human", "mixed": "g-human", "auto": "g-auto", "none": "g-none"}
GATE_TITLE = {"human": "人工卡点：必须停下来等用户",
              "mixed": "既有停人卡点，也有机器闸门",
              "auto": "机器闸门：脚本判绿就自动过",
              "none": ""}


def step_card(num: str, title: str, body: list[str]) -> str:
    text = "\n".join(body)
    gate = gate_of(text)
    sid = "step-" + num.replace(".", "-")
    name = re.sub(r"^(step\S*)\s*·\s*", r"\1 · ", title)
    # 去掉标题里的编号前缀（2.4 step3 · …）
    name = re.sub(r"^\d+\.\d+\s+", "", name)
    kvs, rest = [], []
    cur_kv = None
    for line in body:
        m = re.match(r"^-\s+\*\*(.+?)\*\*\s*[：:]\s*(.*)$", line.strip())
        if m:
            cur_kv = [m.group(1), m.group(2)]
            kvs.append(cur_kv)
        elif line.startswith(("  - ", "    - ")) and cur_kv is not None:
            cur_kv[1] += "\n" + line.strip()
        else:
            cur_kv = None
            rest.append(line)

    html_parts = [f'<article class="step {GATE_CLASS[gate]}" id="{sid}" data-search="{html.escape((name + text).lower(), quote=True)}">']
    html_parts.append('<header class="step-h">')
    html_parts.append(f'<span class="step-no">{html.escape(num)}</span>')
    html_parts.append(f'<h3>{inline(name)}</h3>')
    html_parts.append(f'<span class="chip {GATE_CLASS[gate]}" title="{GATE_TITLE[gate]}">{GATE_LABEL[gate]}</span>')
    html_parts.append("</header>")

    if kvs:
        html_parts.append('<dl class="kv">')
        for k, v in kvs:
            v_html = ""
            for seg in v.split("\n"):
                seg = seg.strip()
                if not seg:
                    continue
                if seg.startswith("- "):
                    v_html += f'<span class="sub-line">{inline(seg[2:])}</span>'
                else:
                    v_html += inline(seg)
            html_parts.append(f"<dt>{inline(k)}</dt><dd>{v_html}</dd>")
        html_parts.append("</dl>")
    if rest:
        html_parts.append(render_blocks(rest))
    html_parts.append("</article>")
    return "".join(html_parts)


def build(md: str) -> str:
    blocks = parse_sections(md)
    version = "?"
    m = re.search(r"版本\*\*\s*(v[\d.]+)", md)
    if m:
        version = m.group(1)

    # 分节渲染
    body_parts: list[str] = []
    toc: list[tuple[str, str]] = []
    steps: list[tuple[str, str, str]] = []          # (num, name, gate)
    counts = {"human": 0, "auto": 0, "gates": 0, "rules": 0, "f": 0, "i": 0}

    for idx, (level, title, buf) in enumerate(blocks):
        if level == 1:
            continue

        if level == 2:
            num_m = re.match(r"^(\d+)\.\s*(.*)$", title)
            num = num_m.group(1) if num_m else ""
            name = num_m.group(2) if num_m else title
            sec_id = f"sec-{num}" if num else "sec-x"
            toc.append((sec_id, (num + "　" if num else "") + name))
            body_parts.append(f'<section id="{sec_id}"><h2><span class="h2-no">{num}</span>{inline(name)}</h2>')
            # 摘要节：统计闸门/规则行数
            if num == "5" and buf:
                pass
            continue

        # h3 及以下：先看是否属于上一节，需要收 section 标签
        if level == 3:
            shown = True
            if shown:
                pass
            # 步骤卡片：2.x 且标题含 step
            m_step = re.match(r"^(2\.\d+|3\.\d+|4\.\d+)\s+(.*)$", title)
            is_step = bool(m_step) and ("step" in title.lower())
            if is_step:
                num = m_step.group(1)
                card = step_card(num, title, buf)
                gate = gate_of("\n".join(buf))
                nm = re.sub(r"^\d+\.\d+\s+", "", title)
                steps.append((num, nm, gate))
                if gate in ("human", "mixed"):
                    counts["human"] += 1
                if gate in ("auto", "mixed"):
                    counts["auto"] += 1
                body_parts.append(card)
            else:
                anchor = re.sub(r"[^\w\u4e00-\u9fa5]+", "-", title)[:40]
                body_parts.append(f'<div class="block" id="{anchor}"><h3>{inline(title)}</h3>')
                body_parts.append(render_blocks(buf))
                body_parts.append("</div>")
            continue

        # h1 下的首段（导语）
        body_parts.append(render_blocks(buf))

    # 关闭未闭合的 section：简单按 h2 顺序重建再拼
    html_body = rebuild_sections(blocks)

    # 统计：全部从 SOP 正文算，不在这里写死
    counts["human"] = table_rows(md, "### 5.1")   # 人工卡点表行数
    counts["gates"] = table_rows(md, "### 5.2")   # 机器闸门表行数
    counts["rules"] = table_rows(md, "## 6.")     # 规则索引表行数
    counts["f"] = table_rows(md, "## 3.")         # 翻新线表格行数
    counts["i"] = table_rows(md, "## 4.")         # 迭代线表格行数
    counts["prod"] = len([s for s in steps if s[0].startswith("2.")])

    route_map = build_route(md, steps)

    sha = hashlib.sha256(md.encode("utf-8")).hexdigest()[:8]
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    return PAGE.replace("%%BODY%%", html_body) \
               .replace("%%TOC%%", build_toc(toc)) \
               .replace("%%ROUTE%%", route_map) \
               .replace("%%CHIPS%%", build_chips(steps)) \
               .replace("%%KPI%%", build_kpi(counts, len(steps))) \
               .replace("%%VERSION%%", html.escape(version)) \
               .replace("%%SHA%%", sha) \
               .replace("%%STAMP%%", stamp)


def table_rows(md: str, anchor: str) -> int:
    """数某个标题后第一张表的正文行数。"""
    pos = md.find(anchor)
    if pos < 0:
        return 0
    lines = md[pos:].splitlines()[1:]
    started = False
    n = 0
    for line in lines:
        s = line.strip()
        if s.startswith("|"):
            started = True
            if not is_sep(line):
                n += 1
        elif started:
            break
    return max(0, n - 1)  # 去掉表头


def rebuild_sections(blocks) -> str:
    """按 h2 切段，段内逐个渲染 h3 / 正文。"""
    out: list[str] = []
    cur: list[str] | None = None
    sec_open = False

    def flush_sec():
        nonlocal sec_open
        if sec_open:
            out.append("</section>")
            sec_open = False

    for level, title, buf in blocks:
        if level == 1:
            if buf:
                out.append('<p class="lede">' + inline(" ".join(x.strip() for x in buf if x.strip())) + "</p>")
            continue

        if level == 2:
            flush_sec()
            num_m = re.match(r"^(\d+)\.\s*(.*)$", title)
            num = num_m.group(1) if num_m else ""
            name = num_m.group(2) if num_m else title
            sec_id = f"sec-{num}" if num else "sec-x"
            out.append(f'<section id="{sec_id}">')
            out.append(f'<h2><span class="h2-no">{num}</span><span class="h2-t">{inline(name)}</span></h2>')
            sec_open = True
            if buf and any(x.strip() for x in buf):
                out.append(render_blocks(buf))
            continue

        # h3
        m_step = re.match(r"^(2\.\d+)\s+(.*)$", title)
        if m_step and "step" in title.lower():
            out.append(step_card(m_step.group(1), title, buf))
        else:
            anchor = "h-" + re.sub(r"[^\w\u4e00-\u9fa5]+", "-", title)[:40].strip("-")
            out.append(f'<div class="block" id="{anchor}"><h3>{inline(title)}</h3>')
            out.append(render_blocks(buf))
            out.append("</div>")

    flush_sec()
    return "\n".join(out)


def build_toc(toc) -> str:
    return "".join(
        f'<a href="#{sid}" class="nav-i">{inline(t)}</a>' for sid, t in toc
    )


def step_label(num: str, name: str) -> str:
    """把「step5A / 5B · 分角色开发」压成对话里常用的叫法：5A/5B、3、10.0。"""
    m = re.match(r"^step\s*([0-9A-Za-z.]+)", name)
    if not m:
        return num
    token = m.group(1)
    if "/" in name:
        extra = re.findall(r"step\s*([0-9A-Za-z.]+)", name)
        if len(extra) > 1:
            return "/".join(extra)
    return token


def build_chips(steps) -> str:
    out = []
    for num, name, gate in steps:
        short = re.sub(r"^step\S*\s*·\s*", "", name)
        short = re.sub(r"[（(].*?[)）]", "", short).strip()
        out.append(
            f'<a class="wchip {GATE_CLASS[gate]}" href="#step-{num.replace(".", "-")}">'
            f'<b>{html.escape(step_label(num, name))}</b><span>{inline(short)}</span></a>'
        )
    return "".join(out)


def build_route(md: str, steps) -> str:
    """三条路线的横向流程图：生产线取 §2 步骤卡，翻新/迭代取 §3/§4 表格首列。"""
    prod = [s for s in steps if s[0].startswith("2.")]
    prod_html = "".join(
        f'<a class="rnode {GATE_CLASS[g]}" href="#step-{n.replace(".", "-")}" title="{html.escape(nm, quote=True)}"><i>{html.escape(step_label(n, nm))}</i></a>'
        for n, nm, g in prod
    )

    def rows_after(anchor: str, prefix: str) -> str:
        pos = md.find(anchor)
        if pos < 0:
            return ""
        seg = md[pos:].splitlines()
        got, started = [], False
        for line in seg:
            s = line.strip()
            if s.startswith("|"):
                started = True
                if not is_sep(line):
                    got.append(split_row(line))
            elif started:
                break
        html_out = []
        for r in got[1:]:
            label = re.sub(r"[*`]", "", r[0])
            gate = gate_of(" ".join(r))
            html_out.append(
                f'<span class="rnode {GATE_CLASS[gate]}" title="{html.escape(label, quote=True)}">'
                f'<i>{html.escape(label.split(" ")[0])}</i></span>'
            )
        return "".join(html_out)

    return f"""
<div class="route">
  <div class="route-row"><span class="route-name">生产线</span>
    <div class="route-line">{prod_html}</div></div>
  <div class="route-row"><span class="route-name">翻新线</span>
    <div class="route-line">{rows_after("## 3.", "F")}</div></div>
  <div class="route-row"><span class="route-name">迭代线</span>
    <div class="route-line">{rows_after("## 4.", "I")}</div></div>
</div>"""


def build_kpi(c, step_count: int) -> str:
    items = [
        (str(c["prod"]), "生产线步骤", ""),
        (str(c["f"]), "翻新线步骤", ""),
        (str(c["i"]), "迭代线步骤", ""),
        (str(c["human"]), "处人工卡点", "human"),
        (str(c["gates"]), "道机器闸门", "auto"),
        (str(c["rules"]), "条规则", ""),
    ]
    return "".join(
        f'<div class="kpi {cls}"><b>{v}</b><span>{t}</span></div>' for v, t, cls in items
    )


# ---------------------------------------------------------------- 页面模板

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>从 0 到 1 项目工作流 · SOP 视图</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' fill='%2314181c'/%3E%3Cpath d='M9 9h14v3H12v3h8v3h-8v5H9z' fill='%23f2b705'/%3E%3C/svg%3E">
<style>
:root{
  --paper:#f3f4f2; --card:#ffffff; --ink:#16191d; --ink2:#4b5158; --ink3:#7c838a;
  --line:#d7dad6; --line2:#e8eae6;
  --human:#b4451a; --auto:#1f5a7a; --mixed:#7a5a12; --stop:#8f1d3d;
  --rail:#14181c; --rail2:#1d2227; --yellow:#f2b705;
  --mono:"Bahnschrift","DIN Alternate","Consolas",ui-monospace,monospace;
  --sans:"Microsoft YaHei UI","PingFang SC","Hiragino Sans GB",system-ui,sans-serif;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
  font-size:15px;line-height:1.72;-webkit-font-smoothing:antialiased;
  background-image:
    linear-gradient(to right,rgba(20,24,28,.035) 1px,transparent 1px),
    linear-gradient(to bottom,rgba(20,24,28,.035) 1px,transparent 1px);
  background-size:36px 36px;
}
a{color:inherit}
code{font-family:var(--mono);font-size:.88em;background:#eceee9;padding:1px 4px;border:1px solid var(--line2);word-break:break-word}
pre{background:#181d21;color:#e7eae4;padding:14px 16px;overflow:auto;font-family:var(--mono);font-size:13px;line-height:1.6}

/* ---------- 左侧导航 ---------- */
.rail{
  position:fixed;inset:0 auto 0 0;width:248px;background:var(--rail);color:#cfd4d8;
  display:flex;flex-direction:column;padding:22px 0 16px;z-index:20;
}
.brand{padding:0 20px 18px;border-bottom:1px solid #2b3138}
.brand b{display:block;font-family:var(--mono);font-size:19px;letter-spacing:.14em;color:#fff}
.brand span{display:block;margin-top:4px;font-size:11.5px;color:#8c959d;letter-spacing:.06em}
.ver{margin-top:10px;display:inline-flex;gap:6px;align-items:center;font-family:var(--mono);font-size:11px;
  background:#232a30;border:1px solid #333b42;padding:2px 7px;color:#e0e4e7}
.ver i{width:6px;height:6px;background:var(--yellow);display:block}
.searchbox{padding:14px 16px 8px}
.searchbox input{
  width:100%;background:#1b2126;border:1px solid #333b42;color:#eef1f3;padding:8px 10px;
  font-family:var(--sans);font-size:14px;outline:none;
}
.searchbox input:focus{border-color:var(--yellow)}
.searchbox input::placeholder{color:#6f787f}
.nav{overflow:auto;padding:6px 10px 10px;flex:1}
.nav-i{
  display:block;text-decoration:none;color:#aeb6bd;font-size:13px;padding:6px 10px;
  border-left:2px solid transparent;line-height:1.45;
}
.nav-i:hover{color:#fff;background:#1c2227}
.nav-i.on{color:#fff;border-left-color:var(--yellow);background:#1c2227}
.rail-foot{padding:12px 18px 0;border-top:1px solid #2b3138;font-size:11px;color:#79828a;line-height:1.6}
.rail-foot code{background:#232a30;border-color:#333b42;color:#c9d0d5}

/* ---------- 主区 ---------- */
.main{margin-left:248px;padding:0 40px 90px;max-width:1180px}
.hero{padding:46px 0 26px;border-bottom:2px solid var(--ink)}
.eyebrow{font-family:var(--mono);font-size:12px;letter-spacing:.18em;color:var(--human);text-transform:uppercase}
h1{font-size:clamp(26px,3.4vw,40px);line-height:1.24;margin:10px 0 12px;letter-spacing:-.01em;font-weight:700}
.hero p{margin:0;max-width:66ch;color:var(--ink2);font-size:15.5px}
.meta{margin-top:16px;display:flex;flex-wrap:wrap;gap:8px 14px;font-family:var(--mono);font-size:12px;color:var(--ink3)}
.meta b{color:var(--ink);font-weight:400}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:0;border:1px solid var(--line);background:var(--card);margin:22px 0 0}
.kpi{padding:14px 12px;border-right:1px solid var(--line2)}
.kpi:last-child{border-right:none}
.kpi b{display:block;font-family:var(--mono);font-size:26px;line-height:1.1;font-weight:600}
.kpi span{display:block;margin-top:3px;font-size:11.5px;color:var(--ink3)}
.kpi.human b{color:var(--human)} .kpi.auto b{color:var(--auto)}

/* 路线图 */
.sec-title{display:flex;align-items:baseline;gap:10px;margin:44px 0 12px}
.sec-title h2{font-size:13px;letter-spacing:.16em;font-family:var(--mono);color:var(--ink3);margin:0;font-weight:600}
.route{background:var(--card);border:1px solid var(--line);padding:18px 18px 14px}
.route-row{display:flex;align-items:center;gap:14px}
.route-row+.route-row{margin-top:12px;padding-top:12px;border-top:1px dashed var(--line)}
.route-name{flex:0 0 62px;font-size:12.5px;color:var(--ink2);font-weight:600}
.route-line{display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.rnode{
  position:relative;text-decoration:none;font-family:var(--mono);font-size:12px;
  border:1px solid var(--line);background:#fbfcfa;color:var(--ink2);padding:4px 8px;min-width:34px;text-align:center;
}
.rnode::after{content:"";position:absolute;right:-7px;top:50%;width:7px;height:1px;background:var(--line)}
.rnode:last-child::after{display:none}
.rnode i{font-style:normal;display:block;line-height:1.2}
.rnode.g-human{border-color:var(--human);color:var(--human);background:#fdf1ec;font-weight:600}
.rnode.g-auto{border-color:var(--auto);color:var(--auto);background:#eef4f8}
.rnode.g-mixed{border-color:var(--mixed);color:var(--mixed);background:#fbf5e6}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin-top:14px;font-size:12px;color:var(--ink2)}
.legend i{display:inline-block;width:10px;height:10px;margin-right:5px;vertical-align:-1px;border:1px solid}
.lg-human i{border-color:var(--human);background:#fdf1ec}
.lg-auto i{border-color:var(--auto);background:#eef4f8}
.lg-mixed i{border-color:var(--mixed);background:#fbf5e6}

/* 工位索引 */
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:18px}
.wchip{display:flex;gap:7px;align-items:baseline;text-decoration:none;border:1px solid var(--line);
  background:var(--card);padding:5px 9px;font-size:12px;color:var(--ink2)}
.wchip:hover{border-color:var(--ink);color:var(--ink)}
.wchip b{font-family:var(--mono);font-size:12px;font-weight:600;color:var(--ink)}
.wchip.g-human{border-color:#e0b3a0}
.wchip.g-human b{color:var(--human)}
.wchip.g-auto b{color:var(--auto)}
.wchip.g-mixed b{color:var(--mixed)}

/* 章节 */
section{padding-top:34px}
h2{display:flex;gap:14px;align-items:baseline;font-size:24px;line-height:1.3;margin:0 0 18px;
  padding-bottom:10px;border-bottom:1px solid var(--line);font-weight:700}
.h2-no{font-family:var(--mono);font-size:15px;color:var(--yellow);background:var(--ink);
  padding:2px 8px;letter-spacing:.05em;transform:translateY(-2px);flex:0 0 auto}
.block{margin:22px 0}
h3{font-size:17.5px;margin:0 0 10px;font-weight:700;letter-spacing:-.005em}
p{margin:10px 0;max-width:76ch}
.lede{max-width:70ch;color:var(--ink2)}
.note{border-left:3px solid var(--yellow);background:#fbfaf2;padding:10px 14px;margin:12px 0;
  font-size:13.5px;color:#4a4535;max-width:78ch}
ul.list,ol.list{margin:8px 0;padding-left:22px;max-width:80ch}
ul.list li,ol.list li{margin:5px 0}
ul.sub{margin:5px 0 2px;padding-left:18px;font-size:13.5px;color:var(--ink2)}
.tw{overflow-x:auto;margin:12px 0;border:1px solid var(--line);background:var(--card)}
table{border-collapse:collapse;width:100%;min-width:520px;font-size:13.5px}
th,td{border-bottom:1px solid var(--line2);border-right:1px solid var(--line2);padding:9px 11px;
  text-align:left;vertical-align:top;word-break:break-word}
th{background:#f7f8f5;font-weight:600;font-size:12.5px;color:var(--ink2);letter-spacing:.02em}
tr:last-child td{border-bottom:none}
td:last-child,th:last-child{border-right:none}
tbody tr:hover{background:#fbfcfa}

/* 步骤卡 */
.step{background:var(--card);border:1px solid var(--line);margin:16px 0;padding:0}
.step-h{display:flex;align-items:center;gap:12px;padding:12px 16px;border-bottom:1px solid var(--line2);
  background:#fcfdfb;flex-wrap:wrap}
.step-no{font-family:var(--mono);font-size:13px;font-weight:600;background:var(--ink);color:#fff;
  padding:3px 8px;letter-spacing:.04em;flex:0 0 auto}
.step-h h3{margin:0;font-size:16.5px;flex:1 1 60%;min-width:0}
.chip{font-size:11.5px;padding:2px 8px;border:1px solid;white-space:nowrap;flex:0 0 auto}
.g-human .chip,.chip.g-human{color:var(--human);border-color:#dcae9b;background:#fdf1ec}
.g-auto .chip,.chip.g-auto{color:var(--auto);border-color:#a9c4d4;background:#eef4f8}
.g-mixed .chip,.chip.g-mixed{color:var(--mixed);border-color:#d6c08a;background:#fbf5e6}
.g-none .chip,.chip.g-none{color:var(--ink3);border-color:var(--line)}
.kv{display:grid;grid-template-columns:88px 1fr;gap:0;margin:0;padding:6px 16px 12px}
.kv dt{font-size:12.5px;color:var(--ink3);padding:7px 0;border-bottom:1px dotted var(--line2)}
.kv dd{margin:0;padding:7px 0 7px 6px;border-bottom:1px dotted var(--line2);font-size:14px}
.sub-line{display:block;font-size:13.5px;color:var(--ink2);padding-left:10px;border-left:2px solid var(--line2);margin:4px 0}
.step > .list,.step > .note,.step > .tw,.step > p{margin-left:16px;margin-right:16px}
.step > .list{padding-left:38px}
.step.g-human .step-no{background:var(--human)}
.step.g-mixed .step-no{background:var(--mixed)}
.step.g-auto .step-no{background:var(--auto)}

.mk{display:inline-block;font-size:10.5px;line-height:1.5;padding:0 3px;margin:0 1px;
  border:1px solid;vertical-align:1px;font-family:var(--sans)}
.mk-human{color:var(--human);border-color:#dcae9b;background:#fdf1ec}
.mk-auto{color:var(--auto);border-color:#a9c4d4;background:#eef4f8}

/* 工具条 */
.toolbar{position:sticky;top:0;z-index:10;background:rgba(243,244,242,.94);backdrop-filter:blur(6px);
  border-bottom:1px solid var(--line);margin:0 -40px;padding:9px 40px;display:flex;gap:14px;align-items:center}
.toolbar .hint{font-size:12px;color:var(--ink3)}
.tbtn{font-family:var(--sans);font-size:12.5px;border:1px solid var(--line);background:var(--card);
  padding:4px 10px;cursor:pointer;color:var(--ink2)}
.tbtn[aria-pressed="true"]{background:var(--ink);color:#fff;border-color:var(--ink)}
.hidden{display:none !important}
.dim{opacity:.34}

footer{margin-top:56px;padding-top:18px;border-top:1px solid var(--line);font-size:12.5px;color:var(--ink3)}
footer code{font-size:11.5px}

@media (max-width:768px){
  table{table-layout:auto !important;min-width:760px}
  .searchbox input{font-size:16px}
  .step-h{gap:8px}
  .step-h h3{flex-basis:100%}
}

@media (max-width:1024px){
  .rail{position:static;width:auto;flex-direction:row;flex-wrap:wrap;padding:14px}
  .brand{padding:0 14px 0 0;border:none}
  .nav{display:none}
  .searchbox{padding:0;flex:1 1 200px}
  .rail-foot{display:none}
  .main{margin-left:0;padding:0 18px 60px}
  .toolbar{margin:0 -18px;padding:8px 18px}
  .kpis{grid-template-columns:repeat(3,1fr)}
  .kpi{border-bottom:1px solid var(--line2)}
  .kv{grid-template-columns:1fr;padding:4px 14px 10px}
  .kv dt{padding-bottom:0;border-bottom:none}
  .kv dd{padding-top:2px}
  h2{font-size:20px}
}
</style>
</head>
<body>

<aside class="rail">
  <div class="brand">
    <b>SOP · 工作流</b>
    <span>从 0 到 1 项目自动流水线</span>
    <div class="ver"><i></i>%%VERSION%% · 源指纹 %%SHA%%</div>
  </div>
  <div class="searchbox">
    <input id="q" type="search" placeholder="搜步骤 / 卡点 / 规则…（按 / 聚焦）" autocomplete="off">
  </div>
  <nav class="nav" id="nav">%%TOC%%</nav>
  <div class="rail-foot">
    本页由 <code>scripts/sop_view.py</code> 从 <code>WORKFLOW_SOP.md</code> 生成<br>
    生成于 %%STAMP%%
  </div>
</aside>

<main class="main">
  <div class="toolbar">
    <button class="tbtn" id="onlyHuman" aria-pressed="false">只看停人的步骤</button>
    <span class="hint" id="hint">橙 = 停下来等你，蓝 = 机器自动过</span>
  </div>

  <header class="hero">
    <div class="eyebrow">Standard Operating Procedure</div>
    <h1>从 0 到 1 项目标准作业流程</h1>
    <p>每一步做什么、交什么、谁说了算。人工卡点只有橙色的那几处，其余全部由脚本判绿就往下走。</p>
    <div class="meta">
      <span>版本 <b>%%VERSION%%</b></span>
      <span>源文件指纹 <b>%%SHA%%</b></span>
      <span>生成 <b>%%STAMP%%</b></span>
    </div>
    <div class="kpis">%%KPI%%</div>
  </header>

  <div class="sec-title"><h2>三条路线 · 一张图</h2></div>
  %%ROUTE%%
  <div class="legend">
    <span class="lg-human"><i></i>人工卡点 · 必须停下来等你（橙色步骤）</span>
    <span class="lg-auto"><i></i>机器闸门 · 脚本判绿就往下走（蓝色步骤）</span>
  </div>

  <div class="sec-title"><h2>工位索引 · 点一下直达</h2></div>
  <div class="chips">%%CHIPS%%</div>

  %%BODY%%

  <footer>
    规则只有一处正文：<code>WORKFLOW_SOP.md</code>。本页是它的视图，改了 SOP 后重跑
    <code>py -3.11 scripts/sop_view.py</code> 即可刷新；<code>--check</code> 可检查本页是否落后。
  </footer>
</main>

<script>
(function(){
  var q = document.getElementById('q');
  var hint = document.getElementById('hint');
  var only = document.getElementById('onlyHuman');
  var items = Array.prototype.slice.call(document.querySelectorAll('.step[data-search], .wchip, tbody tr, .nav-i'));

  function raw(el){ return (el.getAttribute('data-search') || el.textContent || '').toLowerCase(); }

  function apply(){
    var term = (q.value || '').trim().toLowerCase();
    var shown = 0;
    items.forEach(function(el){
      var hit = !term || raw(el).indexOf(term) > -1;
      el.classList.toggle('hidden', !hit);
      if (hit) shown++;
    });
    if (term) hint.textContent = '命中 ' + shown + ' 项 / 共 ' + items.length + ' 项';
    else hint.textContent = '橙 = 停下来等你，蓝 = 机器自动过';
  }

  q.addEventListener('input', apply);
  document.addEventListener('keydown', function(e){
    if (e.key === '/' && document.activeElement !== q){ e.preventDefault(); q.focus(); }
    if (e.key === 'Escape'){ q.value=''; apply(); q.blur(); }
  });

  only.addEventListener('click', function(){
    var on = only.getAttribute('aria-pressed') === 'true';
    only.setAttribute('aria-pressed', String(!on));
    document.querySelectorAll('.step').forEach(function(s){
      var human = s.classList.contains('g-human') || s.classList.contains('g-mixed');
      s.classList.toggle('dim', !on && !human);
    });
    hint.textContent = (!on) ? '已淡化自动步骤，只突出停人的地方' : '橙 = 停下来等你，蓝 = 机器自动过';
  });

  var links = Array.prototype.slice.call(document.querySelectorAll('.nav-i'));
  var secs = links.map(function(a){ return document.querySelector(a.getAttribute('href')); }).filter(Boolean);
  if ('IntersectionObserver' in window){
    var io = new IntersectionObserver(function(es){
      es.forEach(function(en){
        if (!en.isIntersecting) return;
        links.forEach(function(l){ l.classList.toggle('on', l.getAttribute('href') === '#' + en.target.id); });
      });
    }, {rootMargin:'-10% 0px -80% 0px'});
    secs.forEach(function(s){ io.observe(s); });
  }
})();
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查网页是否落后于 SOP")
    args = ap.parse_args()

    if not SRC.exists():
        print(f"找不到 {SRC.name}")
        return 2
    md = SRC.read_text(encoding="utf-8")
    sha = hashlib.sha256(md.encode("utf-8")).hexdigest()[:8]

    if args.check:
        if not OUT.exists():
            print("🔴 还没有 SOP视图.html，请先跑一次生成")
            return 1
        old = OUT.read_text(encoding="utf-8")
        m = re.search(r"源指纹 ([0-9a-f]{8})", old)
        if not m or m.group(1) != sha:
            print("🔴 SOP视图.html 落后于 WORKFLOW_SOP.md，请重跑 py -3.11 scripts/sop_view.py")
            return 1
        print("🟢 SOP视图.html 与 SOP 同步")
        return 0

    page = build(md)
    OUT.write_text(page, encoding="utf-8")
    print(f"🟢 已生成 {OUT.name}（源指纹 {sha}，{OUT.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
