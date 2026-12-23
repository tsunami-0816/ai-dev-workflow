"""RPA 执行引擎（L4 / T12~T14 / D-29、D-31、D-32、D-34、D-35、D-38）。

顺序执行 DSL 步骤：每步 timeout（默认 15s）+ retries（默认 2，即最多跑 3 次）；
失败重试耗尽 → 截图 data/rpa_run/<run_id>/step_<n>_fail.png + 上下文快照
step_<n>_fail.json（URL / 可见文本前 500 字）→ 写 rpa_run(status=failed) → 终止。
成功 → 写 rpa_run(status=ok, steps_ok=steps_total) + steps.json（每步耗时/尝试次数）。

抽取结果落库：只走 collect_job.write_rpa_stg → STG_UPSERT_SQL（与 L3 commit_page 同一写入函数），
stg_price_item.run_id 用 RPA_STG_RUN_ID_BASE + rpa_run.id 命名空间，避免与 task_run.id 撞号；
绝不写 price_snapshot（ADR-10，唯一写入口在 clean/pipeline.py）。

execute_steps() 不碰 DB / 不启动浏览器，测试可直接拿 Playwright page 驱动（tests/test_rpa_dsl.py）。
"""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import datetime
from pathlib import Path

from app.config import log_event, now_cn, settings, today_cn
from app.rpa import actions as act
from app.rpa.actions import ActionError
from app.rpa.loader import FlowValidationError, load_flow, register_flow

DEFAULT_TIMEOUT_MS = 15000
DEFAULT_RETRIES = 2
RPA_STG_RUN_ID_BASE = 100_000_000  # stg_price_item.run_id 命名空间（rpa_run.id = run_id - BASE）


@dataclass
class StepOutcome:
    ok: bool
    steps_ok: int
    steps_total: int
    failed_step: int | None = None
    error: str | None = None
    variables: dict = field(default_factory=dict)
    steps_log: list = field(default_factory=list)
    screenshot: str | None = None


def _var_key(as_name: str) -> str:
    return as_name[:-2] if as_name.endswith("[]") else as_name


# ---------------------------------------------------------------- 单步执行
def _exec_action(page, step: dict, ctx: dict, root, timeout_ms: int) -> dict:
    action, payload = next(iter(step.items()))
    root = root if root is not None else page
    variables = ctx["variables"]
    if action == "goto":
        return act.do_goto(page, payload, timeout_ms, variables)
    if action == "click":
        return act.do_click(page, root, payload, timeout_ms, variables)
    if action == "type":
        return act.do_type(page, root, payload, timeout_ms, variables)
    if action == "wait":
        return act.do_wait(page, root, payload, timeout_ms, variables)
    if action == "assert":
        return act.do_assert(page, root, payload, timeout_ms, variables)
    if action == "scroll":
        return act.do_scroll(page, root, payload, timeout_ms, variables)
    if action == "screenshot":
        return act.do_screenshot(page, ctx["run_dir"], payload)
    if action == "extract":
        if payload["loop"] is not None:
            items = act.extract_loop(root, payload["loop"], payload["fields"], timeout_ms)
            variables[_var_key(payload["as"])] = items
            return {"items": len(items)}
        rec = act.extract_single(root, payload["fields"], timeout_ms)
        key = _var_key(payload["as"] or "result")
        variables[key] = rec
        return {"fields": len(rec), "record": rec}
    if action == "loop":
        collected: list[dict] = []
        last_extract: dict = {}
        for child in act.iter_elements(root, payload["selector"], timeout_ms):
            last_extract = {}
            for sub in payload["steps"]:
                res = _exec_action(page, sub, ctx, child, timeout_ms)
                if next(iter(sub)) == "extract":
                    last_extract = res.get("record", last_extract)
            if last_extract:
                collected.append(last_extract)
        variables[_var_key(payload["as"])] = collected
        return {"items": len(collected)}
    raise ActionError(f"未处理的动作 {action!r}")


def _exec_once(page, step: dict, ctx: dict, timeout_ms: int) -> dict:
    """顶层步骤执行：root=page（loop 内子步骤由 _exec_action 直接对子元素执行）。"""
    return _exec_action(page, step, ctx, None, timeout_ms)


