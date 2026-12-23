"""RPA 动作原语（L4 / T12 / D-31、D-33、D-36）。

9 种动作的真实执行都落在这里，engine 只负责顺序/重试/截图/记账：
  goto / click / type / wait / extract / loop / scroll / screenshot / assert

纪律：
- 等待一律显式等待（wait_for state=visible / networkidle），不使用裸 sleep（D-33）；
- 选择器按 loader.selector_candidates() 的 role > text > css 优先级逐个尝试，命中即用（D-36）；
- 三者都不命中 → ActionError（engine 捕获后重试，重试耗尽截图并终止）。
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

try:  # 宿主/镜像装了 playwright 才能跑；缺失时不炸 import（engine 会降级为 skipped）
    from playwright.sync_api import Error as PlaywrightError
except ImportError:  # pragma: no cover
    class PlaywrightError(Exception):  # type: ignore[no-redef]
        pass

from app.rpa.loader import selector_candidates


class ActionError(Exception):
    """动作执行失败（选择器不命中 / 断言失败 / 超时等）。"""


_VAR_RE = re.compile(r"\$\{(\w+)\}")


def subst(value: str, variables: dict | None) -> str:
    """把 "${keyword}" 这类占位替换为变量值；未知变量原样保留（不静默吞）。"""
    variables = variables or {}
    return _VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), value)


def _build(root, cand: dict):
    by = cand["by"]
    val = cand["selector"]
    if by == "css":
        return root.locator(val)
    if by == "text":
        return root.get_by_text(val)
    if by == "role":
        if cand.get("name"):
            return root.get_by_role(val, name=cand["name"])
        return root.get_by_role(val)
    raise ActionError(f"不支持的定位方式 by={by!r}")


def find(root, spec: dict, timeout_ms: int, *, state: str = "visible"):
    """按 role > text > css 依次尝试，返回第一个命中且满足 state 的 Locator.first。

    每个候选分到 timeout_ms / 候选数 的时间预算（总时长仍 ≈ timeout_ms）。
    """
    cands = selector_candidates(spec)
    per = max(200, int(timeout_ms / max(1, len(cands))))
    last_err: Exception | None = None
    for cand in cands:
        try:
            loc = _build(root, cand)
            loc = loc.first
            if state == "visible":
                loc.wait_for(state="visible", timeout=per)
            elif state == "attached":
                loc.wait_for(state="attached", timeout=per)
            elif state == "hidden":
                loc.wait_for(state="hidden", timeout=per)
            return loc
        except PlaywrightError as e:  # 该候选超时/不存在 → 试下一个候选
            last_err = e
            continue
    c = cands[-1]
    raise ActionError(
        f"selector not found: {c['by']}={c['selector']!r}（候选 {len(cands)} 个均未命中，"
        f"末次 {type(last_err).__name__ if last_err else 'n/a'}）"
    )


# ---------------------------------------------------------------- 9 种动作
def do_goto(page, url: str, timeout_ms: int, variables: dict | None = None) -> dict:
    target = subst(url, variables)
    resp = page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
    status = resp.status if resp is not None else None
    if status is not None and status >= 400:
        raise ActionError(f"goto HTTP {status}: {target}")
    return {"url": page.url, "http_status": status}


def do_click(page, root, spec: dict, timeout_ms: int, variables: dict | None = None) -> dict:
    loc = find(root, spec, timeout_ms)
    loc.click(timeout=timeout_ms)
    return {"clicked": True}


def do_type(page, root, payload: dict, timeout_ms: int, variables: dict | None = None) -> dict:
    loc = find(root, payload["selector"], timeout_ms)
    text = subst(payload.get("text", ""), variables)
    if payload.get("clear", True):
        loc.fill(text, timeout=timeout_ms)   # fill 自带清空，不用先 click 三次全选
    else:
        loc.press_sequentially(text, timeout=timeout_ms)
    return {"typed_len": len(text)}


def do_wait(page, root, payload: dict, timeout_ms: int, variables: dict | None = None) -> dict:
    if payload.get("mode") == "networkidle":
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
        return {"mode": "networkidle"}
    find(root, payload, timeout_ms)  # 显式等待可见（D-33：wait 只允许 selector / networkidle）
    return {"waited": "selector"}


def do_assert(page, root, payload: dict, timeout_ms: int, variables: dict | None = None) -> dict:
    expect = payload["expect"]
    if expect == "visible":
        find(root, payload, timeout_ms)
    elif expect == "hidden":
        find(root, payload, timeout_ms, state="hidden")
    elif expect == "exists":
        find(root, payload, timeout_ms, state="attached")
    elif expect == "text":
        loc = find(root, payload, timeout_ms)
        want = subst(payload.get("text", ""), variables)
        try:
            tag = (loc.evaluate("el => el.tagName") or "").lower()
        except PlaywrightError:
            tag = ""
        if tag in ("input", "textarea", "select"):
            got = (loc.input_value(timeout=timeout_ms) or "").strip()
        else:
            got = (loc.inner_text(timeout=timeout_ms) or "").strip()
        if want not in got:
            raise ActionError(f"assert text 失败: 期望包含 {want!r}，实际 {got[:80]!r}")
    else:  # pragma: no cover —— loader 已拦
        raise ActionError(f"未知 expect={expect!r}")
    return {"expect": expect}


def do_scroll(page, root, payload: dict, timeout_ms: int, variables: dict | None = None) -> dict:
    """滚动：times 是最大滚动次数（until 存在时到点即停），禁无限滚动。"""
    limit = int(payload.get("times") or 1)
    until = payload.get("until")
    scrolled = 0
    if until is None:
        for _ in range(limit):
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            scrolled += 1
        return {"scrolled": scrolled, "until_hit": None}
    cands = selector_candidates(until)
    for i in range(limit):
        # 先判一次：到底选择器已可见 → 不用再多滚
        if _any_visible(root, cands):
            return {"scrolled": scrolled, "until_hit": True}
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        scrolled += 1
        per = min(1000, max(200, int(timeout_ms / 5)))
        if _any_visible(root, cands, per):
            return {"scrolled": scrolled, "until_hit": True}
    return {"scrolled": scrolled, "until_hit": False}


def _any_visible(root, cands: list[dict], per: int = 150) -> bool:
    for cand in cands:
        try:
            _build(root, cand).first.wait_for(state="visible", timeout=per)
            return True
        except PlaywrightError:
            continue
    return False


def do_screenshot(page, run_dir, filename: str) -> dict:
    path = Path(run_dir) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(path), full_page=True)
    return {"screenshot": str(path)}


# ---------------------------------------------------------------- extract / loop
def read_field(root, fspec: dict, timeout_ms: int) -> str:
    """按字段规格读一个值。{self: true, attr?} 读 root 自身（循环元素），否则 find 子元素。"""
    if fspec.get("self"):
        loc = root
    else:
        loc = find(root, fspec, timeout_ms)
    attr = fspec.get("attr")
    if attr:
        val = loc.get_attribute(attr, timeout=timeout_ms)
    else:
        val = loc.inner_text(timeout=timeout_ms)
    return (val or "").strip()


def extract_fields(root, fields: dict, timeout_ms: int) -> dict:
    return {name: read_field(root, fspec, timeout_ms) for name, fspec in fields.items()}


def iter_elements(root, spec: dict, timeout_ms: int) -> list:
    """等选择器 attached 后列出全部命中的元素 Locator（0 个命中 → []，不报错，D-31）。"""
    try:
        find(root, spec, timeout_ms, state="attached")
    except ActionError:
        return []
    loc = _build(root, spec)
    return [loc.nth(i) for i in range(loc.count())]


def extract_loop(root, loop_spec: dict, fields: dict, timeout_ms: int) -> list[dict]:
    """对卡片列表遍历抽字段；空列表 → 返回 []（不报错，D-31）。"""
    out: list[dict] = []
    for card in iter_elements(root, loop_spec, timeout_ms):
        out.append(extract_fields(card, fields, timeout_ms))
    return out


def extract_single(root, fields: dict, timeout_ms: int) -> dict:
    return extract_fields(root, fields, timeout_ms)


def abs_url(base: str, href: str) -> str:
    if not href:
        return ""
    if href.startswith(("http://", "https://")):
        return href
    return urljoin(base, href)