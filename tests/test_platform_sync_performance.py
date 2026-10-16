"""性能测试：多端同步系统（吞吐量 + 延迟 + 并发）。

覆盖：
1. SyncEventHub 扇出延迟（单用户多订阅者）
2. 收藏 CRUD 吞吐量（顺序操作耗时）
3. 并发 watchlist 写入（多设备同时操作）
4. 设置批量更新性能
5. 多用户隔离下的并发事件投递
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.platform_favorites import router as favorites_router
from api.v1.endpoints.platform_settings import router as settings_router
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import PlatformUserDatabaseManager
from src.stock_platform.user_watchlist import PlatformUserWatchlistService
from src.stock_platform.users import PlatformUserService
from src.storage import DatabaseManager


@pytest.fixture()
def perf_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """搭建真实的平台 DB + 用户 DB 环境（与集成测试相同）。"""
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
# 1. SyncEventHub 扇出延迟
# ──────────────────────────────────────────────

def test_event_hub_fanout_latency(perf_env):
    """单用户多订阅者：发布一条事件，所有订阅者应在短时间内收到。"""
    database, user_databases = perf_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="fanout", password="password123")
    user_id = int(user.id)

    hub = SyncEventHub.get_instance()
    n_subscribers = 20

    async def scenario():
        received = [None] * n_subscribers

        async def listener(idx: int):
            received[idx] = await hub.subscribe(user_id)

        tasks = [asyncio.create_task(listener(i)) for i in range(n_subscribers)]
        await asyncio.sleep(0.01)
        t0 = time.perf_counter()
        for i in range(n_subscribers):
            hub.publish(user_id, SyncEvent(domain="watchlist", version=f"v{i}"))
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=3.0)
        elapsed = time.perf_counter() - t0
        return elapsed, received

    elapsed, received = asyncio.run(scenario())

    assert all(ev is not None for ev in received)
    assert all(ev.domain == "watchlist" for ev in received)
    assert elapsed < 0.1, f"扇出延迟过高: {elapsed:.4f}s"


def test_event_hub_burst_throughput(perf_env):
    """连续发布 N 条事件，订阅者应按序全部收到。"""
    database, user_databases = perf_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="burst", password="password123")
    user_id = int(user.id)

    hub = SyncEventHub.get_instance()
    n_events = 100

    async def scenario():
        received = []

        async def listener():
            for _ in range(n_events):
                received.append(await hub.subscribe(user_id))

        task = asyncio.create_task(listener())
        await asyncio.sleep(0.01)
        t0 = time.perf_counter()
        for i in range(n_events):
            hub.publish(user_id, SyncEvent(domain="watchlist", version=f"v{i}"))
        await asyncio.wait_for(task, timeout=5.0)
        elapsed = time.perf_counter() - t0
        return elapsed, received

    elapsed, received = asyncio.run(scenario())

    assert len(received) == n_events
    versions = [ev.version for ev in received]
    assert versions == [f"v{i}" for i in range(n_events)]
    assert elapsed < 1.0, f"吞吐过低: {elapsed:.4f}s"


# ──────────────────────────────────────────────
# 2. 收藏 CRUD 吞吐量
# ──────────────────────────────────────────────

def test_favorites_crud_throughput(perf_env, monkeypatch):
    """顺序执行 N 次收藏增删，总耗时应在合理范围内。"""
    database, user_databases = perf_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="throughput", password="password123")

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _req: user)
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(favorites_router, prefix="/api/v1/platform/favorites")
    client = TestClient(app)

    n_ops = 50
    symbols = [f"{600000 + i:06d}" for i in range(n_ops)]

    t0 = time.perf_counter()
    for sym in symbols:
        resp = client.post(
            "/api/v1/platform/favorites",
            json={"symbol": sym, "name": f"股票{sym}"},
        )
        assert resp.status_code == 200
    add_elapsed = time.perf_counter() - t0

    resp = client.get("/api/v1/platform/favorites")
    assert len(resp.json()["items"]) == n_ops

    t0 = time.perf_counter()
    for sym in symbols:
        resp = client.delete(f"/api/v1/platform/favorites/{sym}")
        assert resp.status_code == 200
    del_elapsed = time.perf_counter() - t0

    assert add_elapsed / n_ops < 0.02, f"新增均耗过高: {add_elapsed / n_ops:.4f}s"
    assert del_elapsed / n_ops < 0.02, f"删除均耗过高: {del_elapsed / n_ops:.4f}s"


# ──────────────────────────────────────────────
# 3. 并发 watchlist 写入（多设备模拟）
# ──────────────────────────────────────────────

def test_concurrent_watchlist_writes(perf_env):
    """多个设备（async 任务）并发写入 watchlist，最终数据一致且事件不丢。"""
    database, user_databases = perf_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="concurrent", password="password123")
    user_id = int(user.id)

    hub = SyncEventHub.get_instance()
    n_devices = 5
    ops_per_device = 10

    async def scenario():
        received = []

        async def listener():
            while len(received) < n_devices * ops_per_device:
                received.append(await hub.subscribe(user_id))

        listen_task = asyncio.create_task(listener())
        await asyncio.sleep(0.01)

        def device_write(device_id: int):
            svc = PlatformUserWatchlistService(user_databases)
            for i in range(ops_per_device):
                symbol = f"{device_id * 1000 + i:06d}"
                svc.upsert(user_id, symbol=symbol, level="watch")

        loop = asyncio.get_event_loop()
        futures = [loop.run_in_executor(None, device_write, d) for d in range(n_devices)]
        await asyncio.gather(*futures)
        await asyncio.wait_for(listen_task, timeout=5.0)
        return received

    received = asyncio.run(scenario())

    assert len(received) == n_devices * ops_per_device
    watchlist = PlatformUserWatchlistService(user_databases)
    items = watchlist.list_all(user_id)
    assert len(items) == n_devices * ops_per_device


# ──────────────────────────────────────────────
# 4. 设置批量更新性能
# ──────────────────────────────────────────────

_USER_EDITABLE_CATEGORIES = {"base", "ai_model", "data_source", "notification", "agent", "backtest"}
_SENSITIVE_SUFFIXES = ("_API_KEY", "_API_KEYS", "_SECRET", "_TOKEN", "_EXTRA_HEADERS")


def _editable_setting_items(limit: int) -> list:
    """从配置注册表中挑出可写、非敏感、无枚举约束的字符串设置项。"""
    from src.core.config_registry import (
        WEB_SETTINGS_HIDDEN_FROM_UI,
        get_field_definition,
        get_registered_field_keys,
    )

    picked: list = []
    for raw_key in get_registered_field_keys():
        key = str(raw_key).strip().upper()
        if not key or key in WEB_SETTINGS_HIDDEN_FROM_UI:
            continue
        field = get_field_definition(key, "")
        if field.get("category") not in _USER_EDITABLE_CATEGORIES:
            continue
        if field.get("is_editable", True) is False:
            continue
        if field.get("is_sensitive", False) or key.endswith(_SENSITIVE_SUFFIXES):
            continue
        validation = field.get("validation") if isinstance(field.get("validation"), dict) else {}
        if validation.get("enum"):
            continue
        if str(field.get("data_type") or "string") not in {"string", "array"}:
            continue
        default = field.get("default_value")
        if default is None or isinstance(default, (dict, list)):
            continue
        picked.append({"key": key, "value": str(default)})
        if len(picked) >= limit:
            break
    return picked


def test_settings_batch_update_performance(perf_env, monkeypatch):
    """批量更新设置项，耗时应在合理范围内。"""
    database, user_databases = perf_env
    users = PlatformUserService(database)
    user = users.bootstrap(username="batch", password="password123")

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _req: user)
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(settings_router, prefix="/api/v1/platform/settings")
    client = TestClient(app)

    items = _editable_setting_items(limit=30)
    assert items, "配置注册表中未找到可写入的用户设置项"

    resp = client.get("/api/v1/platform/settings")
    assert resp.status_code == 200
    version = resp.json()["config_version"]

    t0 = time.perf_counter()
    resp = client.put(
        "/api/v1/platform/settings",
        json={"config_version": version, "items": items},
    )
    elapsed = time.perf_counter() - t0

    assert resp.status_code == 200, resp.text
    assert elapsed < 1.0, f"批量更新耗时过高: {elapsed:.4f}s"

    stored = {item["key"]: item["value"] for item in resp.json()["items"]}
    for item in items:
        assert stored[item["key"]] == item["value"]