def _run_with_retries(page, step: dict, ctx: dict, timeout_ms: int, retries: int) -> int:
    attempts = 0
    last_err: Exception | None = None
    for _ in range(retries + 1):
        attempts += 1
        try:
            _exec_once(page, step, ctx, timeout_ms)
            return attempts
        except Exception as e:  # noqa: BLE001 —— Playwright 错误类型多，统一按失败重试
            last_err = e
    raise ActionError(f"重试 {retries} 次后仍失败: {type(last_err).__name__}: {last_err}")


# ---------------------------------------------------------------- 步骤序列（不碰 DB）
def execute_steps(page, steps: list[dict], run_dir, variables: dict | None = None,
                  timeout_ms: int = DEFAULT_TIMEOUT_MS, retries: int = DEFAULT_RETRIES) -> StepOutcome:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    ctx = {"run_dir": run_dir, "variables": dict(variables or {}), "steps": []}
    steps_ok = 0
    for idx, step in enumerate(steps, start=1):
        action, payload = next(iter(step.items()))
        t_ms = int(payload.get("timeout_ms", timeout_ms)) if isinstance(payload, dict) else timeout_ms
        r = int(payload.get("retries", retries)) if isinstance(payload, dict) else retries
        t0 = time.monotonic()
        try:
            attempts = _run_with_retries(page, step, ctx, t_ms, r)
            elapsed = int((time.monotonic() - t0) * 1000)
            ctx["steps"].append({"step": idx, "action": action, "status": "ok",
                                 "attempts": attempts, "elapsed_ms": elapsed})
            steps_ok += 1
            continue
        except Exception as e:  # noqa: BLE001
            elapsed = int((time.monotonic() - t0) * 1000)
            err = f"{type(e).__name__}: {e}"
            ctx["steps"].append({"step": idx, "action": action, "status": "failed",
                                 "attempts": r + 1, "elapsed_ms": elapsed, "error": err[:500]})
            shot_path, snap_path = _capture_failure(page, run_dir, idx, action, err)
            return StepOutcome(ok=False, steps_ok=steps_ok, steps_total=len(steps),
                               failed_step=idx, error=f"step {idx} ({action}) failed: {err[:500]}",
                               variables=ctx["variables"], steps_log=ctx["steps"],
                               screenshot=shot_path)
    return StepOutcome(ok=True, steps_ok=steps_ok, steps_total=len(steps),
                       variables=ctx["variables"], steps_log=ctx["steps"])


