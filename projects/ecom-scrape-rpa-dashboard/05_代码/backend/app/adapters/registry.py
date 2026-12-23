"""适配器注册表（T05 / D-15）。

platform → adapter 的唯一映射；并发信号量也在这里按 sites.yaml 配置发放
（架构 §1.4：京东 4 / 天猫 2 / 拼多多 2 / 抖音 1 / mock 4）。
"""
from __future__ import annotations

import asyncio

from app.adapters.base import BaseAdapter, FetchContext
from app.adapters.douyin import DouyinAdapter
from app.adapters.jd import JdAdapter
from app.adapters.mock import MockAdapter
from app.adapters.pdd import PddAdapter
from app.adapters.tmall import TmallAdapter
from app.config import ConfigError

_REGISTRY: dict[str, type[BaseAdapter]] = {
    "jd": JdAdapter,
    "tmall": TmallAdapter,
    "pdd": PddAdapter,
    "douyin": DouyinAdapter,
    "mock": MockAdapter,
}

_SEMAPHORES: dict[str, asyncio.Semaphore] = {}

# D-15：三个契约方法（fetch_list/fetch_detail/normalize 由 BaseAdapter 提供）；
# 子类必须实现 list_url + normalize，且显式实现站点解析（parse_list/parse_detail，mock 用 uses_generic_parse=True 豁免）
_CONTRACT_METHODS = ("fetch_list", "fetch_detail", "normalize")


def contract_problems(cls: type[BaseAdapter]) -> list[str]:
    """D-15 契约自检：返回该类不满足适配器契约的问题列表（空 = 通过）。"""
    name = getattr(cls, "__name__", repr(cls))
    probs: list[str] = []
    for m in _CONTRACT_METHODS:
        if not callable(getattr(cls, m, None)):
            probs.append(f"{name} 缺契约方法 {m}")
    if getattr(cls, "list_url", None) is BaseAdapter.list_url:
        probs.append(f"{name} 未实现 list_url")
    if getattr(cls, "normalize", None) is BaseAdapter.normalize and cls is not BaseAdapter:
        # 允许沿用基类通用归一化，但必须显式声明（站点字段差异大的自行覆写）
        if not getattr(cls, "uses_generic_parse", False):
            probs.append(f"{name} 未实现 normalize")
    if (getattr(cls, "parse_list", None) is BaseAdapter.parse_list
            or getattr(cls, "parse_detail", None) is BaseAdapter.parse_detail) and cls is not BaseAdapter:
        if not getattr(cls, "uses_generic_parse", False):
            probs.append(f"{name} 未实现站点解析 parse_list/parse_detail")
    if getattr(cls, "platform", "base") == "base":
        probs.append(f"{name} 未声明 platform")
    return probs


def check_adapters() -> list[str]:
    """对注册表全部适配器做一次启动自检（不发请求、不连库）。"""
    out: list[str] = []
    for platform, cls in _REGISTRY.items():
        if getattr(cls, "platform", None) != platform:
            out.append(f"{cls.__name__}.platform={getattr(cls, 'platform', None)!r} 与注册名 {platform!r} 不一致")
        out.extend(contract_problems(cls))
    return out


def self_check() -> None:
    """D-15 启动自检：任一适配器不满足契约 → ConfigError 报红（CLI check-config / collect 启动前调用）。"""
    probs = check_adapters()
    if probs:
        raise ConfigError("适配器契约自检失败: " + "; ".join(probs))


def get_adapter(platform: str, ctx: FetchContext) -> BaseAdapter:
    if platform not in _REGISTRY:
        raise ConfigError(f"未知平台 {platform!r}，可选: {sorted(_REGISTRY)}")
    # MOCK_MODE=1 时 BaseAdapter.base_url() 自动指向 mock_site（Mock 红线：默认不出网）
    return _REGISTRY[platform](ctx)


def concurrency_slot(platform: str) -> asyncio.Semaphore:
    """域内并发信号量（进程内单例）：封禁降级时改 sites.yaml 即收紧（D-02）。"""
    from app.config import site_cfg

    if platform not in _SEMAPHORES:
        _SEMAPHORES[platform] = asyncio.Semaphore(int(site_cfg(platform)["concurrency"]))
    return _SEMAPHORES[platform]
