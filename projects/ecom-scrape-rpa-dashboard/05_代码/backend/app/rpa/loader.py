"""RPA 流程 DSL 校验与版本入库（L4 / T11 / D-30、D-33）。

DSL 是 YAML，校验不通过直接抛 FlowValidationError —— 绝不打开浏览器（D-30）。
校验规则（与 docs/rpa_flow.md §2 一致，顺序即优先级）：
  1. 步骤类型 ∈ 9 种：goto / click / type / wait / extract / loop / scroll / screenshot / assert；
  2. assert 必须带 expect（visible / hidden / exists / text）；
  3. 每个选择器必须声明 by ∈ {role, text, css}（只给 css 字符串不给 by = 非法）；
  4. scroll 必须给 until（到底判定选择器）或 times（最大滚动次数），禁裸无限滚动；
  5. wait 只允许 selector 或 networkidle，不允许裸毫秒 sleep。
选择器优先级（D-36）：role > text > css —— selector_candidates() 按此排序，
主选择器 + fallbacks 一起排，运行时逐个尝试，命中即用。

版本入库（D-30）：yaml_hash 相同 → 版本不递增；内容变了 → version+1 插新行。
next_version() 是纯函数（可单测），register_flow() 只负责落库。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.config import BACKEND_ROOT, VALID_PLATFORMS

STEP_TYPES = ("goto", "click", "type", "wait", "extract", "loop", "scroll", "screenshot", "assert")
BY_TYPES = ("role", "text", "css")
BY_PRIORITY = {"role": 0, "text": 1, "css": 2}
ASSERT_EXPECTS = ("visible", "hidden", "exists", "text")
WAIT_NETWORKIDLE = "networkidle"
MAX_SCROLL_TIMES = 50
FLOWS_DIR = BACKEND_ROOT / "flows"

# 允许出现在任意 dict 型步骤载荷里的执行调优键（不属于 DSL 动作本身）
_TUNING_KEYS = ("timeout_ms", "retries")


class FlowValidationError(ValueError):
    """DSL 校验失败：CLI 退出码 2，不启动浏览器、不发任何请求。"""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("RPA DSL 校验失败: " + "; ".join(self.errors))


@dataclass
class Flow:
    name: str
    version: int
    steps: list
    yaml_text: str
    yaml_hash: str
    path: str = ""
    platform: str = "mock"
    description: str = ""
    defaults: dict = field(default_factory=dict)


# ---------------------------------------------------------------- 选择器
def _validate_selector(spec, where: str, errors: list[str], *, allow_self: bool = False) -> dict | None:
    """校验并归一化选择器节点 → {by, selector, attr?, name?, fallbacks?}。

    allow_self=True 仅用于 extract.fields：`{self: true, attr: data-sku}` 表示读循环元素自身。
    """
    if isinstance(spec, dict) and spec.get("self") is True and allow_self:
        if spec.get("selector") or spec.get("by"):
            errors.append(f"{where}: self 字段不应再写 selector/by")
            return None
        out = {"self": True}
        if spec.get("attr"):
            out["attr"] = str(spec["attr"])
        return out
    if isinstance(spec, str):
        # 只给 "li.gl-item" 不给 by：校验拒绝（D-30 select.by 必填）
        errors.append(f"{where}: 选择器缺少 by（须 ∈ {list(BY_TYPES)}）")
        return None
    if not isinstance(spec, dict):
        errors.append(f"{where}: 选择器必须是映射（含 by 与 selector）")
        return None
    by = str(spec.get("by", "")).strip().lower()
    if by not in BY_TYPES:
        errors.append(f"{where}: by={spec.get('by')!r} 非法，须 ∈ {list(BY_TYPES)}")
        return None
    val = spec.get("selector", spec.get("value"))
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{where}: 选择器必须给非空字符串 selector")
        return None
    out: dict = {"by": by, "selector": val.strip()}
    if spec.get("attr"):
        out["attr"] = str(spec["attr"])
    if spec.get("name"):
        out["name"] = str(spec["name"])  # role 的可选 accessible name
    fbs = spec.get("fallbacks") or []
    if not isinstance(fbs, list):
        errors.append(f"{where}.fallbacks: 必须是列表")
        return None
    norm_fb = []
    for j, fb in enumerate(fbs):
        fb_norm = _validate_selector(fb, f"{where}.fallbacks[{j}]", errors)
        if fb_norm is not None:
            norm_fb.append(fb_norm)
    if norm_fb:
        out["fallbacks"] = norm_fb
    return out


def selector_candidates(spec: dict) -> list[dict]:
    """主选择器 + fallbacks 按优先级 role > text > css 排序（D-36）。稳定排序保留声明顺序。"""
    cands = [spec] + list(spec.get("fallbacks") or [])
    return sorted(cands, key=lambda c: BY_PRIORITY.get(str(c.get("by", "")).lower(), 99))


# ---------------------------------------------------------------- 步骤
def _check_tuning(payload: dict, where: str, errors: list[str]) -> None:
    if "timeout_ms" in payload and not (isinstance(payload["timeout_ms"], int) and payload["timeout_ms"] > 0):
        errors.append(f"{where}.timeout_ms: 必须是正整数毫秒")
    if "retries" in payload and not (isinstance(payload["retries"], int) and 0 <= payload["retries"] <= 5):
        errors.append(f"{where}.retries: 必须是 0~5 的整数")


def _validate_step(step, where: str, errors: list[str]) -> dict | None:
    if not isinstance(step, dict):
        errors.append(f"{where}: 步骤必须是映射（形如 - goto: \"...\"）")
        return None
    keys = [k for k in step.keys() if k not in _TUNING_KEYS]
    if len(keys) != 1:
        errors.append(f"{where}: 每步必须是单一动作键（∈ {list(STEP_TYPES)}），实际 {keys}")
        return None
    action = keys[0]
    payload = step[action]
    if action not in STEP_TYPES:
        errors.append(f"{where}: 未知动作 {action!r}（须 ∈ {list(STEP_TYPES)}）")
        return None

    if action == "goto":
        if not isinstance(payload, str) or not payload.strip():
            errors.append(f"{where}.goto: 必须是非空 URL 字符串")
            return None
        return {"goto": payload.strip()}

    if action == "screenshot":
        if not isinstance(payload, str) or not payload.strip():
            errors.append(f"{where}.screenshot: 必须是非空文件名")
            return None
        name = payload.strip()
        if Path(name).name != name:
            errors.append(f"{where}.screenshot: 只允许文件名，不允许路径（{name!r}）")
            return None
        return {"screenshot": name}

    if action == "click":
        # 允许写法不完整（字符串/缺 by）时也给出「缺少 by」的明确报错
        sel = _validate_selector(payload, f"{where}.click", errors)
        if sel is None:
            return None
        return {"click": sel}

    if action == "wait" and isinstance(payload, str):
        if payload.strip() == WAIT_NETWORKIDLE:
            return {"wait": {"mode": WAIT_NETWORKIDLE}}
        errors.append(f"{where}.wait: 只允许 selector 或 networkidle（实际 {payload!r}；禁裸毫秒 sleep）")
        return None
    if action == "wait" and isinstance(payload, (int, float)) and not isinstance(payload, bool):
        errors.append(f"{where}.wait: 不允许裸毫秒 sleep，只允许 selector 或 networkidle（D-33）")
        return None

    if not isinstance(payload, dict):
        # click/type/wait/extract/loop/scroll/assert 的载荷必须是映射
        errors.append(f"{where}.{action}: 载荷必须是映射")
        return None
    _check_tuning(payload, f"{where}.{action}", errors)

    if action == "click":
        sel = _validate_selector(payload, f"{where}.click", errors)
        if sel is None:
            return None
        return {"click": sel}

    if action == "type":
        sel = _validate_selector(payload.get("selector"), f"{where}.type.selector", errors)
        text = payload.get("text", payload.get("value"))
        if not isinstance(text, str):
            errors.append(f"{where}.type: 必须给 text（要输入的字符串，可含 ${{变量}}）")
            return None
        if sel is None:
            return None
        out = {"selector": sel, "text": text, "clear": bool(payload.get("clear", True))}
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"type": out}

    if action == "wait":
        if payload.get("mode") == WAIT_NETWORKIDLE or payload.get("networkidle") is True:
            out = {"mode": WAIT_NETWORKIDLE}
            for k in _TUNING_KEYS:
                if k in payload:
                    out[k] = payload[k]
            return {"wait": out}
        if "ms" in payload or ("selector" not in payload and any(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in payload.values())):
            errors.append(f"{where}.wait: 不允许裸毫秒 sleep，只允许 selector 或 networkidle（D-33）")
            return None
        sel = _validate_selector(payload, f"{where}.wait", errors)
        if sel is None:
            return None
        out = dict(sel)
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"wait": out}

    if action == "assert":
        sel = _validate_selector(payload, f"{where}.assert", errors)
        expect = payload.get("expect")
        if expect not in ASSERT_EXPECTS:
            errors.append(f"{where}.assert: 必须带 expect ∈ {list(ASSERT_EXPECTS)}（实际 {expect!r}）")
            return None
        if sel is None:
            return None
        out = dict(sel)
        out["expect"] = expect
        if expect == "text":
            if not isinstance(payload.get("text"), str) or not payload["text"]:
                errors.append(f"{where}.assert: expect=text 时必须给 text")
                return None
            out["text"] = payload["text"]
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"assert": out}

    if action == "scroll":
        until_raw = payload.get("until")
        times = payload.get("times")
        if until_raw is None and times is None:
            errors.append(f"{where}.scroll: 必须给 until 或 times，禁裸无限滚动")
            return None
        if until_raw is not None:
            by = payload.get("by")
            if by is None:
                errors.append(f"{where}.scroll: 给 until 时必须同时给 by ∈ {list(BY_TYPES)}")
                return None
            until_sel = _validate_selector(
                {"by": by, "selector": until_raw, "fallbacks": payload.get("fallbacks") or []},
                f"{where}.scroll.until", errors,
            )
        else:
            until_sel = None
        if times is not None:
            if not (isinstance(times, int) and not isinstance(times, bool) and 1 <= times <= MAX_SCROLL_TIMES):
                errors.append(f"{where}.scroll.times: 必须是 1~{MAX_SCROLL_TIMES} 的整数")
                return None
        if until_raw is not None and until_sel is None:
            return None
        out = {"until": until_sel, "times": times or (MAX_SCROLL_TIMES if until_sel else None)}
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"scroll": out}

    if action == "extract":
        loop_sel = None
        if payload.get("loop") is not None:
            loop_sel = _validate_selector(payload.get("loop"), f"{where}.extract.loop", errors)
            if loop_sel is None:
                return None
        fields_raw = payload.get("fields")
        if not isinstance(fields_raw, dict) or not fields_raw:
            errors.append(f"{where}.extract: 必须给非空 fields 映射")
            return None
        fields = {}
        for fname, fspec in fields_raw.items():
            norm = _validate_selector(fspec, f"{where}.extract.fields.{fname}", errors, allow_self=True)
            if norm is not None:
                fields[str(fname)] = norm
        as_name = payload.get("as")
        if loop_sel is not None and (not isinstance(as_name, str) or not as_name.strip()):
            errors.append(f"{where}.extract: 带 loop 时必须给 as（如 items[]）")
            return None
        out = {"as": as_name.strip() if isinstance(as_name, str) and as_name.strip() else None,
               "loop": loop_sel, "fields": fields}
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"extract": out}

    if action == "loop":
        loop_raw = payload.get("loop") if "loop" in payload else payload.get("selector")
        if isinstance(loop_raw, str) and payload.get("by"):
            # 简写：loop: {selector: "div.item-card", by: css, steps: [...]}
            loop_raw = {"selector": loop_raw, "by": payload.get("by"),
                        "fallbacks": payload.get("fallbacks") or []}
        sel = _validate_selector(loop_raw, f"{where}.loop", errors)
        sub = payload.get("steps")
        if not isinstance(sub, list) or not sub:
            errors.append(f"{where}.loop: 必须给非空 steps 列表")
            return None
        sub_norm = []
        for j, s in enumerate(sub, start=1):
            n = _validate_step(s, f"{where}.loop.steps[{j}]", errors)
            if n is not None:
                sub_norm.append(n)
        if sel is None:
            return None
        as_name = payload.get("as") or "items"
        if not isinstance(as_name, str) or not as_name.strip():
            errors.append(f"{where}.loop.as: 必须是非空字符串")
            return None
        out = {"selector": sel, "as": as_name.strip(), "steps": sub_norm}
        for k in _TUNING_KEYS:
            if k in payload:
                out[k] = payload[k]
        return {"loop": out}

    # 理论到不了（STEP_TYPES 已枚举完）
    errors.append(f"{where}: 未处理的动作 {action!r}")
    return None


# ---------------------------------------------------------------- 流程
def validate_flow(doc, *, yaml_text: str = "", path: str = "") -> Flow:
    """校验一份 YAML 流程文档 → Flow（失败抛 FlowValidationError，含全部错误）。"""
    errors: list[str] = []
    if not isinstance(doc, dict):
        raise FlowValidationError(["流程顶层必须是映射（name/version/steps）"])
    name = doc.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("name: 必须是非空字符串")
        name = ""
    version = doc.get("version", 1)
    if not (isinstance(version, int) and version >= 1):
        errors.append("version: 必须是 ≥1 的整数")
        version = 1
    platform = str(doc.get("platform", "mock")).lower()
    if platform not in VALID_PLATFORMS:
        errors.append(f"platform={platform!r} 非法，须 ∈ {sorted(VALID_PLATFORMS)}")
    defaults = doc.get("defaults") or {}
    if not isinstance(defaults, dict):
        errors.append("defaults: 必须是映射")
        defaults = {}
    for k in ("timeout_ms", "retries"):
        if k in defaults and not isinstance(defaults[k], int):
            errors.append(f"defaults.{k}: 必须是整数")
    steps_raw = doc.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        errors.append("steps: 必须是非空步骤列表")
        steps_raw = []
    steps = []
    for i, s in enumerate(steps_raw, start=1):
        norm = _validate_step(s, f"steps[{i}]", errors)
        if norm is not None:
            steps.append(norm)
    if errors:
        raise FlowValidationError(errors)
    if not yaml_text:
        yaml_text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=True)
    yaml_hash = hashlib.sha1(yaml_text.encode("utf-8")).hexdigest()
    return Flow(name=name.strip(), version=version, steps=steps, yaml_text=yaml_text,
                yaml_hash=yaml_hash, path=path, platform=platform,
                description=str(doc.get("description", "")), defaults=defaults)


def resolve_flow_path(name_or_path: str | Path) -> Path:
    """流程名 → flows/<name>.yaml；也接受直接路径。找不到抛 FileNotFoundError。"""
    p = Path(name_or_path)
    if p.exists() and p.is_file():
        return p
    candidates = []
    if not str(name_or_path).endswith((".yaml", ".yml")):
        candidates.append(FLOWS_DIR / f"{name_or_path}.yaml")
    candidates.append(FLOWS_DIR / str(name_or_path))
    candidates.append(FLOWS_DIR / f"{name_or_path}.yaml")
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    raise FileNotFoundError(f"找不到 RPA 流程 {name_or_path!r}（查找目录 {FLOWS_DIR}）")


def load_flow(name_or_path: str | Path) -> Flow:
    """读 YAML → 校验 → Flow（校验失败抛 FlowValidationError，不打开浏览器）。"""
    path = resolve_flow_path(name_or_path)
    yaml_text = path.read_text(encoding="utf-8")
    try:
        doc = yaml.safe_load(yaml_text)
    except yaml.YAMLError as e:
        raise FlowValidationError([f"YAML 语法错误: {e}"])
    return validate_flow(doc, yaml_text=yaml_text, path=str(path))


# ---------------------------------------------------------------- 版本入库（D-30）
def next_version(latest_version: int | None, latest_hash: str | None, flow: Flow) -> tuple[int, bool]:
    """纯函数：给定库里最新版本的 (version, yaml_hash) → (应写入版本号, 是否需要插入新行)。

    - 无历史 → 用流程自带 version（首次入库）；
    - 内容 hash 相同 → 版本不递增（unchanged，不插新行）；
    - 内容变了 → latest_version + 1。
    """
    if latest_version is None:
        return int(flow.version), True
    if latest_hash == flow.yaml_hash:
        return int(latest_version), False
    return int(latest_version) + 1, True


def register_flow(flow: Flow) -> dict:
    """写 rpa_flow 版本（最新启用版本生效）。返回 {id, version, created, unchanged}。"""
    from app import db

    rows = db.query(
        "SELECT id, version, yaml_hash FROM rpa_flow WHERE name=%(n)s ORDER BY version DESC LIMIT 1",
        {"n": flow.name}, pool="rw",
    )
    latest = rows[0] if rows else None
    version, need_insert = next_version(
        int(latest["version"]) if latest else None,
        latest["yaml_hash"] if latest else None,
        flow,
    )
    if not need_insert:
        return {"id": int(latest["id"]), "version": int(latest["version"]),
                "created": False, "unchanged": True}
    flow_id = db.execute(
        "INSERT INTO rpa_flow (name, version, yaml, yaml_hash, enabled) VALUES (%s,%s,%s,%s,1)",
        (flow.name, version, flow.yaml_text, flow.yaml_hash),
    )
    # 只有最新版本是启用版本（历史版本保留可审计，enabled=0）
    db.execute("UPDATE rpa_flow SET enabled=0 WHERE name=%s AND id<>%s", (flow.name, flow_id))
    return {"id": int(flow_id), "version": version, "created": True, "unchanged": False}


def flow_digest(flow: Flow) -> str:
    """调试/测试用：规范化步骤 JSON 摘要。"""
    return hashlib.sha1(json.dumps(flow.steps, ensure_ascii=False, sort_keys=True)
                        .encode("utf-8")).hexdigest()