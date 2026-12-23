# -*- coding: utf-8 -*-
"""RPA DSL 校验 + 引擎执行 测试（T33 第 6 域 rpa_dsl / D-87 / D-30~D-38）。

不依赖真实网络与数据库：loader 纯函数校验；引擎用 Playwright 本地 page.set_content 驱动，
数据/日志目录由 conftest 指向临时目录；只有 test_register_flow 用 monkeypatch 替换 db。
"""
from __future__ import annotations

import json

import pytest

from app.rpa import engine as eng
from app.rpa.loader import (
    FlowValidationError,
    load_flow,
    next_version,
    register_flow,
    selector_candidates,
    validate_flow,
)

SAMPLE_HTML = """<!DOCTYPE html><html><body>
<div id="search-list">
  <div class="item-card" data-sku="mo100000">
    <a class="title" href="/detail?platform=mock&amp;sku=mo100000">通用超薄样品 1号</a>
    <span class="price">¥12.90</span><span class="sales">1.3万+人付款</span><span class="shop">mock自营</span>
  </div>
  <div class="item-card" data-sku="mo100007">
    <a class="title" href="/detail?platform=mock&amp;sku=mo100007">通用组合装 2号</a>
    <span class="price">面议</span><span class="sales">--</span><span class="shop">mock自营</span>
  </div>
</div>
<input id="kw" type="text" />
<button role="button" onclick="document.getElementById('out').textContent='clicked'">搜索</button>
<div id="out"></div>
</body></html>"""


# ---------------------------------------------------------------- loader：9 种动作全接受
def _all_nine_doc() -> dict:
    return {
        "name": "all_nine", "version": 1, "platform": "mock",
        "steps": [
            {"goto": "http://127.0.0.1:5190/list?platform=mock"},
            {"wait": {"selector": "#search-list", "by": "css"}},
            {"assert": {"selector": "#search-list", "by": "css", "expect": "visible"}},
            {"click": {"selector": "button", "by": "role", "name": "搜索", "fallbacks": [{"by": "css", "selector": "#btn"}]}},
            {"type": {"selector": {"selector": "#kw", "by": "css"}, "text": "${keyword}"}},
            {"scroll": {"until": "div.sentinel", "by": "css", "times": 3}},
            {"loop": {"selector": "div.item-card", "by": "css", "as": "rows", "steps": [
                {"extract": {"fields": {"sku": {"self": True, "attr": "data-sku"}}}},
            ]}},
            {"extract": {"as": "items[]", "loop": {"selector": "div.item-card", "by": "css"},
                         "fields": {"title": {"selector": "a.title", "by": "css"}}}},
            {"screenshot": "done.png"},
        ],
    }


def test_loader_accepts_all_nine_step_types():
    f = validate_flow(_all_nine_doc())
    assert [next(iter(s)) for s in f.steps] == list(
        ["goto", "wait", "assert", "click", "type", "scroll", "loop", "extract", "screenshot"])
    assert f.yaml_hash


def test_loader_wait_networkidle_allowed_and_bare_ms_rejected():
    f = validate_flow({"name": "w", "steps": [{"wait": "networkidle"}, {"wait": {"networkidle": True}}]})
    assert f.steps[0]["wait"]["mode"] == "networkidle"
    with pytest.raises(FlowValidationError) as ei:
        validate_flow({"name": "w", "steps": [{"wait": 3000}]})
    assert "裸毫秒" in str(ei.value)
    with pytest.raises(FlowValidationError):
        validate_flow({"name": "w", "steps": [{"wait": {"selector": "li", "by": "css", "ms": 800}}]})


@pytest.mark.parametrize("bad_step,needle", [
    ({"goto2": "http://x"}, "未知动作"),
    ({"assert": {"selector": "a", "by": "css"}}, "expect"),
    ({"click": {"selector": "a", "by": "xpath"}}, "by="),
    ({"click": "li.gl-item"}, "缺少 by"),
    ({"click": {"selector": "a"}}, "by="),
    ({"scroll": {"until": "div.x"}}, "until"),
    ({"scroll": {"times": 999}}, "times"),
    ({"extract": {"loop": {"selector": "div", "by": "css"}, "fields": {"t": {"selector": "a", "by": "css"}}}}, "as"),
    ({"extract": {"fields": {}}}, "fields"),
    ({"loop": {"selector": "div", "by": "css", "steps": []}}, "steps"),
    ({"screenshot": "../evil.png"}, "路径"),
])
def test_loader_rejects_invalid_dsl(bad_step, needle):
    with pytest.raises(FlowValidationError) as ei:
        validate_flow({"name": "bad", "steps": [bad_step]})
    assert needle in str(ei.value)


def test_loader_rejects_unknown_action_without_touching_files():
    with pytest.raises(FlowValidationError):
        validate_flow({"name": "bad", "steps": [{"goto": ""}]})


