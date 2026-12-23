# -*- coding: utf-8 -*-
"""5.5 评审返工回归用例（Q-004 ~ Q-009）—— 全部离线：fixtures HTML / monkeypatch，不出网、不连库。"""
from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.adapters.base import FetchContext, PageResult, missing_fields
from app.adapters.douyin import DouyinAdapter
from app.adapters.jd import JdAdapter
from app.adapters.pdd import PddAdapter
from app.adapters.registry import _REGISTRY, check_adapters, self_check
from app.adapters.tmall import TmallAdapter
from app.antibot import cookie_pool, observability, ua_pool
from app.config import ConfigError
from app.models import RawItem

FIX = Path(__file__).resolve().parent / "fixtures"


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def _log_text(name: str) -> str:
    from app.config import settings

    p = settings().log_dir / f"{name}.jsonl"
    return p.read_text(encoding="utf-8") if p.exists() else ""


# ================================================================ Q-004 / D-16 京东
def test_jd_list_parses_embedded_price_json_and_dom_fallback():
    ad = JdAdapter(FetchContext())
    items = ad.parse_list(fixture("jd_list.html"))
    assert len(items) == 4
    by = {it.sku_id: it for it in items}
    # 内嵌 JSON 取价优先
    assert by["100012043978"].price == 1299.0
    assert by["100012043978"].raw_price_text == "¥1,299.00"
    assert by["100012043978"].sales_num == 1000000
    assert by["100012043978"].shop == "京东自营"
    assert by["100012043978"].url == "https://item.jd.com/100012043978.html"
    # JSON 缺键 → DOM 选择器回退
    assert by["100012043979"].price == 59.9
    # 面议 → None（不编造价格，交 L5）
    assert by["100012043980"].price is None
    assert by["100012043980"].raw_price_text == "面议"
    # 区间价取首价
    assert by["100012043981"].price == 199.0


def test_jd_list_without_price_json_falls_back_to_selector():
    html = fixture("jd_list.html")
    html = html.split('<script type="application/json" id="jd-price-data">')[0] + "</body></html>"
    ad = JdAdapter(FetchContext())
    items = ad.parse_list(html)
    assert len(items) == 4
    by = {it.sku_id: it for it in items}
    assert by["100012043978"].price == 1299.0      # data-price 属性回退
    assert by["100012043978"].raw_price_text == "1299.00"
    assert by["100012043981"].price == 199.0       # p-price 文本回退


def test_jd_detail_parse_and_detail_url():
    ad = JdAdapter(FetchContext())
    it = ad.parse_detail(fixture("jd_detail.html"))
    assert it is not None
    assert (it.platform, it.sku_id, it.price, it.sales_num, it.shop) == (
        "jd", "100012043978", 1299.0, 1000000, "京东自营")
    assert ad.detail_url("100012043978").endswith("/detail?platform=jd&sku=100012043978")


# ================================================================ Q-004 / D-17 天猫
def test_tmall_list_parse():
    ad = TmallAdapter(FetchContext())
    items = ad.parse_list(fixture("tmall_list.html"))
    assert len(items) == 2
    first = items[0]
    assert (first.sku_id, first.price, first.sales_num, first.shop) == (
        "654321000001", 199.0, 12000, "天猫旗舰")
    assert first.url == "https://detail.tmall.com/item.htm?id=654321000001"


def test_tmall_detail_parse_cookie_state():
    ad = TmallAdapter(FetchContext())
    it = ad.parse_detail(fixture("tmall_detail.html"))
    assert it is not None
    assert (it.sku_id, it.title, it.price, it.sales_num, it.shop) == (
        "654321000001", "【官方旗舰店】超薄套装 10只", 199.0, 12000, "天猫旗舰")