def _capture_failure(page, run_dir: Path, idx: int, action: str, err: str) -> tuple[str | None, str | None]:
    """失败取证：截图 step_<n>_fail.png + 上下文快照 step_<n>_fail.json（D-34）。"""
    shot = run_dir / f"step_{idx}_fail.png"
    snap = run_dir / f"step_{idx}_fail.json"
    shot_ok = False
    try:
        page.screenshot(path=str(shot), full_page=True)
        shot_ok = True
    except Exception as e:  # noqa: BLE001 —— 截图目录不可写 → 记 WARN 不吞失败（D-34）
        log_event("rpa", level="warn", event="FAIL_SCREENSHOT_ERROR", step=idx, error=str(e)[:200])
    try:
        url = ""
        text = ""
        try:
            url = page.url
        except Exception:  # noqa: BLE001
            pass
        try:
            text = (page.inner_text("body") or "")[:500]
        except Exception:  # noqa: BLE001
            pass
        snap.write_text(json.dumps({
            "step": idx, "action": action, "url": url, "visible_text": text,
            "error": err[:500], "captured_at": now_cn().isoformat(timespec="seconds"),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log_event("rpa", level="warn", event="FAIL_CONTEXT_ERROR", step=idx, error=str(e)[:200])
        snap = None
    return (str(shot) if shot_ok else None), (str(snap) if snap else None)


# ---------------------------------------------------------------- 故障注入（D-38）
def inject_selector_fault(steps: list[dict]) -> tuple[list[dict], int]:
    """把第一个 wait(selector)/assert 步骤的选择器换成不存在的值（不改原 flow）。

    注入步骤 timeout 压到 1500ms / retries=1：只为快速产失败截图取证，不影响其他步骤的 15s 默认。
    """
    steps = copy.deepcopy(steps)
    for i, step in enumerate(steps, start=1):
        action, payload = next(iter(step.items()))
        if action == "wait" and payload.get("mode") != "networkidle":
            payload.pop("fallbacks", None)
            payload.update({"by": "css", "selector": "#__rpa_injected_fault__",
                            "timeout_ms": 1500, "retries": 1})
            return steps, i
        if action == "assert":
            payload.pop("fallbacks", None)
            payload.update({"by": "css", "selector": "#__rpa_injected_fault__",
                            "timeout_ms": 1500, "retries": 1})
            return steps, i
    raise FlowValidationError(["inject-fault selector: 流程中没有 wait(selector) 或 assert 步骤可注入"])


# ---------------------------------------------------------------- 抽取结果 → RawItem（8 字段同构）
def items_to_raw_items(items: list[dict], platform: str, base_url: str, page_url: str = "") -> list:
    from app.adapters.base import url_fingerprint
    from app.clean.normalize import parse_price, parse_sales
    from app.models import RawItem

    now = now_cn()
    out = []
    for it in items:
        sku = str(it.get("sku_id", "") or "").strip()
        title = str(it.get("title", "") or "").strip()
        if not sku or not title:
            continue  # 同 L3：坏 SKU 不进 stg
        price_text = str(it.get("price_text", it.get("price", "")) or "").strip()
        sales_text = str(it.get("sales_text", it.get("sales", "")) or "").strip()
        href = str(it.get("url", "") or "").strip()
        url = act.abs_url(page_url or base_url, href) if href else ""
        out.append(RawItem(
            platform=platform, sku_id=sku[:64], title=title,
            shop=str(it.get("shop", "") or "")[:128], url=url[:512],
            url_hash=url_fingerprint(url) if url else "",
            raw_price_text=price_text[:64] or None, price=parse_price(price_text),
            raw_sales_text=sales_text[:64] or None, sales_num=parse_sales(sales_text),
            crawled_at=now,
        ))
    return out


# ---------------------------------------------------------------- 一次完整运行（CLI 入口）
def run_flow(flow: str, inject_fault: str | None = None, keyword: str | None = None,
             date: str | None = None, base_url: str | None = None,
             timeout_ms: int | None = None, retries: int | None = None,
             headless: bool = True) -> dict:
    """执行一个 RPA 流程：校验 → 写 rpa_flow 版本 → 跑浏览器 → 写 rpa_run → 抽取结果入 stg。"""
    from app import db

    s0 = settings()
    if s0.disable_rpa == 1:
        # D-08 / Q-009：DISABLE_RPA=1 降级开关消费点——跳过 RPA 补采（不写库、不开浏览器），记日志明示
        log_event("rpa", level="warn", event="RPA_DISABLED", flow=flow,
                  hint="DISABLE_RPA=1，跳过 RPA 补采（L2 主链路不受影响）")
        return {"rpa_run_id": None, "flow": flow, "status": "skipped",
                "error": "DISABLE_RPA=1：RPA 补采已禁用（降级开关）"}

    f = load_flow(flow)  # 校验失败 → FlowValidationError（不写库、不开浏览器）
    steps = f.steps
    fault_info = None
    if inject_fault:
        if inject_fault != "selector":
            raise FlowValidationError([f"未知 inject-fault={inject_fault!r}（目前支持 selector）"])
        steps, fault_idx = inject_selector_fault(f.steps)
        fault_info = {"type": "selector", "step": fault_idx}

    reg = register_flow(f)
    s = settings()
    default_timeout = int(timeout_ms or f.defaults.get("timeout_ms", DEFAULT_TIMEOUT_MS))
    default_retries = int(retries if retries is not None else f.defaults.get("retries", DEFAULT_RETRIES))
    try:
        captured = datetime.strptime(date, "%Y-%m-%d").date() if date else today_cn()
    except ValueError:
        raise FlowValidationError([f"date={date!r} 不是 YYYY-MM-DD"])

    started = now_cn()
    run_id = int(db.execute(
        "INSERT INTO rpa_run (flow_id, status, steps_total, steps_ok, started_at) "
        "VALUES (%s,%s,%s,0,%s)",
        (reg["id"], "running", len(steps), started),
    ))
    run_dir = s.rpa_dir / f"run_{run_id:06d}"
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "steps.json"
    variables = {
        "keyword": keyword if keyword is not None else "超薄",
        "date": captured.isoformat(),
        "base_url": (base_url or s.mock_site_url).rstrip("/"),
    }
    result = {
        "rpa_run_id": run_id, "flow": f.name, "flow_id": reg["id"],
        "flow_version": reg["version"], "flow_created": reg["created"],
        "status": "failed", "steps_total": len(steps), "steps_ok": 0,
        "screenshot_dir": str(run_dir), "log_path": str(log_path),
        "items": 0, "stg_written": 0, "error": None, "inject_fault": fault_info,
    }

    def _write_log(records: list) -> None:
        try:
            log_path.write_text(json.dumps({
                "run_id": run_id, "flow": f.name, "flow_version": reg["version"],
                "records": records,
            }, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        except OSError as e:
            log_event("rpa", level="warn", event="RPA_LOG_WRITE_ERROR", run_id=run_id, error=str(e)[:200])

    def _finish(status: str, steps_ok: int, error: str | None) -> None:
        db.execute(
            "UPDATE rpa_run SET status=%s, steps_ok=%s, screenshot_dir=%s, log_path=%s, "
            "error=%s, finished_at=%s WHERE id=%s",
            (status, steps_ok, str(run_dir), str(log_path),
             error[:1000] if error else None, now_cn(), run_id),
        )

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        result.update(status="skipped", error=f"playwright 未安装，跳过当日 RPA 补采: {e}")
        _finish("failed", 0, result["error"])
        _write_log([])
        log_event("rpa", level="error", event="PLAYWRIGHT_MISSING", run_id=run_id, error=str(e)[:300])
        return result

    pw = None
    browser = None
    try:
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=headless)
        except Exception as e:  # noqa: BLE001 —— Chromium 起不来：跳过当日 RPA 补采，L2 主链路不受影响
            result.update(status="skipped", error=(
                f"Chromium 启动失败（跳过当日 RPA 补采，L2 主链路不受影响）: {type(e).__name__}: {e}"[:1000]))
            _finish("failed", 0, result["error"])
            _write_log([])
            log_event("rpa", level="error", event="BROWSER_LAUNCH_FAILED", run_id=run_id, error=result["error"])
            return result

        context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(default_timeout)
        outcome = execute_steps(page, steps, run_dir, variables, default_timeout, default_retries)
        _write_log(outcome.steps_log)

        items_raw = outcome.variables.get("items") or []
        stg_written = 0
        if outcome.ok and items_raw:
            page_url = ""
            try:
                page_url = page.url
            except Exception:  # noqa: BLE001
                pass
            raw_items = items_to_raw_items(items_raw, f.platform, variables["base_url"], page_url)
            (run_dir / "items.json").write_text(
                json.dumps(items_raw, ensure_ascii=False, indent=1), encoding="utf-8")
            from app.jobs.collect_job import write_rpa_stg

            stg_written = write_rpa_stg(RPA_STG_RUN_ID_BASE + run_id, f.platform, raw_items, captured)

        status = "ok" if outcome.ok else "failed"
        result.update(status=status, steps_ok=outcome.steps_ok, items=len(items_raw),
                      stg_written=stg_written, error=outcome.error,
                      failed_step=outcome.failed_step, fail_screenshot=outcome.screenshot)
        _finish(status, outcome.steps_ok, outcome.error)
        log_event("rpa", level="info" if outcome.ok else "error", event="RPA_DONE",
                  run_id=run_id, flow=f.name, flow_version=reg["version"], status=status,
                  steps_ok=outcome.steps_ok, steps_total=len(steps), items=len(items_raw),
                  stg_written=stg_written, inject_fault=(fault_info or {}).get("type"),
                  error=outcome.error)
        return result
    except Exception as e:  # noqa: BLE001 —— 引擎自身异常也要把 rpa_run 判 failed 并留痕
        err = f"{type(e).__name__}: {e}"[:1000]
        result.update(status="failed", error=err)
        try:
            _finish("failed", result["steps_ok"], err)
        except Exception as db_err:  # noqa: BLE001
            log_event("rpa", level="error", event="RPA_RUN_UPDATE_FAILED", run_id=run_id, error=str(db_err)[:300])
        log_event("rpa", level="error", event="RPA_CRASH", run_id=run_id, error=err)
        return result
    finally:
        try:
            if browser is not None:
                browser.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:  # noqa: BLE001
            pass