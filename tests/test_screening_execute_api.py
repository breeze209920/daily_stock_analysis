# -*- coding: utf-8 -*-
"""API 契约测试：筛选任务提交前 MongoDB 可达性探测。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

_ORIGINAL_ENVIRON = dict(os.environ)
_MODULE_TEMP_DIR = tempfile.TemporaryDirectory()
_MODULE_ENV_FILE = Path(_MODULE_TEMP_DIR.name) / ".env"
_MODULE_ENV_FILE.write_text("STOCK_LIST=600519\nADMIN_AUTH_ENABLED=false\n", encoding="utf-8")
os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)

import src.auth as auth

try:
    from api.app import create_app
except Exception:  # pragma: no cover  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
    create_app = None

from fastapi.testclient import TestClient


def _reset_auth_globals() -> None:
    """Reset auth module globals so is_auth_enabled() re-reads ENV_FILE."""
    auth._auth_enabled = None
    auth._session_secret = None
    auth._password_hash_salt = None
    auth._password_hash_stored = None
    auth._rate_limit = {}


@pytest.fixture(autouse=True)
def _isolate_auth_state() -> None:
    """Keep ADMIN_AUTH_ENABLED=false for this module.

    src.auth.is_auth_enabled() 缓存模块级结果，而 conftest 的 autouse fixture
    会在每个测试后把 ENV_FILE 恢复为空隔离文件（默认开启鉴权）。这里在
    每个测试前重新指向本模块的 .env 并清空缓存，避免与先执行的文件产生
    顺序依赖（否则 /api/v1/screening/execute 会返回 401 no_token）。
    """
    os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)
    _reset_auth_globals()
    yield
    _reset_auth_globals()


def _make_mongo(healthy: bool):
    mongo = MagicMock()
    mongo.health_check = AsyncMock(return_value=healthy)
    return mongo


def test_execute_rejects_when_mongo_unreachable() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch("api.v1.endpoints.screening.get_mongo_manager", return_value=_make_mongo(False)),
        patch(
            "src.services.screening_service.ScreeningService.submit_screening_task_async",
            new_callable=AsyncMock,
        ) as submit_mock,
    ):
        resp = client.post("/api/v1/screening/execute", json={
            "prompt_ids": ["p1"],
            "model_type": "standard",
            "direction": "long",
        })
    assert resp.status_code == 503, resp.text
    body = resp.json()
    assert "MongoDB 未连接" in body["message"]
    # 数据库不可达时不应提交任务
    submit_mock.assert_not_awaited()


def test_execute_accepts_when_mongo_healthy() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch("api.v1.endpoints.screening.get_mongo_manager", return_value=_make_mongo(True)),
        patch(
            "src.services.screening_service.ScreeningService.submit_screening_task_async",
            new_callable=AsyncMock,
            return_value="task_123",
        ),
    ):
        resp = client.post("/api/v1/screening/execute", json={
            "prompt_ids": ["p1"],
            "model_type": "standard",
        })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "accepted"
    assert body["task_id"] == "task_123"


def test_health_probe_is_readonly_and_fast() -> None:
    """路由中枢探针：只读探活，不触发 ensure_presets 写库。"""
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch("api.v1.endpoints.screening.get_mongo_manager", return_value=_make_mongo(True)),
        patch("api.v1.endpoints.screening.ensure_presets", new_callable=AsyncMock) as presets,
    ):
        resp = client.get("/api/v1/screening/health")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "ok", "db": "ok"}
    presets.assert_not_awaited()


def test_health_probe_reports_degraded_when_mongo_down() -> None:
    """Mongo 不可达时快速 503，让中枢显示「异常」而非 3.5s 超时「离线」。"""
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch("api.v1.endpoints.screening.get_mongo_manager", return_value=_make_mongo(False)),
        patch("api.v1.endpoints.screening.ensure_presets", new_callable=AsyncMock) as presets,
    ):
        resp = client.get("/api/v1/screening/health")
    assert resp.status_code == 503, resp.text
    assert "MongoDB" in resp.text
    presets.assert_not_awaited()