def test_tmall_fetch_detail_blocked_degrades_to_list(monkeypatch):
    cookie_pool.reset_for_tests()
    monkeypatch.setattr(cookie_pool, "acquire", lambda p: (None, "none"))
    ad = TmallAdapter(FetchContext())
    list_items = ad.parse_list(fixture("tmall_list.html"))

    async def blocked_request(url, referer=""):
        return None, 302, True  # 302 → 登录页，request() 已标记 Cookie invalid

    async def fake_fetch_list(keyword, page):
        return PageResult(items=list_items, url="x", url_hash="y", http_status=200)

    monkeypatch.setattr(ad, "request", blocked_request)
    monkeypatch.setattr(ad, "fetch_list", fake_fetch_list)
    monkeypatch.setattr(ad, "_already_fetched_today", lambda h: None)

    it = asyncio.run(ad.fetch_detail("654321000001"))
    assert it is not None and it.sku_id == "654321000001" and it.price == 199.0
    assert ad.degraded_to_list is True
    logs = _log_text("collect")
    assert "TMALL_NO_COOKIE" in logs
    assert "TMALL_DETAIL_DEGRADE_LIST" in logs


# ================================================================ Q-004 / D-18 拼多多
def test_pdd_list_parses_window_rawdata():
    ad = PddAdapter(FetchContext())
    items = ad.parse_list(fixture("pdd_list.html"))
    assert len(items) == 3
    by = {it.sku_id: it for it in items}
    assert (by["610000001"].price, by["610000001"].sales_num, by["610000001"].shop) == (
        39.9, 100000, "拼多多家工厂店")
    assert by["610000001"].url.endswith("goods.html?goods_id=610000001")
    assert by["610000002"].price == 29.9              # minNormalPrice 兜底字段
    assert "610000002" in by["610000002"].url and by["610000002"].url_hash  # 无 linkUrl → detail_url 生成
    assert by["610000003"].price is None              # 面议 → None
    assert by["610000003"].raw_price_text == "面议"


def test_pdd_detail_parses_rawdata_and_narrow_ua_and_retries():
    ad = PddAdapter(FetchContext())
    it = ad.parse_detail(fixture("pdd_detail.html"))
    assert it is not None
    assert (it.sku_id, it.price, it.sales_num) == ("610000001", 39.9, 100000)
    # 窄屏 UA + 被识别后 3 次退避重试才记 blocked（D-18）
    assert PddAdapter.mobile is True
    assert PddAdapter.blocked_retries == 3
    assert "Mobile" in ua_pool.headers_template("pdd")["User-Agent"]


# ================================================================ Q-004 / D-19 抖音
def test_douyin_list_skips_login_required_cards():
    ad = DouyinAdapter(FetchContext())
    items = ad.parse_list(fixture("douyin_list.html"))
    assert [it.sku_id for it in items] == ["dy700001", "dy700003"]
    assert ad.last_skipped == 1
    first = items[0]
    assert (first.price, first.sales_num, first.shop) == (59.9, 12000, "抖in好物")
    assert "DOUYIN_LOGIN_SKIP" in _log_text("collect")


def test_douyin_login_wall_page_all_skipped():
    ad = DouyinAdapter(FetchContext())
    assert ad.parse_list(fixture("douyin_login_wall.html")) == []
    assert ad.last_skipped == 1
    assert "DOUYIN_LOGIN_SKIP" in _log_text("collect")


def test_douyin_fetch_detail_login_blocked_returns_none_and_logs(monkeypatch):
    ad = DouyinAdapter(FetchContext())

    async def blocked_request(url, referer=""):
        return None, 302, True

    monkeypatch.setattr(ad, "request", blocked_request)
    monkeypatch.setattr(ad, "_already_fetched_today", lambda h: None)
    assert asyncio.run(ad.fetch_detail("dy700002")) is None
    assert ad.last_skipped == 1
    assert '"where": "detail"' in _log_text("collect")


# ================================================================ Q-006 / D-15 契约与自检
def test_registry_self_check_passes_for_all_registered_adapters():
    assert check_adapters() == []
    self_check()  # 不抛


def test_registry_self_check_red_when_subclass_missing_methods(monkeypatch):
    from app.adapters.base import BaseAdapter

    class BrokenAdapter(BaseAdapter):
        platform = "broken"
        real_domain = "broken.example.com"

    monkeypatch.setitem(_REGISTRY, "broken", BrokenAdapter)
    probs = check_adapters()
    assert any("BrokenAdapter" in p and "list_url" in p for p in probs)
    with pytest.raises(ConfigError):
        self_check()


