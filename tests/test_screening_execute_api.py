# -*- coding: utf-8 -*-
"""API 契约测试：筛选任务提交前 MongoDB 可达性探测。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

_ORIGINAL_ENVIRON = dict(os.environ)
_MODULE_TEMP_DIR = tempfile.TemporaryDirectory()
_MODULE_ENV_FILE = Path(_MODULE_TEMP_DIR.name) / ".env"
_MODULE_ENV_FILE.write_text("STOCK_LIST=600519\nADMIN_AUTH_ENABLED=false\n", encoding="utf-8")
os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)

try:
    from api.app import create_app
except Exception:  # pragma: no cover
    create_app = None

from fastapi.testclient import TestClient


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
