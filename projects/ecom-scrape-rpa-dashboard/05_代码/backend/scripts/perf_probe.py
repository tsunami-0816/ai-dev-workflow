# -*- coding: utf-8 -*-
"""首屏性能探针（T30 / D-81 / C10）：N 次冷缓存访问 → fetchStart → data-ready → P95。

口径：
  1. 每次用全新 browser context（空 HTTP 缓存 = 冷缓存），打开看板页面（默认 5187 平台对比页）。
  2. 前端打点：useViewData 在数据装载完成（ready/empty/error）且 DOM 更新后写
     window.__dataReadyAt = performance.now()（见 frontend/src/composables/useViewData.ts）。
  3. 取本次页面中最早一条 `/api/` 资源（fetch/xhr）的 PerformanceResourceTiming.fetchStart，
     单次耗时 = __dataReadyAt - fetchStart（ms）。
  4. P95 = 排序后第 ceil(0.95*n) 个值（最近秩法）。
打点缺失（无 /api/ 请求记录或 __dataReadyAt 未写入）→ 直接报错退出码 2，绝不返回假数据。

用法（在 backend 目录或任意目录用绝对路径）：
  py -3.11 scripts/perf_probe.py
  py -3.11 scripts/perf_probe.py --url http://127.0.0.1:5187/#/compare --runs 10
  py -3.11 scripts/perf_probe.py --runs 10 --threshold-ms 1500 --json-out data/reports/perf_probe.json

退出码：0 P95 ≤ 阈值；1 P95 > 阈值（C10 红线 WARN）；2 打点缺失/参数错/页面加载失败；3 未装 playwright 或浏览器内核。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:5187/#/compare"
DEFAULT_RUNS = 10
DEFAULT_THRESHOLD_MS = 1500.0  # C10：首屏 P95 < 1.5s
DEFAULT_TIMEOUT_MS = 15000

# 页内一次性取数：打点 + 本轮所有 /api/ 资源耗时
_COLLECT_JS = """
() => {
  const resources = performance.getEntriesByType('resource')
    .filter(e => e.name.includes('/api/'))
    .map(e => ({name: e.name, fetchStart: e.fetchStart, responseEnd: e.responseEnd,
                initiatorType: e.initiatorType || ''}))
    .sort((a, b) => a.fetchStart - b.fetchStart);
  return {
    dataReadyAt: window.__dataReadyAt || 0,
    dataReadyState: window.__dataReadyState || '',
    resources,
    now: performance.now(),
  };
}
"""


def percentile_nearest_rank(values: list[float], pct: float) -> float:
    """P95 最近秩法：升序排序后取第 ceil(pct/100*n) 个（1 基）。"""
    if not values:
        raise ValueError("values 为空，无法计算 P95")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def measure_once(browser, url: str, timeout_ms: int) -> dict:
    """单次冷缓存访问：新 context（空缓存） → 等打点 → fetchStart→data-ready。"""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    t0 = time.monotonic()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_function("() => (window.__dataReadyAt || 0) > 0", timeout=timeout_ms)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"打点缺失：等待 window.__dataReadyAt 超时（{type(e).__name__}）") from e
        snap = page.evaluate(_COLLECT_JS)
    finally:
        ctx.close()
    wall_ms = int((time.monotonic() - t0) * 1000)

    if not snap.get("dataReadyAt"):
        raise RuntimeError("打点缺失：window.__dataReadyAt 未写入")
    resources = snap.get("resources") or []
    if not resources:
        raise RuntimeError("打点缺失：未捕获到 /api/ 资源请求（PerformanceResourceTiming 为空）")
    first = resources[0]
    fetch_start = float(first["fetchStart"])
    data_ready_at = float(snap["dataReadyAt"])
    if data_ready_at <= fetch_start:
        raise RuntimeError(f"打点异常：dataReadyAt({data_ready_at:.1f}) ≤ fetchStart({fetch_start:.1f})")
    return {
        "fetch_start_ms": round(fetch_start, 2),
        "data_ready_at_ms": round(data_ready_at, 2),
        "ms": round(data_ready_at - fetch_start, 2),
        "state": snap.get("dataReadyState") or "",
        "api_calls": len(resources),
        "first_api": first["name"].split("?")[0].split("/api/")[-1],
        "wall_ms": wall_ms,
    }


def run_probe(url: str, runs: int, timeout_ms: int, browser=None) -> dict:
    """跑 runs 次冷缓存访问，返回 {runs:[...], p50, p95, ...}；浏览器生命周期由调用方管。"""
    own = browser is None
    pw = None
    try:
        if own:
            from playwright.sync_api import sync_playwright  # 延迟导入：缺依赖时由调用方转退出码 3
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=True)
        details = []
        for i in range(1, runs + 1):
            d = measure_once(browser, url, timeout_ms)
            d["run"] = i
            details.append(d)
        samples = [d["ms"] for d in details]
        return {
            "url": url,
            "runs": runs,
            "samples_ms": samples,
            "p50_ms": round(percentile_nearest_rank(samples, 50), 2),
            "p95_ms": round(percentile_nearest_rank(samples, 95), 2),
            "min_ms": round(min(samples), 2),
            "max_ms": round(max(samples), 2),
            "details": details,
        }
    finally:
        if own:
            try:
                if browser is not None:
                    browser.close()
            finally:
                if pw is not None:
                    pw.stop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="首屏性能探针：fetchStart→data-ready P95（T30 / D-81 / C10）")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"看板页面 URL（默认 {DEFAULT_URL}）")
    ap.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="冷缓存访问次数（默认 10）")
    ap.add_argument("--threshold-ms", type=float, default=DEFAULT_THRESHOLD_MS,
                    help="P95 红线（ms，默认 1500 = C10）")
    ap.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS, help="单次加载/等打点超时（ms）")
    ap.add_argument("--json-out", default="", help="把结果 JSON 写到该文件（可选）")
    args = ap.parse_args(argv)
    if args.runs < 1:
        print("[PERF_PROBE] --runs 必须 ≥ 1", file=sys.stderr)
        return 2

    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception as e:  # noqa: BLE001
        print(f"[PERF_PROBE] 未安装 playwright 或依赖缺失：{type(e).__name__}: {e}", file=sys.stderr)
        return 3

    try:
        result = run_probe(args.url, args.runs, args.timeout_ms)
    except RuntimeError as e:
        print(f"[PERF_PROBE] 失败：{e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 —— 浏览器内核缺失/页面不可达等
        msg = str(e)
        code = 3 if ("Executable doesn't exist" in msg or "playwright install" in msg) else 2
        print(f"[PERF_PROBE] 失败（{type(e).__name__}）：{msg[:400]}", file=sys.stderr)
        return code

    result["threshold_ms"] = args.threshold_ms
    result["p95_pass"] = result["p95_ms"] <= args.threshold_ms
    result["probed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

    print(f"[PERF_PROBE] url={result['url']} runs={result['runs']} 冷缓存（每次新 context）")
    for d in result["details"]:
        print(f"  #{d['run']:>2} fetchStart={d['fetch_start_ms']:>8.1f}ms dataReadyAt={d['data_ready_at_ms']:>8.1f}ms "
              f"→ {d['ms']:>7.1f}ms  state={d['state']} api={d['api_calls']}({d['first_api']}) wall={d['wall_ms']}ms")
    print(f"[PERF_PROBE] P50={result['p50_ms']}ms P95={result['p95_ms']}ms "
          f"(min={result['min_ms']} max={result['max_ms']}) 阈值={args.threshold_ms}ms → "
          f"{'PASS' if result['p95_pass'] else 'WARN(超红线)'}")

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[PERF_PROBE] 结果已写 {out}")
    return 0 if result["p95_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())