def test_missing_fields_contract():
    ok = RawItem(platform="jd", sku_id="1", title="t", url="https://item.jd.com/1.html")
    assert missing_fields(ok) == []           # price/sales_tag/shop 允许空（脏值不编造）
    bad = RawItem(platform="jd", sku_id="1", title="t", url="")
    assert "url" in missing_fields(bad)
    empty = RawItem(platform="", sku_id="", title="", url="")
    assert set(missing_fields(empty)) >= {"platform", "sku_id", "title"}


def test_cli_check_config_reports_adapters_ok(capsys):
    from app.cli import main

    rc = main(["check-config"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out.strip().splitlines()[-1])
    assert data["ok"] is True and data["adapters"] == "contract-ok"


# ================================================================ Q-005 / D-25 续采
def test_count_ok_items_uses_named_placeholder():
    from app.jobs import collect_job

    captured = {}

    def fake_query(sql, params=None, pool="ro"):
        captured.update(sql=sql, params=params, pool=pool)
        return [{"c": 3}]

    import app.jobs.collect_job as cj

    orig = cj.db.query
    cj.db.query = fake_query
    try:
        assert cj.count_ok_items(7) == 3
    finally:
        cj.db.query = orig
    assert "%(r)s" in captured["sql"]
    assert "%s" not in captured["sql"]          # 不得再混用 %s + dict（Q-005 根因）
    assert captured["params"] == {"r": 7}


def _prep_resume(monkeypatch, cursor_done: int, real_done: int):
    """搭 resume_collect 的离线假环境：返回 (fetched_pages, executed_sql)。"""
    from app.config import TargetPlatform, Targets
    from app.jobs import collect_job

    fetched: list[int] = []
    executed: list[tuple] = []
    state = {"q": 0}

    def fake_query(sql, params=None, pool="ro"):
        state["q"] += 1
        if "FROM task_run r" in sql:
            return [{"id": 7, "status": "interrupted",
                     "cursor": json.dumps({"page": 1, "done": cursor_done}),
                     "task_id": 1, "platform": "jd"}]
        if "COUNT(*)" in sql:
            return [{"c": real_done}]
        if "FROM stg_price_item" in sql:
            return [{"captured_date": date(2026, 12, 24)}]
        raise AssertionError(sql)

    def fake_execute(sql, params=None, pool="rw"):
        executed.append((sql, params))
        return 1

    class FakeAdapter:
        async def fetch_list(self, keyword, page):
            fetched.append(page)
            it = RawItem(platform="jd", sku_id=f"sku{page}", title=f"t{page}",
                         url=f"https://item.jd.com/{page}.html", price=10.0,
                         crawled_at=date(2026, 12, 24))
            return PageResult(items=[it], url="u", url_hash="h", http_status=200)

        async def aclose(self):
            return None

    monkeypatch.setattr(collect_job, "db", SimpleNamespace(query=fake_query, execute=fake_execute))
    monkeypatch.setattr(collect_job, "count_ok_items", lambda rid: cj_count(real_done))
    monkeypatch.setattr(collect_job, "load_targets", lambda: Targets(
        platforms=[TargetPlatform("jd", "个护健康", ["kw"], 120)], freq_cron="0 2 * * *", raw={}))
    monkeypatch.setattr(collect_job, "get_adapter", lambda p, ctx: FakeAdapter())
    monkeypatch.setattr(collect_job, "site_cfg", lambda p: {"page_size": 30})
    monkeypatch.setattr(collect_job, "_FileLock", lambda p: _NullLock())
    monkeypatch.setattr(collect_job, "commit_page",
                        lambda plat, rid, page, items, d: len(items))
    return fetched, executed


class _NullLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def cj_count(v):
    return v


def test_resume_collect_starts_from_next_page_no_duplicate(monkeypatch):
    from app.jobs import collect_job

    fetched, executed = _prep_resume(monkeypatch, cursor_done=30, real_done=30)
    summary = asyncio.run(collect_job.resume_collect(7))
    # 120/30 = 4 页；cursor.page=1 → 只采 2/3/4，已提交的页 1 不重采（无重复）
    assert fetched == [2, 3, 4]
    assert summary.status == "ok"
    assert summary.items == 33 and summary.pages == 4
    assert any("status='running'" in s for s, _ in executed)


def test_resume_collect_self_heals_cursor_from_item_table(monkeypatch):
    from app.jobs import collect_job

    fetched, executed = _prep_resume(monkeypatch, cursor_done=30, real_done=31)
    summary = asyncio.run(collect_job.resume_collect(7))
    assert fetched == [2, 3, 4]
    # cursor 与 item 表不一致 → 以 item 表 31 为准自愈（CURSOR_SELF_HEAL），续采基数从 31 起
    assert summary.items == 34
    assert any("CURSOR_SELF_HEAL" in _log_text("collect") for _ in range(1))
    upd = [p for s, p in executed if "UPDATE task_run SET `cursor`" in s]
    assert upd and json.loads(upd[0][0]).get("done") == 31


# ================================================================ Q-007 / D-14 观测兜底
def test_record_metric_db_failure_falls_back_to_jsonl(monkeypatch, tmp_path):
    from app.config import settings

    fb = observability.fallback_path()
    if fb.exists():
        fb.unlink()

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(observability.db, "execute", boom)
    from app.config import now_cn

    observability.record_metric(platform="jd", url="https://search.jd.com/x", http_status=200,
                                latency_ms=12, wait_ms=0, run_id=5, at=now_cn())
    assert fb.exists()
    rows = [json.loads(l) for l in fb.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert rows and rows[-1]["event"] == "ANTIBOT_METRIC_FALLBACK"
    assert rows[-1]["platform"] == "jd" and rows[-1]["http_status"] == 200
    assert rows[-1]["run_id"] == 5
    assert "db down" in rows[-1]["error"]
    assert str(settings().log_dir) in str(fb)


# ================================================================ Q-008 / D-72 缓存主动失效
def test_cache_invalidated_after_write_cross_process_epoch(monkeypatch, tmp_path):
    from app.api import common
    from app.config import settings

    common.cache_clear()
    common.cache_set("trend:jd:x:1", {"v": 1})
    assert common.cache_get("trend:jd:x:1") == {"v": 1}
    # 写方（另一进程语义）调 invalidate_after_write → 读方下一次 cache_get 立即 miss（不等 60s TTL）
    new_epoch = common.invalidate_after_write("test")
    assert new_epoch >= 1
    assert common.cache_get("trend:jd:x:1") is None
    # 读方重新填充后，模拟另一进程直接写 epoch 文件（不经过本进程内存）
    common.cache_set("trend:jd:x:1", {"v": 2})
    assert common.cache_get("trend:jd:x:1") == {"v": 2}
    p = common._epoch_path()
    p.write_text(str(common.current_epoch() + 1), encoding="utf-8")
    assert common.cache_get("trend:jd:x:1") is None


# ================================================================ Q-009 / D-08 降级开关
def test_disable_rpa_is_consumed(monkeypatch):
    from app.config import clear_caches
    from app.rpa.engine import run_flow

    monkeypatch.setenv("DISABLE_RPA", "1")
    clear_caches()
    try:
        out = run_flow("mock_price_scan")
    finally:
        monkeypatch.delenv("DISABLE_RPA", raising=False)
        clear_caches()
    assert out["status"] == "skipped"
    assert "DISABLE_RPA" in out["error"]
    assert "RPA_DISABLED" in _log_text("rpa")


def test_all_platforms_disabled_emits_summary_alert(monkeypatch, capsys):
    import app.cli as cli

    monkeypatch.setattr(cli, "settings", lambda: SimpleNamespace(
        disable_platforms={"jd", "tmall", "pdd", "douyin"}))
    active = cli._active_platforms(["jd", "tmall", "pdd", "douyin"])
    assert active == []
    assert "ALL_PLATFORMS_DISABLED" in _log_text("alerts")
    assert "全部平台已被 DISABLE_PLATFORMS 禁用" in capsys.readouterr().err
    # 部分禁用 → 只过滤不禁用的，不告警
    monkeypatch.setattr(cli, "settings", lambda: SimpleNamespace(disable_platforms={"jd"}))
    assert cli._active_platforms(["jd", "tmall"]) == ["tmall"]