def test_selector_priority_role_over_text_over_css():
    spec = {"by": "css", "selector": "a.btn", "fallbacks": [
        {"by": "text", "selector": "搜索"}, {"by": "role", "selector": "button"}]}
    cands = selector_candidates(spec)
    assert [c["by"] for c in cands] == ["role", "text", "css"]


# ---------------------------------------------------------------- 流程文件 + 版本规则
def test_load_flow_files_exist_and_validate():
    mock = load_flow("mock_price_scan")
    assert mock.name == "mock_price_scan" and mock.platform == "mock" and len(mock.steps) >= 5
    jd = load_flow("jd_price_scan")
    assert jd.name == "jd_price_scan" and jd.platform == "jd" and len(jd.steps) == 5
    # 同文件两次加载 hash 相同（版本不递增的前提）
    assert load_flow("mock_price_scan").yaml_hash == mock.yaml_hash


def test_next_version_rules():
    flow = load_flow("mock_price_scan")
    assert next_version(None, None, flow) == (1, True)
    assert next_version(3, flow.yaml_hash, flow) == (3, False)       # 内容没变 → 不递增
    assert next_version(3, "0" * 40, flow) == (4, True)              # 内容变了 → +1


def test_register_flow_versioning_with_fake_db(monkeypatch):
    state = {"rows": [], "inserts": [], "updates": []}

    def fake_query(sql, params=None, pool="ro"):
        return [state["rows"][-1]] if state["rows"] else []

    def fake_execute(sql, params=None, pool="rw"):
        if sql.startswith("INSERT INTO rpa_flow"):
            rid = len(state["rows"]) + 1
            state["rows"].append({"id": rid, "version": params[1], "yaml_hash": params[3]})
            state["inserts"].append(params)
            return rid
        state["updates"].append(params)
        return 1

    import app.db as real_db
    monkeypatch.setattr(real_db, "query", fake_query)
    monkeypatch.setattr(real_db, "execute", fake_execute)

    flow = load_flow("mock_price_scan")
    r1 = register_flow(flow)
    assert r1 == {"id": 1, "version": 1, "created": True, "unchanged": False}
    r2 = register_flow(flow)                      # 同内容 → 不插新行
    assert r2["unchanged"] is True and r2["version"] == 1 and len(state["inserts"]) == 1

    flow2 = load_flow("mock_price_scan")
    flow2.yaml_hash = "f" * 40                    # 模拟内容改动
    r3 = register_flow(flow2)
    assert r3["created"] is True and r3["version"] == 2 and len(state["inserts"]) == 2


# ---------------------------------------------------------------- 引擎（真实 Playwright，本地 HTML）
@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    b = pw.chromium.launch(headless=True)
    yield b
    b.close()
    pw.stop()


@pytest.fixture()
def page(browser):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    p = ctx.new_page()
    p.set_content(SAMPLE_HTML)
    yield p
    ctx.close()


def test_engine_extract_loop_order_and_screenshot(page, tmp_path):
    steps = validate_flow({"name": "t", "steps": [
        {"assert": {"selector": "#search-list", "by": "css", "expect": "visible"}},
        {"extract": {"as": "items[]", "loop": {"selector": "div.item-card", "by": "css"},
                     "fields": {"sku_id": {"self": True, "attr": "data-sku"},
                                "title": {"selector": "a.title", "by": "css"},
                                "price_text": {"selector": "span.price", "by": "css"},
                                "url": {"selector": "a.title", "by": "css", "attr": "href"}}}},
        {"screenshot": "ok.png"},
    ]}).steps
    out = eng.execute_steps(page, steps, tmp_path, {"keyword": "x"})
    assert out.ok and out.steps_ok == out.steps_total == 3
    assert [r["action"] for r in out.steps_log] == ["assert", "extract", "screenshot"]
    items = out.variables["items"]
    assert len(items) == 2
    assert items[0]["sku_id"] == "mo100000" and items[0]["title"] == "通用超薄样品 1号"
    assert items[0]["price_text"] == "¥12.90" and items[1]["price_text"] == "面议"
    assert items[0]["url"].startswith("/detail?")
    assert (tmp_path / "ok.png").exists()


def test_engine_loop_step_collects_rows_and_empty_loop_is_ok(page, tmp_path):
    steps = validate_flow({"name": "t", "steps": [
        {"loop": {"selector": "div.item-card", "by": "css", "as": "rows[]", "steps": [
            {"extract": {"fields": {"sku": {"self": True, "attr": "data-sku"}}}},
        ]}},
        {"extract": {"as": "none[]", "loop": {"selector": "div.not-exist", "by": "css"},
                     "fields": {"t": {"selector": "a", "by": "css", "timeout_ms": 200}}}},
    ]}).steps
    out = eng.execute_steps(page, steps, tmp_path, timeout_ms=400, retries=0)
    assert out.ok, out.error
    assert [r["sku"] for r in out.variables["rows"]] == ["mo100000", "mo100007"]
    assert out.variables["none"] == []            # loop 空列表 → 空数组不报错（D-31）


