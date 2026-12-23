# -*- coding: utf-8 -*-
"""API 公共件：统一响应包 / 错误码 / trace_id / 60s TTL 缓存（架构 §5.1、§5.2 / D-66、D-71）。"""
from __future__ import annotations

import secrets
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

CACHE_TTL_SECONDS = 60
_cache: dict[str, tuple[float, object]] = {}

ERROR_HTTP = {40001: 400, 40401: 404, 42901: 429, 50001: 500, 50301: 503}


class ApiError(Exception):
    """业务错误：路由只抛它，由 main.py 的 exception_handler 转统一响应包。"""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def new_trace_id() -> str:
    """8 位十六进制 trace_id（架构 §5.1）。"""
    return secrets.token_hex(4)


def jsonable(obj):
    """DB 值 → JSON 友好（Decimal→float、date/datetime→字符串）。"""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, datetime):
        return obj.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(x) for x in obj]
    return obj


def env_label() -> str:
    """T32 / D-86：当前运行环境标识。MOCK_MODE=1 → "mock"；否则 "real"。

    响应包统一携带 env 字段：看板据此显示顶部黄条、验收据此区分 mock 数据与真实采集。
    """
    try:
        from app.config import settings
        return "mock" if settings().mock_mode == 1 else "real"
    except Exception:  # noqa: BLE001 —— 配置异常时不让响应包构造失败，标 unknown 由调用方兜底
        return "unknown"


def ok_envelope(data, trace_id: str, cached: bool = False) -> dict:
    return {"code": 0, "message": "ok", "data": jsonable(data), "trace_id": trace_id, "cached": cached,
            "env": env_label()}


def err_envelope(code: int, message: str, trace_id: str) -> dict:
    return {"code": code, "message": message, "data": None, "trace_id": trace_id, "cached": False,
            "env": env_label()}


# ---------------------------------------------------------------- 60s TTL 缓存（D-71 / D-72）
# D-72「写入后主动失效当日键」：API 进程与采集/清洗/聚合写进程相互独立（CLI 进程 /
# scheduler 容器 / API 容器 --workers 4），进程内 dict 无法互相清，所以用共享 data 卷上的
# epoch 文件做跨进程失效信号：写入方 commit 后调用 invalidate_after_write()（epoch+1），
# 读方 cache_get 发现 epoch 变了就当 miss（当日键立即失效，不必等 60s TTL）。
_EPOCH_FILE = "api_cache_epoch.txt"


def _epoch_path():
    from app.config import settings

    return settings().data_dir / _EPOCH_FILE


def current_epoch() -> int:
    """读共享 epoch（文件不存在/损坏 → 0；读失败不抛，缓存照常工作）。"""
    try:
        return int(_epoch_path().read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        return 0


def invalidate_after_write(scope: str = "all") -> int:
    """D-72 写入后主动失效：写方 commit 后调用 → 跨进程 epoch+1（等价清空所有当日键）。

    写 epoch 失败（只读卷/磁盘异常）→ 退化为仅清本进程缓存并记日志，不影响写入主链路。
    """
    global _cache
    _cache.clear()
    new_epoch = current_epoch() + 1
    try:
        p = _epoch_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(str(new_epoch), encoding="utf-8")
        tmp.replace(p)
    except OSError as e:
        try:
            from app.config import log_event

            log_event("api", level="warn", event="CACHE_INVALIDATE_FALLBACK",
                      scope=scope, error=f"{type(e).__name__}: {e}"[:200])
        except Exception:  # noqa: BLE001 —— 日志也不可用时不阻断写入方
            pass
    return new_epoch


def cache_get(key: str):
    item = _cache.get(key)
    if not item:
        return None
    ts, epoch, value = item
    if epoch != current_epoch() or time.monotonic() - ts > CACHE_TTL_SECONDS:
        _cache.pop(key, None)
        return None
    return value


def cache_set(key: str, value) -> None:
    _cache[key] = (time.monotonic(), current_epoch(), value)


def cache_clear() -> None:
    _cache.clear()