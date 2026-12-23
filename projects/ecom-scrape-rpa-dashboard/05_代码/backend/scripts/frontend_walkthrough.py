"""5B / T25 浏览器走查脚本（只读验收，不改库不改代码）。

覆盖：4 路由 ready 出图有数 / loading / empty / error / 断网 503 顶条不白屏 + stub 兜底 / mock 黄条 / 涨跌切换。
用法：py -3.11 scripts/frontend_walkthrough.py [base_url]
输出：05_代码/docs/walkthrough/*.png + walkthrough_result.json
前置：frontend dev 5187（/api 反代 8094）+ 后端 API 8094 + MySQL 有当日数据。
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5187"
BACKEND = Path(__file__).resolve().parents[2]  # 05_代码
OUT = BACKEND / "docs" / "walkthrough"
OUT.mkdir(parents=True, exist_ok=True)


async def wait_ready(page, timeout=20000):
    await page.wait_for_function(
        "() => window.__dataReadyAt > 0 && !!window.__dataReadyState", timeout=timeout
    )


async def snapshot_state(page, name: str) -> dict:
    info = await page.evaluate(
        """() => {
        const txt = (sel) => { const el = document.querySelector(sel); return el ? el.innerText.trim() : null; };
        const vis = (sel) => { const el = document.querySelector(sel); if (!el) return false;
            const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
        const main = document.querySelector('main');
        return {
          hash: location.hash,
          title: document.title,
          readyState: window.__dataReadyState || null,
          readyAt: window.__dataReadyAt || null,
          banners: {
            banner503: vis('.banner-503'), banner503_text: txt('.banner-503'),
            bannerMock: vis('.banner-mock'), bannerMock_text: txt('.banner-mock'),
          },
          stateLoading: txt('.state-loading'), stateEmpty: txt('.state-empty'), stateError: txt('.state-error'),
          canvases: document.querySelectorAll('canvas').length,
          selectValues: [...document.querySelectorAll('.filters select')].map((s) => s.value),
          navLinks: [...document.querySelectorAll('nav a')].map((a) => a.textContent.trim()),
          footer: (document.querySelector('footer') || {}).innerText || '',
          mainText: main ? main.innerText.replace(/\\s+/g, ' ').slice(0, 300) : '',
          tableRows: document.querySelectorAll('table tbody tr').length,
          bodyHeight: document.body.scrollHeight,
        };
      }"""
    )
    await page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    info["screenshot"] = f"{name}.png"
    return info


async def new_page(browser, **kw):
    ctx = await browser.new_context(
        viewport={"width": 1280, "height": 900}, locale="zh-CN", timezone_id="Asia/Shanghai", **kw
    )
    page = await ctx.new_page()
    errs: list[str] = []
    page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
    return ctx, page, errs


async def main() -> int:
    res: dict = {"base": BASE, "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "cases": {}, "ok": True}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)

        # 1) 四路由出图有数（普通网络）
        for name, h in [
            ("01_trend", "#/trend"),
            ("02_compare", "#/compare"),
            ("03_changes", "#/changes"),
            ("04_health", "#/health"),
        ]:
            ctx, page, errs = await new_page(browser)
            await page.goto(BASE + "/" + h, wait_until="domcontentloaded")
            await wait_ready(page)
            info = await snapshot_state(page, name)
            info["pageErrors"] = errs
            res["cases"][name] = info
            await ctx.close()

        # 1c) 7 日多日走势（mock 平台有 12-22/23/24 三天数据；jd 仅当日 1 点）
        ctx, page, errs = await new_page(browser)
        await page.goto(BASE + "/#/trend?sku_id=mo100000&platform=mock&days=7", wait_until="domcontentloaded")
        await wait_ready(page)
        info = await snapshot_state(page, "01b_trend_mock_7d")
        info["ok"] = info["readyState"] == "ready" and info["canvases"] >= 1 and info["selectValues"][:2] == ["mo100000", "mock"]
        info["pageErrors"] = errs
        res["cases"]["01b_trend_mock_7d"] = info
        await ctx.close()

        # 1b) 涨幅→跌幅切换（防抖 1000ms 后重新拉数）
        ctx, page, errs = await new_page(browser)
        await page.goto(BASE + "/#/changes", wait_until="domcontentloaded")
        await wait_ready(page)
        await page.get_by_role("button", name="跌幅榜").click()
        await page.wait_for_timeout(2600)
        info = await snapshot_state(page, "03b_changes_down")
        info["pageErrors"] = errs
        info["ok"] = info["readyState"] == "ready" and "跌幅 TOP" in info["mainText"] and info["tableRows"] > 0
        res["cases"]["03b_changes_down"] = info
        await ctx.close()

        # 2) loading 态（拦截接口延迟 2.5s 返回）
        ctx, page, errs = await new_page(browser)

        async def slow(route):
            await asyncio.sleep(2.5)
            await route.continue_()

        await page.route("**/api/platform-compare**", slow)
        await page.goto(BASE + "/#/compare?date=2026-12-24", wait_until="domcontentloaded")
        await page.wait_for_timeout(500)
        info = await snapshot_state(page, "05_loading_compare")
        info["ok"] = info["stateLoading"] == "加载中…"
        info["pageErrors"] = errs
        res["cases"]["05_loading_compare"] = info
        await ctx.close()

        # 3) empty 态（无数据日期）
        ctx, page, errs = await new_page(browser)
        await page.goto(BASE + "/#/compare?date=2026-12-01", wait_until="domcontentloaded")
        await wait_ready(page)
        info = await snapshot_state(page, "06_empty_compare")
        info["ok"] = info["readyState"] == "empty" and info["stateEmpty"] == "当日无数据，请先跑采集"
        info["pageErrors"] = errs
        res["cases"]["06_empty_compare"] = info
        await ctx.close()

        # 4) error 态（不存在的 SKU → 后端 40401）
        ctx, page, errs = await new_page(browser)
        await page.goto(BASE + "/#/trend?sku_id=NO_SUCH_SKU&platform=jd", wait_until="domcontentloaded")
        await wait_ready(page)
        info = await snapshot_state(page, "07_error_trend")
        info["ok"] = info["readyState"] == "error" and bool(info["stateError"]) and "加载失败" in info["stateError"]
        info["pageErrors"] = errs
        res["cases"]["07_error_trend"] = info
        await ctx.close()

        # 5) 断网（/api 全部 requestfailed）→ 503 顶条 + 不白屏（stub 兜底 + 黄条）
        ctx, page, errs = await new_page(browser)

        async def abort(route):
            await route.abort("failed")

        await page.route(re.compile(r"/api/(trend|platform-compare|top-changes|health|tasks)"), abort)
        await page.goto(BASE + "/#/trend", wait_until="domcontentloaded")
        await wait_ready(page)
        info = await snapshot_state(page, "08_offline_trend_503")
        retry_btn = await page.locator(".banner-503 button").count()
        info["retryButton"] = retry_btn
        info["ok"] = (
            info["banners"]["banner503"]
            and "数据接口暂不可用" in (info["banners"]["banner503_text"] or "")
            and info["banners"]["bannerMock"]
            and "stub" in (info["banners"]["bannerMock_text"] or "")
            and info["canvases"] >= 1
            and info["bodyHeight"] > 200
            and retry_btn >= 1
        )
        info["pageErrors"] = errs
        res["cases"]["08_offline_trend_503"] = info
        await ctx.close()

        await browser.close()

    # 判定
    expect = {
        "01_trend": lambda c: c["readyState"] == "ready" and c["canvases"] >= 1 and not c["banners"]["banner503"] and c["banners"]["bannerMock"],
        "01b_trend_mock_7d": lambda c: c.get("ok"),
        "02_compare": lambda c: c["readyState"] == "ready" and c["canvases"] >= 1 and c["tableRows"] >= 1,
        "03_changes": lambda c: c["readyState"] == "ready" and c["tableRows"] >= 1 and "涨幅 TOP" in c["mainText"],
        "04_health": lambda c: c["readyState"] == "ready" and c["canvases"] >= 1,
        "03b_changes_down": lambda c: c.get("ok"),
        "05_loading_compare": lambda c: c.get("ok"),
        "06_empty_compare": lambda c: c.get("ok"),
        "07_error_trend": lambda c: c.get("ok"),
        "08_offline_trend_503": lambda c: c.get("ok"),
    }
    for k, fn in expect.items():
        c = res["cases"][k]
        try:
            c["pass"] = bool(fn(c))
        except Exception as e:  # noqa: BLE001
            c["pass"] = False
            c["err"] = str(e)
        if not c["pass"]:
            res["ok"] = False
    res["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    (OUT / "walkthrough_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, c in res["cases"].items():
        print(f"{k}: pass={c.get('pass')} state={c.get('readyState')} canvas={c.get('canvases')} rows={c.get('tableRows')} hash={c.get('hash')}")
    print("OVERALL_OK=" + str(res["ok"]))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))