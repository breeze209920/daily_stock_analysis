"""集成测试：多端同步系统（收藏 + SSE 实时推送 + 跨设备同步）。

覆盖核心业务流程：
1. 收藏服务 → HTTP 端点端到端（真实 DB，少 mock）
2. watchlist 写入 → SyncEventHub → SSE 端点 事件流转
3. 跨设备模拟：设备A修改 → 设备B通过事件感知并拉取
4. 设置偏好端到端同步
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import httpx  # noqa: F401
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.platform_favorites import router as favorites_router
from api.v1.endpoints.platform_settings import router as settings_router
from api.v1.endpoints.platform_events import router as events_router
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.user_data import PlatformUserDatabaseManager
from src.stock_platform.user_favorites import PlatformUserFavoritesService
from src.stock_platform.user_watchlist import PlatformUserWatchlistService
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.users import PlatformUserService
from src.storage import DatabaseManager


@pytest.fixture()
def sync_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """搭建真实的平台 DB + 用户 DB 环境。"""
    main_database = tmp_path / "stock_platform.db"
    user_data_dir = tmp_path / "users"
    monkeypatch.setenv("STOCK_PLATFORM_DATABASE_URL", f"sqlite:///{main_database.as_posix()}")
    monkeypatch.setenv("STOCK_PLATFORM_USER_DATA_DIR", user_data_dir.as_posix())
    monkeypatch.setenv("STOCK_PLATFORM_SESSION_SECRET", "test-session-secret-0123456789abcdef")
    monkeypatch.setenv("STOCK_PLATFORM_CREDENTIAL_KEY", "test-credential-secret-0123456789abcdef")
    StockPlatformDatabase.reset_instance()
    PlatformUserDatabaseManager.reset_instance()
    DatabaseManager.reset_instance()
    SyncEventHub._instance = None
    database = StockPlatformDatabase.get_instance()
    user_databases = PlatformUserDatabaseManager.get_instance()
    try:
        yield database, user_databases
    finally:
        DatabaseManager.reset_instance()
        PlatformUserDatabaseManager.reset_instance()
        StockPlatformDatabase.reset_instance()
        SyncEventHub._instance = None


# ──────────────────────────────────────────────
# 1. 收藏服务 → HTTP 端点端到端
# ──────────────────────────────────────────────

def test_favorites_end_to_end_via_http(sync_env, monkeypatch):
    """通过 HTTP 接口完整走通收藏的增、查、删流程。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="alice", password="password123")

    selected = {"user": user}
    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _req: selected["user"])
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(favorites_router, prefix="/api/v1/platform/favorites")
    client = TestClient(app)

    # 初始为空
    resp = client.get("/api/v1/platform/favorites")
    assert resp.status_code == 200
    body = resp.json()
    assert body["items"] == []
    assert body["version"] == ""

    # 新增收藏
    resp = client.post(
        "/api/v1/platform/favorites",
        json={"symbol": "600519", "name": "贵州茅台", "tags": "白酒", "note": "核心持仓"},
    )
    assert resp.status_code == 200
    item = resp.json()
    assert item["symbol"] == "600519"
    assert item["name"] == "贵州茅台"
    assert item["tags"] == "白酒"

    # 列表应包含该收藏
    resp = client.get("/api/v1/platform/favorites")
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["symbol"] == "600519"
    assert resp.json()["version"] != ""

    # 再次 upsert 同一只股票 → 更新而非重复
    resp = client.post(
        "/api/v1/platform/favorites",
        json={"symbol": "600519", "name": "贵州茅台", "tags": "白酒,消费"},
    )
    assert resp.status_code == 200
    resp = client.get("/api/v1/platform/favorites")
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["tags"] == "白酒,消费"

    # 删除收藏
    resp = client.delete("/api/v1/platform/favorites/600519")
    assert resp.status_code == 200
    assert resp.json()["deleted"] is True

    # 列表再次为空
    resp = client.get("/api/v1/platform/favorites")
    assert resp.json()["items"] == []