def test_engine_type_click_role_text_fallback(page, tmp_path):
    steps = validate_flow({"name": "t", "steps": [
        {"type": {"selector": {"selector": "#kw", "by": "css"}, "text": "abc"}},
        {"assert": {"selector": "#kw", "by": "css", "expect": "text", "text": "abc"}},
        {"click": {"selector": "button", "by": "role", "name": "搜索"}},
        {"assert": {"selector": "#out", "by": "css", "expect": "text", "text": "clicked"}},
        # css 选择器不存在 → fallback text 命中（D-36）
        {"wait": {"selector": "#no-such-id", "by": "css", "fallbacks": [{"by": "text", "selector": "通用超薄样品"}]}},
    ]}).steps
    out = eng.execute_steps(page, steps, tmp_path, timeout_ms=2000, retries=0)
    assert out.ok, out.error
    assert out.steps_ok == 5


def test_engine_scroll_bounded_and_failure_screenshot_with_context(page, tmp_path):
    ok_steps = validate_flow({"name": "t", "steps": [{"scroll": {"times": 3}}]}).steps
    out = eng.execute_steps(page, ok_steps, tmp_path, timeout_ms=1000, retries=0)
    assert out.ok

    bad_steps = validate_flow({"name": "t", "steps": [
        {"wait": {"selector": "#definitely-missing", "by": "css", "timeout_ms": 250, "retries": 1}},
        {"screenshot": "never.png"},
    ]}).steps
    bad = eng.execute_steps(page, bad_steps, tmp_path / "fail", timeout_ms=250, retries=1)
    assert bad.ok is False and bad.failed_step == 1 and bad.steps_ok == 0
    assert bad.steps_log[0]["status"] == "failed" and bad.steps_log[0]["attempts"] == 2
    assert bad.steps_log[0]["elapsed_ms"] >= 250
    assert (tmp_path / "fail" / "step_1_fail.png").exists()
    snap = json.loads((tmp_path / "fail" / "step_1_fail.json").read_text(encoding="utf-8"))
    assert snap["step"] == 1 and "definitely-missing" in snap["error"]
    assert "通用超薄样品" in snap["visible_text"] and len(snap["visible_text"]) <= 500
    assert not (tmp_path / "fail" / "never.png").exists()   # 失败即终止，后续步骤不执行


def test_inject_selector_fault_and_evidence_run(page, tmp_path):
    flow = load_flow("mock_price_scan")
    fault_steps, idx = eng.inject_selector_fault(flow.steps)
    assert idx == 2                                     # mock 流程第 2 步是 wait #search-list
    w = fault_steps[1]["wait"]
    assert w["selector"] == "#__rpa_injected_fault__" and w["timeout_ms"] == 1500 and w["retries"] == 1
    assert flow.steps[1]["wait"]["selector"] == "#search-list"   # 原流程不被改

    # 本机 HTML 上跑「注入后」的步骤（去掉 goto，避免依赖 mock 站点 HTTP 服务）
    trig = validate_flow({"name": "fault", "steps": [
        {"wait": {"selector": "#search-list", "by": "css"}},
        {"assert": {"selector": "#search-list", "by": "css", "expect": "visible"}},
    ]}).steps
    injected, idx2 = eng.inject_selector_fault(trig)
    assert idx2 == 1
    out = eng.execute_steps(page, injected, tmp_path, timeout_ms=1500, retries=1)
    assert out.ok is False and out.failed_step == 1
    assert (tmp_path / "step_1_fail.png").exists()
    assert json.loads((tmp_path / "step_1_fail.json").read_text(encoding="utf-8"))["step"] == 1
    with pytest.raises(FlowValidationError):
        eng.inject_selector_fault(validate_flow({"name": "x", "steps": [{"goto": "http://x"}]}).steps)


# ---------------------------------------------------------------- 抽取结果 → RawItem（8 字段同构）
def test_items_to_raw_items_maps_to_l2_eight_fields():
    items = [
        {"sku_id": "mo100000", "title": "通用超薄样品 1号", "price_text": "¥12.90",
         "sales_text": "1.3万+人付款", "shop": "mock自营", "url": "/detail?platform=mock&sku=mo100000"},
        {"sku_id": "", "title": "坏行（无 sku）", "price_text": "¥1.00"},
        {"sku_id": "mo100007", "title": "通用组合装 2号", "price_text": "面议", "sales_text": "--",
         "shop": "mock自营", "url": "http://127.0.0.1:5190/detail?sku=mo100007"},
    ]
    raws = eng.items_to_raw_items(items, "mock", "http://127.0.0.1:5190", "http://127.0.0.1:5190/list?platform=mock")
    assert len(raws) == 2                                # 坏 SKU 不进 stg（同 L3）
    r0, r1 = raws
    assert r0.platform == "mock" and r0.sku_id == "mo100000" and r0.price == 12.9
    assert r0.url.startswith("http://127.0.0.1:5190/detail") and len(r0.url_hash) == 40
    assert r0.sales_num is not None and r0.raw_price_text == "¥12.90"
    assert r1.price is None and r1.raw_price_text == "面议"   # 脏价不编造（ADR-06）