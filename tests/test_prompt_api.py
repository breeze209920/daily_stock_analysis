# -*- coding: utf-8 -*-
"""Prompt / 报告模板覆盖值 API 测试。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

import src.auth as auth
from api.v1.endpoints import prompts
from src.config import Config
from src.services import prompt_registry
from src.storage import DatabaseManager

PROMPT_URL = "/api/v1/prompts"
SUMMARY_ID = "prompt.chat.summary"
BRIEF_ID = "template.report.brief"


@pytest.fixture()
def db_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DatabaseManager]:
    database_path = tmp_path / "prompts_api.db"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    prompt_registry.reset_prompt_cache()
    manager = DatabaseManager(db_url=f"sqlite:///{database_path.as_posix()}")
    yield manager
    prompt_registry.reset_prompt_cache()
    DatabaseManager.reset_instance()


@pytest.fixture()
def client(db_manager: DatabaseManager) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(prompts.router, prefix=PROMPT_URL)
    with TestClient(app) as test_client:
        yield test_client


def test_catalog_returns_metadata_defaults_and_overrides(client: TestClient) -> None:
    response = client.get(f"{PROMPT_URL}/catalog")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 8
    ids = [item["id"] for item in items]
    assert "prompt.agent.system" in ids
    assert "template.report.markdown" in ids
    for item in items:
        assert item["default_content"]
        assert item["override_content"] is None
        assert item["updated_at"] is None
        assert "snapshot" not in item

    single = client.get(f"{PROMPT_URL}/{SUMMARY_ID}")
    assert single.status_code == 200
    assert single.json()["id"] == SUMMARY_ID

    missing = client.get(f"{PROMPT_URL}/prompt.unknown")
    assert missing.status_code == 404


def test_save_override_updates_catalog_and_versions(client: TestClient) -> None:
    saved = client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": "自定义摘要提示词"})

    assert saved.status_code == 200
    payload = saved.json()
    assert payload["version"] >= 1
    assert payload["warnings"] == []

    item = client.get(f"{PROMPT_URL}/{SUMMARY_ID}").json()
    assert item["override_content"] == "自定义摘要提示词"
    assert item["updated_by"] == "admin"

    versions = client.get(f"{PROMPT_URL}/{SUMMARY_ID}/versions").json()["items"]
    assert versions[0]["id"] == payload["version"]
    assert versions[0]["action"] == "save"
    assert versions[0]["changed"] is True


def test_invalid_template_is_rejected_with_422(client: TestClient) -> None:
    response = client.put(f"{PROMPT_URL}/{BRIEF_ID}", json={"content": "{% for item in results %}"})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["error"] == "validation_error"
    assert detail["errors"]

    item = client.get(f"{PROMPT_URL}/{BRIEF_ID}").json()
    assert item["override_content"] is None


def test_missing_variable_is_rejected_with_422(client: TestClient) -> None:
    response = client.put(f"{PROMPT_URL}/{BRIEF_ID}", json={"content": "# {{ report_date }}\n"})

    assert response.status_code == 422
    assert any("labels" in error for error in response.json()["detail"]["errors"])


def test_empty_content_and_reset_endpoint_restore_default(client: TestClient) -> None:
    client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": "临时覆盖"})

    cleared = client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": ""})
    assert cleared.status_code == 200
    item = client.get(f"{PROMPT_URL}/{SUMMARY_ID}").json()
    assert item["override_content"] is None

    client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": "再次覆盖"})
    reset = client.post(f"{PROMPT_URL}/{SUMMARY_ID}/reset")
    assert reset.status_code == 200
    assert reset.json()["version"] >= 1
    item = client.get(f"{PROMPT_URL}/{SUMMARY_ID}").json()
    assert item["override_content"] is None


def test_preview_validates_and_renders_without_raising(client: TestClient) -> None:
    default_content = client.get(f"{PROMPT_URL}/{BRIEF_ID}").json()["default_content"]

    ok = client.post(f"{PROMPT_URL}/{BRIEF_ID}/preview", json={"content": default_content})
    assert ok.status_code == 200
    ok_payload = ok.json()
    assert ok_payload["errors"] == []
    assert ok_payload["rendered"].startswith("#")

    bad = client.post(f"{PROMPT_URL}/{BRIEF_ID}/preview", json={"content": "{% if %}"})
    assert bad.status_code == 200
    assert bad.json()["errors"]
    assert bad.json()["rendered"] == ""


def test_versions_restore_and_unknown_version_404(client: TestClient) -> None:
    first = client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": "版本一"}).json()
    second = client.put(f"{PROMPT_URL}/{SUMMARY_ID}", json={"content": "版本二"}).json()

    restored = client.post(
        f"{PROMPT_URL}/{SUMMARY_ID}/versions/{first['version']}/restore"
    )
    assert restored.status_code == 200
    assert restored.json()["version"] > second["version"]
    assert client.get(f"{PROMPT_URL}/{SUMMARY_ID}").json()["override_content"] == "版本一"

    missing = client.post(f"{PROMPT_URL}/{SUMMARY_ID}/versions/999999/restore")
    assert missing.status_code == 404


MARKET_PHASE_ID = "prompt.market.phase"


def test_market_phase_freshness_is_exposed_and_validated(client: TestClient) -> None:
    item = client.get(f"{PROMPT_URL}/{MARKET_PHASE_ID}").json()
    freshness = item["freshness"]
    assert freshness["policy"] is True
    assert freshness["max_age_days"] == 7
    assert freshness["is_stale"] is False

    catalog = {entry["id"]: entry for entry in client.get(f"{PROMPT_URL}/catalog").json()["items"]}
    assert catalog[SUMMARY_ID]["freshness"]["policy"] is False

    today = date.today()
    fresh_content = f"## 市场阶段上下文\n- 最新可复用完整日线日期：{today.isoformat()}\n"
    saved = client.put(f"{PROMPT_URL}/{MARKET_PHASE_ID}", json={"content": fresh_content})
    assert saved.status_code == 200
    assert any("最多保留 7 天" in warning for warning in saved.json()["warnings"])

    stale = (today - timedelta(days=60)).isoformat()
    rejected = client.put(
        f"{PROMPT_URL}/{MARKET_PHASE_ID}",
        json={"content": f"## 市场阶段上下文\n- 最新可复用完整日线日期：{stale}\n"},
    )
    assert rejected.status_code == 422
    assert any("已超过 7 天" in error for error in rejected.json()["detail"]["errors"])


def test_all_routes_require_admin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "_auth_enabled", True)

    for method, path, body in [
        ("get", f"{PROMPT_URL}/catalog", None),
        ("get", f"{PROMPT_URL}/{SUMMARY_ID}", None),
        ("put", f"{PROMPT_URL}/{SUMMARY_ID}", {"content": "覆盖"}),
        ("post", f"{PROMPT_URL}/{SUMMARY_ID}/reset", None),
        ("post", f"{PROMPT_URL}/{SUMMARY_ID}/preview", {"content": "覆盖"}),
        ("get", f"{PROMPT_URL}/{SUMMARY_ID}/versions", None),
    ]:
        kwargs = {"json": body} if body is not None else {}
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code in (401, 403), (method, path, response.status_code)