def test_favorites_data_isolated_between_users_via_http(sync_env, monkeypatch):
    """两个用户通过 HTTP 操作收藏，数据互不干扰。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    alice = users.bootstrap(username="alice", password="password123")
    bob = users.create_user(actor=alice, username="bob", password="password123", role="viewer")

    selected = {"user": alice}
    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _req: selected["user"])
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(favorites_router, prefix="/api/v1/platform/favorites")
    client = TestClient(app)

    client.post("/api/v1/platform/favorites", json={"symbol": "600519", "name": "贵州茅台"})

    selected["user"] = bob
    resp = client.get("/api/v1/platform/favorites")
    assert resp.json()["items"] == []

    client.post("/api/v1/platform/favorites", json={"symbol": "000858", "name": "五粮液"})
    resp = client.get("/api/v1/platform/favorites")
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["symbol"] == "000858"

    selected["user"] = alice
    resp = client.get("/api/v1/platform/favorites")
    assert len(resp.json()["items"]) == 1
    assert resp.json()["items"][0]["symbol"] == "600519"


# ──────────────────────────────────────────────
# 2. SSE 事件流转：watchlist 写入 → 事件枢纽 → SSE 端点
# ──────────────────────────────────────────────

def test_watchlist_change_publishes_sse_event(sync_env):
    """修改 watchlist 后，SyncEventHub 能收到对应事件。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="carol", password="password123")
    user_id = int(user.id)

    hub = SyncEventHub.get_instance()
    watchlist = PlatformUserWatchlistService(user_databases)

    async def scenario():
        task = asyncio.create_task(hub.subscribe(user_id))
        await asyncio.sleep(0.01)
        watchlist.upsert(user_id, symbol="600519", level="watch")
        event = await asyncio.wait_for(task, timeout=2.0)
        return event

    event = asyncio.run(scenario())
    assert event.domain == "watchlist"
    assert event.version != ""


def test_sse_endpoint_requires_auth_and_registers_route(sync_env):
    """SSE 端点：未授权返回 401，路由已注册。流式行为由事件枢纽测试覆盖。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    users.bootstrap(username="dave", password="password123")

    app = FastAPI()
    app.include_router(events_router, prefix="/api/v1/platform/events")
    client = TestClient(app)

    # 未授权 → 401（验证 require_platform_user 依赖生效）
    resp = client.get("/api/v1/platform/events")
    assert resp.status_code == 401
    assert resp.status_code == 401


# ──────────────────────────────────────────────
# 3. 跨设备同步模拟
# ──────────────────────────────────────────────

def test_cross_device_sync_via_event_hub(sync_env):
    """设备A修改 watchlist → 事件枢纽 → 设备B 感知到版本变化并拉取。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="erin", password="password123")
    user_id = int(user.id)

    hub = SyncEventHub.get_instance()
    watchlist_a = PlatformUserWatchlistService(user_databases)
    watchlist_b = PlatformUserWatchlistService(user_databases)

    initial_version = watchlist_b.version(user_id)

    async def scenario():
        received = []

        async def listen():
            while True:
                ev = await hub.subscribe(user_id)
                received.append(ev)
                if ev.domain == "watchlist":
                    break

        task = asyncio.create_task(listen())
        await asyncio.sleep(0.01)
        watchlist_a.upsert(user_id, symbol="300750", level="watch")
        await asyncio.wait_for(task, timeout=2.0)
        return received

    received = asyncio.run(scenario())
    assert any(e.domain == "watchlist" for e in received)

    items = watchlist_b.list_all(user_id)
    symbols = [it["symbol"] for it in items]
    assert "300750" in symbols
    assert watchlist_b.version(user_id) != initial_version


def test_settings_sync_end_to_end(sync_env, monkeypatch):
    """设置偏好通过 HTTP 端到端同步：写入后读取一致，敏感项回传掩码。"""
    database, user_databases = sync_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="frank", password="password123")

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _req: user)
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(settings_router, prefix="/api/v1/platform/settings")
    client = TestClient(app)

    # 初始为空
    resp = client.get("/api/v1/platform/settings")
    assert resp.status_code == 200
    initial = resp.json()
    assert initial["items"] == []
    initial_version = initial["config_version"]

    # 带乐观锁版本写入
    resp = client.put(
        "/api/v1/platform/settings",
        json={
            "config_version": initial_version,
            "items": [
                {"key": "STOCK_LIST", "value": "600519,300750"},
                {"key": "OPENAI_API_KEY", "value": "sk-e2e-secret"},
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["config_version"] != initial_version

    by_key = {item["key"]: item for item in updated["items"]}
    assert by_key["STOCK_LIST"]["value"] == "600519,300750"
    assert by_key["OPENAI_API_KEY"]["is_masked"] is True
    assert by_key["OPENAI_API_KEY"]["value"] == "******"

    # 另一端重新拉取，版本一致
    resp = client.get("/api/v1/platform/settings")
    assert resp.status_code == 200
    assert resp.json()["config_version"] == updated["config_version"]

    # 过期版本号写入 → 409 冲突
    resp = client.put(
        "/api/v1/platform/settings",
        json={
            "config_version": initial_version,
            "items": [{"key": "STOCK_LIST", "value": "AAPL"}],
        },
    )
    assert resp.status_code == 409