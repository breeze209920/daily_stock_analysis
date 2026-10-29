# -*- coding: utf-8 -*-
"""界面文案覆盖值与版本历史 API 测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints import ui_text
from src.config import Config
from src.services.ui_text_store import UITextStore
from src.storage import DatabaseManager


@pytest.fixture()
def db_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DatabaseManager]:
    database_path = tmp_path / "ui_text.db"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    manager = DatabaseManager(db_url=f"sqlite:///{database_path.as_posix()}")
    yield manager
    DatabaseManager.reset_instance()


@pytest.fixture()
def client(db_manager: DatabaseManager) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(ui_text.router, prefix="/api/v1/ui-text")
    with TestClient(app) as test_client:
        yield test_client


def test_bundle_defaults_to_empty_overrides(client: TestClient) -> None:
    response = client.get("/api/v1/ui-text/bundle")

    assert response.status_code == 200
    payload = response.json()
    assert payload["version"] == 0
    assert payload["updated_at"] is None
    assert payload["entries"] == {"zh": {}, "en": {}}


def test_save_entries_returns_overrides_and_increments_version(client: TestClient) -> None:
    first = client.post(
        "/api/v1/ui-text/entries",
        json={
            "items": [
                {"key": "settings.pageTitle", "language": "zh", "text": "设置"},
                {"key": "settings.pageTitle", "language": "en", "text": "Settings"},
            ],
            "summary": "init copy",
        },
    )
    assert first.status_code == 200
    first_payload = first.json()
    assert first_payload["version"] >= 1
    assert first_payload["updated_at"]

    bundle = client.get("/api/v1/ui-text/bundle").json()
    assert bundle["entries"]["zh"]["settings.pageTitle"] == "设置"
    assert bundle["entries"]["en"]["settings.pageTitle"] == "Settings"
    assert bundle["version"] == first_payload["version"]

    second = client.post(
        "/api/v1/ui-text/entries",
        json={"items": [{"key": "common.save", "language": "zh", "text": "保存"}]},
    )
    assert second.status_code == 200
    second_payload = second.json()
    assert second_payload["version"] > first_payload["version"]

    bundle = client.get("/api/v1/ui-text/bundle").json()
    assert bundle["version"] == second_payload["version"]
    assert bundle["entries"]["zh"]["common.save"] == "保存"


def test_empty_text_and_reset_endpoint_delete_overrides(client: TestClient) -> None:
    client.post(
        "/api/v1/ui-text/entries",
        json={
            "items": [
                {"key": "home.title", "language": "zh", "text": "首页"},
                {"key": "home.title", "language": "en", "text": "Home"},
            ]
        },
    )

    cleared = client.post(
        "/api/v1/ui-text/entries",
        json={"items": [{"key": "home.title", "language": "zh", "text": ""}]},
    )
    assert cleared.status_code == 200
    bundle = client.get("/api/v1/ui-text/bundle").json()
    assert "home.title" not in bundle["entries"]["zh"]
    assert bundle["entries"]["en"]["home.title"] == "Home"

    reset = client.post(
        "/api/v1/ui-text/reset",
        json={"keys": ["home.title"], "summary": "reset copy"},
    )
    assert reset.status_code == 200
    bundle = client.get("/api/v1/ui-text/bundle").json()
    assert bundle["entries"] == {"zh": {}, "en": {}}
    assert bundle["version"] == reset.json()["version"]


def test_versions_snapshot_and_restore(client: TestClient) -> None:
    first = client.post(
        "/api/v1/ui-text/entries",
        json={"items": [{"key": "nav.dashboard", "language": "zh", "text": "第一版"}]},
    ).json()
    second = client.post(
        "/api/v1/ui-text/entries",
        json={"items": [{"key": "nav.dashboard", "language": "zh", "text": "第二版"}]},
    ).json()

    versions_payload = client.get("/api/v1/ui-text/versions", params={"limit": 50}).json()
    versions = versions_payload["items"]
    assert versions_payload["total"] == 2
    assert [item["id"] for item in versions][:2] == [second["version"], first["version"]]
    assert versions[0]["changed_keys_count"] == 1
    assert "snapshot" not in versions[0]

    detail = client.get(f"/api/v1/ui-text/versions/{first['version']}").json()
    assert detail["snapshot"]["zh"]["nav.dashboard"] == "第一版"

    restored = client.post(f"/api/v1/ui-text/versions/{first['version']}/restore")
    assert restored.status_code == 200
    restored_payload = restored.json()
    assert restored_payload["source_version"] == first["version"]
    assert restored_payload["version"] > second["version"]

    bundle = client.get("/api/v1/ui-text/bundle").json()
    assert bundle["entries"]["zh"]["nav.dashboard"] == "第一版"
    assert bundle["version"] == restored_payload["version"]

    versions = client.get("/api/v1/ui-text/versions").json()["items"]
    assert len(versions) == 3
    assert versions[0]["summary"] == f"Restore from version {first['version']}"


def test_invalid_language_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/v1/ui-text/entries",
        json={"items": [{"key": "settings.pageTitle", "language": "fr", "text": "Titre"}]},
    )

    assert 400 <= response.status_code < 500
    assert client.get("/api/v1/ui-text/bundle").json()["version"] == 0


def test_version_retention_keeps_latest_n_snapshots(db_manager: DatabaseManager) -> None:
    store = UITextStore(db_manager=db_manager, max_versions=3)
    for index in range(5):
        store.save_entries([{"key": "nav.dashboard", "language": "zh", "text": str(index)}])

    versions = store.list_versions(limit=10)["items"]
    assert len(versions) == 3
    assert [item["id"] for item in versions] == [5, 4, 3]


def test_catalog_lists_backend_keys_sorted_with_defaults(client: TestClient) -> None:
    response = client.get("/api/v1/ui-text/catalog")

    assert response.status_code == 200
    items = response.json()["items"]
    keys = [item["key"] for item in items]
    assert keys == sorted(keys)
    assert {item["group"] for item in items} == {"notify", "bot"}

    sample = next(item for item in items if item["key"] == "backend.bot.help.title")
    assert sample["default_text"] == "📚 **股票分析助手 - 命令帮助**"
    assert sample["override"] == {"zh": "", "en": ""}

    channel = next(item for item in items if item["key"] == "backend.notify.channel.wechat")
    assert channel["default_text"] == "企业微信"


def test_catalog_reflects_saved_backend_override(client: TestClient) -> None:
    saved = client.post(
        "/api/v1/ui-text/entries",
        json={
            "items": [
                {"key": "backend.notify.channel.wechat", "language": "zh", "text": "企业微信（自定义）"},
            ]
        },
    )
    assert saved.status_code == 200

    catalog = client.get("/api/v1/ui-text/catalog").json()
    item = next(entry for entry in catalog["items"] if entry["key"] == "backend.notify.channel.wechat")
    assert item["override"]["zh"] == "企业微信（自定义）"
    assert item["override"]["en"] == ""
    assert item["default_text"] == "企业微信"

