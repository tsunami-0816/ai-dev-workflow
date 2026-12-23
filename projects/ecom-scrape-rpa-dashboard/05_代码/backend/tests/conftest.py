# -*- coding: utf-8 -*-
"""pytest 公共夹具（T33 / D-87）：把 backend 根目录放进 sys.path；数据/日志目录指向临时目录，测试不碰真实产物。

不依赖真实网络：适配器只用本地 HTML 快照（tests/fixtures/），API 用 TestClient + monkeypatch db.query。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# 必须在 import app.* 之前设置：config.load_dotenv 不覆盖已有环境变量
_TMP = tempfile.mkdtemp(prefix="ecom_pytest_")
os.environ.setdefault("DATA_DIR", os.path.join(_TMP, "data"))
os.environ.setdefault("LOG_DIR", os.path.join(_TMP, "logs"))
os.environ.setdefault("MOCK_MODE", "1")
os.environ.setdefault("DB_RW_PASSWORD", "test_rw_pwd")
os.environ.setdefault("DB_RO_PASSWORD", "test_ro_pwd")
os.environ.setdefault("DB_ROOT_PASSWORD", "test_root_pwd")


@pytest.fixture(scope="session")
def mock_list_html() -> str:
    """本地 HTML 快照：mock_site 列表页（含内嵌 JSON items-data + CSS 卡片）。"""
    return (FIXTURES / "mock_list.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _clear_api_cache():
    """API 60s 缓存是模块级字典，测试间清空避免串味。"""
    try:
        from app.api import common
        common.cache_clear()
    except Exception:  # noqa: BLE001
        pass
    yield
    try:
        from app.api import common
        common.cache_clear()
    except Exception:  # noqa: BLE001
        pass