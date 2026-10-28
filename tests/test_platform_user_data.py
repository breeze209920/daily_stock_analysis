from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import api.v1.endpoints.platform_auth as platform_auth_module
from api.middlewares.auth import AuthMiddleware
from api.middlewares.user_data_scope import PlatformUserDataScopeMiddleware
from api.v1.endpoints.agent import router as agent_router
from api.v1.endpoints.platform_auth import (
    _account_max_sessions,
    _load_authorization_notice,
    _load_membership_notice,
    _max_sessions_from_license_payload,
    _registration_status,
)
from api.v1.endpoints.system_config import router as system_config_router
from src.config import Config, get_config
from src.services.task_queue import get_task_queue
from src.services.watchlist_service import WatchlistService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.license_activation import LicenseActivationService
from src.stock_platform.license_guard import (
    PlatformLicenseDenied,
    PlatformLicenseGuard,
)
from src.stock_platform.machine_identity import (
    get_machine_code,
    resolve_request_machine_code,
)
from src.stock_platform.models import (
    PlatformDeviceBinding,
    PlatformMachineLicense,
    PlatformMachineTrial,
    utcnow_naive,
)
from src.stock_platform.security import create_session_token, verify_session_token
from src.stock_platform.user_context import bind_user_data_scope, get_user_data_user_id
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
)
from src.stock_platform.user_settings import (
    PlatformUserSettingsError,
    PlatformUserSettingsService,
)
from src.stock_platform.user_system_config import PlatformUserSystemConfigService
from src.stock_platform.users import PlatformUserError, PlatformUserService
from src.storage import DatabaseManager, StockCategory


@pytest.fixture()
def platform_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[StockPlatformDatabase, PlatformUserDatabaseManager]:
    main_database = tmp_path / "stock_platform.db"
    user_data_dir = tmp_path / "users"
    monkeypatch.setenv("STOCK_PLATFORM_DATABASE_URL", f"sqlite:///{main_database.as_posix()}")
    monkeypatch.setenv("STOCK_PLATFORM_USER_DATA_DIR", user_data_dir.as_posix())
    monkeypatch.setenv(
        "STOCK_PLATFORM_SESSION_SECRET",
        "test-session-secret-0123456789abcdef",
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_CREDENTIAL_KEY",
        "test-credential-secret-0123456789abcdef",
    )
    StockPlatformDatabase.reset_instance()
    PlatformUserDatabaseManager.reset_instance()
    DatabaseManager.reset_instance()
    with PlatformLicenseGuard._lock:
        PlatformLicenseGuard._cache.clear()
        PlatformLicenseGuard._resolution_cache.clear()
    database = StockPlatformDatabase.get_instance()
    user_databases = PlatformUserDatabaseManager.get_instance()
    try:
        yield database, user_databases
    finally:
        DatabaseManager.reset_instance()
        PlatformUserDatabaseManager.reset_instance()
        StockPlatformDatabase.reset_instance()


def test_user_settings_are_isolated_in_separate_databases(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )

    settings = PlatformUserSettingsService(user_databases)
    first_result = settings.update_settings(
        int(first.id),
        items=[
            {"key": "LITELLM_MODEL", "value": "openai/first-model"},
            {"key": "OPENAI_API_KEY", "value": "sk-first-secret"},
            {"key": "OPENAI_BASE_URL", "value": "https://first.example/v1"},
        ],
    )
    settings.update_settings(
        int(second.id),
        items=[
            {"key": "LITELLM_MODEL", "value": "openai/second-model"},
            {"key": "OPENAI_API_KEY", "value": "sk-second-secret"},
        ],
    )

    first_items = {item["key"]: item for item in first_result["items"]}
    assert first_items["OPENAI_API_KEY"]["is_masked"] is True
    assert first_items["OPENAI_API_KEY"]["value"] == "******"
    assert settings.get_decrypted_settings(int(first.id))["OPENAI_API_KEY"] == "sk-first-secret"
    assert settings.get_decrypted_settings(int(second.id))["OPENAI_API_KEY"] == "sk-second-secret"

    first_config = settings.build_config(int(first.id))
    second_config = settings.build_config(int(second.id))
    assert first_config.litellm_model == "openai/first-model"
    assert first_config.openai_api_keys == ["sk-first-secret"]
    assert first_config.openai_base_url == "https://first.example/v1"
    assert second_config.litellm_model == "openai/second-model"
    assert second_config.openai_api_keys == ["sk-second-secret"]

    first_store = user_databases.ensure_store(int(first.id))
    second_store = user_databases.ensure_store(int(second.id))
    assert first_store.storage_key != second_store.storage_key
    assert user_databases.resolve_database_url(int(first.id), first_store.storage_key).startswith(
        "sqlite:///"
    )
    assert user_databases.resolve_database_url(int(second.id), second_store.storage_key).startswith(
        "sqlite:///"
    )


def test_personal_database_retention_creates_rotating_snapshots(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _database, user_databases = platform_env
    user = PlatformUserService().bootstrap(username="retention", password="password123")
    monkeypatch.setenv("STOCK_PLATFORM_USER_DB_BACKUP_KEEP", "2")

    with user_databases.transaction(int(user.id), immediate=True) as session:
        session.execute(text("CREATE TABLE retention_probe (value TEXT NOT NULL)"))
        session.execute(text("INSERT INTO retention_probe (value) VALUES ('kept')"))

    first = user_databases.ensure_retention(int(user.id), force=True)
    assert first is not None and first.is_file()
    connection = sqlite3.connect(first)
    try:
        assert connection.execute("SELECT value FROM retention_probe").fetchone()[0] == "kept"
    finally:
        connection.close()

    second = user_databases.ensure_retention(int(user.id), force=True)
    third = user_databases.ensure_retention(int(user.id), force=True)
    assert second is not None and third is not None
    backups = sorted(first.parent.glob("*.db"))
    assert len(backups) == 2
    assert third in backups


def test_platform_database_initializes_inside_user_scope_without_recursion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main_database = tmp_path / "scoped_platform.db"
    monkeypatch.delenv("STOCK_PLATFORM_DATABASE_URL", raising=False)
    monkeypatch.setattr(
        Config,
        "get_instance",
        classmethod(lambda cls: SimpleNamespace(database_path=main_database.as_posix())),
    )
    StockPlatformDatabase.reset_instance()
    PlatformUserDatabaseManager.reset_instance()
    try:
        with bind_user_data_scope(1):
            database = StockPlatformDatabase.get_instance()
        assert database.is_sqlite
        assert Path(database.engine.url.database or "").resolve() == main_database.resolve()
    finally:
        PlatformUserDatabaseManager.reset_instance()
        StockPlatformDatabase.reset_instance()


def test_masked_secret_is_preserved_and_version_conflicts_are_rejected(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, user_databases = platform_env
    user = PlatformUserService(database).bootstrap(
        username="first",
        password="password123",
    )
    settings = PlatformUserSettingsService(user_databases)
    created = settings.update_settings(
        int(user.id),
        items=[
            {"key": "LITELLM_MODEL", "value": "openai/model-a"},
            {"key": "OPENAI_API_KEY", "value": "sk-original"},
        ],
    )

    updated = settings.update_settings(
        int(user.id),
        expected_version=created["config_version"],
        items=[
            {"key": "LITELLM_MODEL", "value": "openai/model-b"},
            {"key": "OPENAI_API_KEY", "value": "******"},
        ],
    )
    assert settings.get_decrypted_settings(int(user.id))["OPENAI_API_KEY"] == "sk-original"

    with pytest.raises(PlatformUserSettingsError, match="version conflict"):
        settings.update_settings(
            int(user.id),
            expected_version=created["config_version"],
            items=[{"key": "LITELLM_MODEL", "value": "openai/model-c"}],
        )

    assert updated["items"]


def test_user_config_does_not_inherit_global_llm_credentials(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, user_databases = platform_env
    user = PlatformUserService(database).bootstrap(
        username="first",
        password="password123",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "sk-global-secret")
    monkeypatch.setenv("LITELLM_MODEL", "openai/global-model")

    settings = PlatformUserSettingsService(user_databases)
    empty_config = settings.build_config(int(user.id))
    assert empty_config.openai_api_keys == []
    assert empty_config.litellm_model != "openai/global-model"

    settings.update_settings(
        int(user.id),
        items=[
            {"key": "LITELLM_MODEL", "value": "openai/personal-model"},
            {"key": "OPENAI_API_KEY", "value": "sk-personal-secret"},
        ],
    )
    personal_config = settings.build_config(int(user.id))
    assert personal_config.openai_api_keys == ["sk-personal-secret"]
    assert personal_config.litellm_model == "openai/personal-model"
    assert Path(platform_env[0].engine.url.database or "").exists()


def test_business_data_memory_and_defaults_are_isolated_per_user(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )

    with bind_user_data_scope(int(first.id)):
        first_db = DatabaseManager.get_instance()
        first_message_id = first_db.save_conversation_message(
            "device-a",
            "user",
            "first user memory",
        )
        WatchlistService(first_db).upsert(symbol="600519", level="special")
        with first_db.get_session() as session:
            first_category_count = len(session.scalars(select(StockCategory)).all())

        with bind_user_data_scope(int(second.id)):
            second_db = DatabaseManager.get_instance()
            assert second_db is not first_db
            assert second_db.get_visible_conversation_messages("device-a") == []
            assert WatchlistService(second_db).list_all() == []
            with second_db.get_session() as session:
                assert len(session.scalars(select(StockCategory)).all()) > 0

        assert DatabaseManager.get_instance() is first_db
        assert first_message_id > 0
        assert first_category_count > 0
        assert [item["content"] for item in first_db.get_visible_conversation_messages("device-a")] == [
            "first user memory"
        ]
        assert [item["symbol"] for item in WatchlistService(first_db).list_all()] == ["600519"]

    assert "user_" in first_db._db_url
    assert "user_" in second_db._db_url
    assert first_db._db_url != second_db._db_url


def test_new_user_settings_start_from_product_defaults_and_do_not_share_watchlists(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )
    settings = PlatformUserSettingsService(user_databases)

    assert settings.build_config(int(first.id)).stock_list == [
        "600519",
        "300750",
        "002594",
    ]
    settings.update_settings(
        int(first.id),
        items=[{"key": "STOCK_LIST", "value": "AAPL,MSFT"}],
    )

    assert settings.build_config(int(first.id)).stock_list == ["AAPL", "MSFT"]
    assert settings.build_config(int(second.id)).stock_list == [
        "600519",
        "300750",
        "002594",
    ]


def test_system_config_api_adapter_reads_and_writes_only_the_current_user(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )
    first_config = PlatformUserSystemConfigService(int(first.id))
    second_config = PlatformUserSystemConfigService(int(second.id))

    initial = first_config.get_config()
    stock_item = next(item for item in initial["items"] if item["key"] == "STOCK_LIST")
    assert stock_item["value"] == "600519,300750,002594"

    first_config.update(
        config_version=initial["config_version"],
        items=[{"key": "STOCK_LIST", "value": "AAPL,MSFT"}],
    )

    first_stock_item = next(
        item for item in first_config.get_config()["items"] if item["key"] == "STOCK_LIST"
    )
    second_stock_item = next(
        item for item in second_config.get_config()["items"] if item["key"] == "STOCK_LIST"
    )
    assert first_stock_item["value"] == "AAPL,MSFT"
    assert second_stock_item["value"] == "600519,300750,002594"
    assert first_config.validate(
        items=[{"key": "DATABASE_PATH", "value": "not-user-owned.db"}]
    )["valid"] is False
    assert "is_complete" in first_config.get_setup_status()
    assert "primary_backend_id" in first_config.get_generation_backend_status()

    with bind_user_data_scope(int(first.id)):
        assert get_config().stock_list == ["AAPL", "MSFT"]
        first_config.update(
            config_version=first_config.get_config()["config_version"],
            items=[{"key": "STOCK_LIST", "value": "NVDA"}],
        )
        assert get_config().stock_list == ["NVDA"]
    with bind_user_data_scope(int(second.id)):
        assert get_config().stock_list == ["600519", "300750", "002594"]


def test_user_can_save_llm_channel_keys_with_submitted_channel_list(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    """首次保存渠道配置时，渠道键应随本次提交的 LLM_CHANNELS 一并放行。

    回归：validate() 曾只用「已保存」的 LLM_CHANNELS 判定渠道键归属，
    用户存储为空时会把 LLM_<CHANNEL>_* 全部误判为 not_user_editable，
    而 update_settings() 用的是合并后的视图，二者语义不一致。
    """
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="channel-owner", password="password123")
    config = PlatformUserSystemConfigService(int(first.id))

    validation = config.validate(
        items=[
            {"key": "LLM_CHANNELS", "value": "deepseek"},
            {"key": "LLM_DEEPSEEK_PROTOCOL", "value": "deepseek"},
            {"key": "LLM_DEEPSEEK_BASE_URL", "value": "https://api.deepseek.com"},
            {"key": "LLM_DEEPSEEK_ENABLED", "value": "true"},
            {"key": "LLM_DEEPSEEK_API_KEY", "value": "sk-test-deepseek"},
            {"key": "LLM_DEEPSEEK_MODELS", "value": "deepseek-v4-flash,deepseek-v4-pro"},
        ]
    )
    rejected = {
        issue["key"]
        for issue in validation["issues"]
        if issue["code"] == "not_user_editable"
    }
    assert rejected == set(), validation["issues"]

    # 未在 LLM_CHANNELS 中声明的渠道仍应被拒绝
    orphan = config.validate(items=[{"key": "LLM_OPENAI_MODELS", "value": "gpt-5.5"}])
    assert any(
        issue["key"] == "LLM_OPENAI_MODELS" and issue["code"] == "not_user_editable"
        for issue in orphan["issues"]
    )


def test_vision_model_is_user_editable(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    """VISION_MODEL 是一等运行时键，不应被判定为不可编辑。

    回归：VISION_MODEL 曾未在 config_registry 注册，恒被判 not_user_editable。
    """
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="vision-owner", password="password123")
    config = PlatformUserSystemConfigService(int(first.id))

    validation = config.validate(items=[{"key": "VISION_MODEL", "value": "openai/gpt-5.5"}])
    assert not any(
        issue["key"] == "VISION_MODEL" and issue["code"] == "not_user_editable"
        for issue in validation["issues"]
    ), validation["issues"]


def test_system_config_http_endpoints_never_fall_back_to_the_main_account(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )
    selected = {"user": first}
    monkeypatch.setattr(
        "api.deps.resolve_platform_user",
        lambda _request: selected["user"],
    )
    monkeypatch.setattr("api.deps.is_auth_enabled", lambda: False)

    app = FastAPI()
    app.include_router(system_config_router, prefix="/api/v1/system")
    client = TestClient(app)
    client.cookies.set("sp_session", "platform-session")

    first_payload = client.get("/api/v1/system/config").json()
    first_update = client.put(
        "/api/v1/system/config",
        json={
            "config_version": first_payload["config_version"],
            "items": [
                {"key": "STOCK_LIST", "value": "AAPL,MSFT"},
                {"key": "LITELLM_MODEL", "value": "openai/first-model"},
                {"key": "OPENAI_API_KEY", "value": "sk-first-private"},
            ],
        },
    )
    assert first_update.status_code == 200

    selected["user"] = second
    second_payload = client.get("/api/v1/system/config").json()
    second_items = {item["key"]: item for item in second_payload["items"]}
    assert second_items["STOCK_LIST"]["value"] == "600519,300750,002594"
    assert second_items["LITELLM_MODEL"]["value"] != "openai/first-model"
    assert second_items["OPENAI_API_KEY"]["value"] == ""
    assert "ADMIN_AUTH_ENABLED" not in second_items
    assert "DATABASE_PATH" not in second_items

    selected["user"] = first
    first_items = {
        item["key"]: item
        for item in client.get("/api/v1/system/config").json()["items"]
    }
    assert first_items["STOCK_LIST"]["value"] == "AAPL,MSFT"
    assert first_items["LITELLM_MODEL"]["value"] == "openai/first-model"
    assert first_items["OPENAI_API_KEY"]["value"] == "******"


def test_request_scope_middleware_binds_user_context_in_threadpool(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    user = PlatformUserService(database).bootstrap(
        username="scope_user",
        password="password123",
    )
    monkeypatch.setattr(
        "api.middlewares.user_data_scope.resolve_platform_user",
        lambda _request: user,
    )

    app = FastAPI()
    app.add_middleware(PlatformUserDataScopeMiddleware)

    @app.get("/api/v1/probe")
    def probe() -> dict[str, int | None]:
        return {"user_id": get_user_data_user_id()}

    with TestClient(app) as client:
        response = client.get("/api/v1/probe")

    assert response.status_code == 200
    assert response.json() == {"user_id": int(user.id)}
    assert response.headers["cache-control"] == "private, no-store"
    assert get_user_data_user_id() is None


def test_second_platform_login_invalidates_the_first_session(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    users.bootstrap(username="single_session", password="password123")

    monkeypatch.setattr(
        PlatformLicenseGuard,
        "verify",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        PlatformLicenseGuard,
        "resolve_entitlement",
        lambda self, *args, **kwargs: SimpleNamespace(
            payload={"MaxSessions": 1},
            valid=True,
            reason="授权有效",
            state="active",
            error="",
            machine_code="STOCK-SINGLE-SESSION-0001",
        ),
    )

    async def _noop_heartbeat(self, *args, **kwargs) -> None:
        return None

    monkeypatch.setattr(
        LicenseActivationService,
        "heartbeat",
        _noop_heartbeat,
    )

    app = FastAPI()
    app.include_router(
        platform_auth_module.router,
        prefix="/api/v1/platform/auth",
    )
    first_client = TestClient(app)
    second_client = TestClient(app)
    headers = {"X-Device-Machine-Code": "STOCK-SINGLE-SESSION-0001"}
    credentials = {"username": "single_session", "password": "password123"}

    first_login = first_client.post(
        "/api/v1/platform/auth/login",
        json=credentials,
        headers=headers,
    )
    second_login = second_client.post(
        "/api/v1/platform/auth/login",
        json=credentials,
        headers=headers,
    )

    assert first_login.status_code == 200
    assert second_login.status_code == 200
    assert first_client.post(
        "/api/v1/platform/auth/heartbeat",
        headers=headers,
    ).status_code == 401
    assert second_client.post(
        "/api/v1/platform/auth/heartbeat",
        headers=headers,
    ).status_code == 204

    logout = second_client.post(
        "/api/v1/platform/auth/logout",
        headers=headers,
    )
    assert logout.status_code == 204
    assert second_client.post(
        "/api/v1/platform/auth/heartbeat",
        headers=headers,
    ).status_code == 401


def test_account_license_allows_three_logins_from_unowned_device_code(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    owned_machine = "STOCK-OWNED-LOGIN-0001"
    unowned_machine = "STOCK-UNOWNED-LOGIN-0002"
    users.activate_licensed_machine(
        machine_code=owned_machine,
        registration_code="STOCK-OWNED-LOGIN-CODE",
        username="account_login_user",
        password="password123",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "account_login_user",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )

    monkeypatch.setattr(
        PlatformLicenseGuard,
        "verify",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        PlatformLicenseGuard,
        "resolve_entitlement",
        lambda self, *args, **kwargs: SimpleNamespace(
            payload={"MaxSessions": 3},
            valid=True,
            reason="授权有效",
            state="active",
            error="",
            machine_code=owned_machine,
        ),
    )

    async def _noop_heartbeat(self, *args, **kwargs) -> None:
        return None

    monkeypatch.setattr(
        LicenseActivationService,
        "heartbeat",
        _noop_heartbeat,
    )

    app = FastAPI()
    app.include_router(
        platform_auth_module.router,
        prefix="/api/v1/platform/auth",
    )
    headers = {"X-Device-Machine-Code": unowned_machine}
    credentials = {
        "username": "account_login_user",
        "password": "password123",
    }
    clients = [TestClient(app) for _ in range(4)]
    for client in clients:
        login = client.post(
            "/api/v1/platform/auth/login",
            json=credentials,
            headers=headers,
        )
        assert login.status_code == 200

    statuses = [
        client.post(
            "/api/v1/platform/auth/heartbeat",
            headers=headers,
        ).status_code
        for client in clients
    ]
    assert statuses == [401, 204, 204, 204]


def test_platform_heartbeat_report_is_throttled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_HEARTBEAT_REPORT_INTERVAL_SECONDS", "60")
    platform_auth_module._HEARTBEAT_LAST_SENT.clear()

    first = asyncio.run(
        platform_auth_module._should_report_heartbeat(
            user_id=7,
            machine_code="STOCK-HEARTBEAT-THROTTLE-0001",
            app_code="STOCK",
        )
    )
    second = asyncio.run(
        platform_auth_module._should_report_heartbeat(
            user_id=7,
            machine_code="STOCK-HEARTBEAT-THROTTLE-0001",
            app_code="STOCK",
        )
    )

    assert first is True
    assert second is False


def test_password_change_keeps_the_current_session_active(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    users.bootstrap(username="password_user", password="old-password-123")

    monkeypatch.setattr(
        PlatformLicenseGuard,
        "verify",
        lambda self, *args, **kwargs: None,
    )
    monkeypatch.setattr(
        PlatformLicenseGuard,
        "resolve_entitlement",
        lambda self, *args, **kwargs: SimpleNamespace(
            payload={"MaxSessions": 1},
            valid=True,
            reason="授权有效",
            state="active",
            error="",
            machine_code="STOCK-PASSWORD-MACHINE-0001",
        ),
    )

    async def _noop_heartbeat(self, *args, **kwargs) -> None:
        return None

    monkeypatch.setattr(
        LicenseActivationService,
        "heartbeat",
        _noop_heartbeat,
    )

    app = FastAPI()
    app.include_router(
        platform_auth_module.router,
        prefix="/api/v1/platform/auth",
    )
    client = TestClient(app)
    headers = {"X-Device-Machine-Code": "STOCK-PASSWORD-MACHINE-0001"}

    login = client.post(
        "/api/v1/platform/auth/login",
        json={"username": "password_user", "password": "old-password-123"},
        headers=headers,
    )
    assert login.status_code == 200

    changed = client.post(
        "/api/v1/platform/auth/change-password",
        json={
            "current_password": "old-password-123",
            "new_password": "new-password-456",
        },
        headers=headers,
    )
    assert changed.status_code == 204
    assert client.post(
        "/api/v1/platform/auth/heartbeat",
        headers=headers,
    ).status_code == 204


def test_invalid_platform_cookie_never_falls_back_to_main_admin_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "api.middlewares.auth._platform_auth_enabled",
        lambda: True,
    )
    monkeypatch.setattr(
        "api.middlewares.auth.resolve_platform_user",
        lambda _request: None,
    )
    monkeypatch.setattr("api.middlewares.auth.is_auth_enabled", lambda: True)
    monkeypatch.setattr("api.middlewares.auth.verify_session", lambda _value: True)

    app = FastAPI()
    app.add_middleware(AuthMiddleware)

    @app.get("/api/v1/probe")
    def probe() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)
    client.cookies.set("sp_session", "invalid-platform-session")
    client.cookies.set("dsa_session", "valid-main-session")
    response = client.get("/api/v1/probe")

    assert response.status_code == 401
    assert response.json()["error"] == "platform_session_invalid"


def test_chat_sessions_are_namespaced_and_cannot_cross_user_boundaries(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    users = PlatformUserService(database)
    first = users.bootstrap(username="first", password="password123")
    second = users.create_user(
        actor=first,
        username="second",
        password="password123",
        role="viewer",
    )

    first_session = f"platform_user_{int(first.id)}:shared-name"
    second_session = f"platform_user_{int(second.id)}:shared-name"
    with bind_user_data_scope(int(first.id)):
        DatabaseManager.get_instance().save_conversation_message(
            first_session,
            "user",
            "first private memory",
        )
    with bind_user_data_scope(int(second.id)):
        DatabaseManager.get_instance().save_conversation_message(
            second_session,
            "user",
            "second private memory",
        )

    monkeypatch.setattr(
        "api.middlewares.user_data_scope.resolve_platform_user",
        lambda _request: first,
    )
    app = FastAPI()
    app.add_middleware(PlatformUserDataScopeMiddleware)
    app.include_router(agent_router, prefix="/api/v1/agent")

    with TestClient(app) as client:
        sessions = client.get("/api/v1/agent/chat/sessions").json()["sessions"]
        own_messages = client.get(f"/api/v1/agent/chat/sessions/{first_session}")
        cross_user_messages = client.get(f"/api/v1/agent/chat/sessions/{second_session}")
        cross_user_delete = client.delete(f"/api/v1/agent/chat/sessions/{second_session}")

    assert [item["session_id"] for item in sessions] == [first_session]
    assert own_messages.status_code == 200
    assert [item["content"] for item in own_messages.json()["messages"]] == [
        "first private memory"
    ]
    assert cross_user_messages.status_code == 404
    assert cross_user_delete.status_code == 404


def test_background_tasks_keep_the_submitting_users_data_scope(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    user = PlatformUserService(database).bootstrap(
        username="background_user",
        password="password123",
    )
    queue = get_task_queue()

    with bind_user_data_scope(int(user.id)):
        task = queue.submit_background_task(
            lambda: {"user_id": get_user_data_user_id()},
            stock_code="scope-check",
        )

    future = queue._futures[task.task_id]
    assert future.result(timeout=10.0) == {"user_id": int(user.id)}
    assert get_user_data_user_id() is None


def test_one_day_trial_is_created_once_and_expires(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    machine_code = "STOCK-TRIAL-MACHINE-0001"

    first = service.start_machine_trial(machine_code=machine_code)
    second = service.start_machine_trial(machine_code=machine_code)
    assert first.id == second.id
    assert first.role == "admin"
    remaining = service.remaining_access_seconds(first)
    assert remaining is not None
    assert 86_000 <= remaining <= 86_400
    assert service.access_info(first)["access_type"] == "trial"

    with database.transaction(immediate=True) as session:
        trial = session.query(PlatformMachineTrial).one()
        trial.expires_at = utcnow_naive()
    with pytest.raises(PlatformUserError, match="expired"):
        service.ensure_user_access(first)
    with pytest.raises(PlatformUserError, match="expired"):
        service.start_machine_trial(machine_code=machine_code)


@pytest.mark.parametrize(
    ("payload", "expected_valid", "expected_state"),
    [
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": True,
                "daysRemaining": 0,
            },
            True,
            "active",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": 7,
                "expiryDate": (utcnow_naive() + timedelta(days=7)).isoformat(),
            },
            True,
            "active",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": 30,
                "expiryDate": (utcnow_naive() + timedelta(days=30)).isoformat(),
            },
            True,
            "active",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": 365,
                "expiryDate": (utcnow_naive() + timedelta(days=365)).isoformat(),
            },
            True,
            "active",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": -1,
                "expiryDate": (utcnow_naive() - timedelta(minutes=1)).isoformat(),
            },
            False,
            "expired",
        ),
        (
            {
                "registered": True,
                "revoked": True,
                "isPermanent": False,
                "daysRemaining": 30,
            },
            False,
            "revoked",
        ),
        (
            {
                "registered": False,
                "revoked": False,
                "notFound": True,
            },
            False,
            "unregistered",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": 30,
                "expiryDate": (utcnow_naive() + timedelta(days=30)).isoformat(),
            },
            True,
            "active",
        ),
        (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": False,
                "daysRemaining": 30,
                "expiryDate": (
                    utcnow_naive() + timedelta(days=30)
                ).replace(tzinfo=None).isoformat() + "+08:00",
            },
            True,
            "active",
        ),
    ],
)
def test_license_duration_states_cover_week_month_year_permanent_revoke_and_restore(
    payload: dict,
    expected_valid: bool,
    expected_state: str,
) -> None:
    valid, _reason, state = PlatformLicenseGuard()._evaluate(payload)
    assert valid is expected_valid
    assert state == expected_state


def test_client_machine_code_is_ignored_for_device_identity() -> None:
    client_code = "STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF"

    class FakeRequest:
        headers = {"X-Device-Machine-Code": client_code}

    resolved = resolve_request_machine_code(FakeRequest())
    token = create_session_token(
        user_id=1,
        role="viewer",
        token_version=1,
        machine_code=resolved,
    )
    payload = verify_session_token(token)

    # The device identity always comes from the host, never from the caller.
    assert resolved == get_machine_code()
    assert resolved != client_code
    assert payload is not None
    assert payload["machine"] == resolved


def test_current_valid_device_is_used_without_rebinding_account_primary(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    old_machine = "STOCK-OLD-PRIMARY-0001"
    current_machine = "STOCK-CURRENT-DEVICE-0002"
    user = service.activate_licensed_machine(
        machine_code=old_machine,
        registration_code="STOCK-CURRENT-CODE",
        username="current_device_user",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "当前设备用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )

    def fake_status(self, *, machine_code, app_code=None):
        if machine_code == current_machine:
            return {
                "registered": True,
                "revoked": False,
                "notFound": False,
                "isPermanent": False,
                "expiryDate": "2027-09-20T12:02:16",
                "daysRemaining": 364,
                "licenseType": "Professional",
                "licenseId": "L-CURRENT",
            }
        return {
            "registered": False,
            "revoked": False,
            "notFound": True,
            "isPermanent": False,
            "licenseType": "Trial",
            "licenseId": "L-OLD",
        }

    monkeypatch.setattr(LicenseActivationService, "status", fake_status)
    PlatformLicenseGuard.clear_for_user(user)

    resolution = PlatformLicenseGuard().resolve_entitlement(
        user,
        current_machine_code=current_machine,
        force=True,
    )

    assert resolution.valid is True
    assert resolution.machine_code == current_machine
    assert resolution.payload["licenseId"] == "L-CURRENT"
    assert service.primary_device_machine_code(user) == old_machine


def test_account_primary_license_does_not_authorize_another_host(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    licensed_host = "STOCK-LICENSED-HOST-0001"
    other_host = "STOCK-OTHER-HOST-0002"
    user = service.activate_licensed_machine(
        machine_code=licensed_host,
        registration_code="STOCK-HOST-BOUND-CODE",
        username="host_bound_user",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "换机用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )

    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": True,
                "licenseType": "Professional",
            }
            if machine_code == licensed_host
            else {"registered": False, "notFound": True, "revoked": False}
        ),
    )
    # Tests run inside the start-up grace window; disable it so an unregistered
    # host is evaluated instead of tolerated.
    monkeypatch.setattr(PlatformLicenseGuard, "_update_grace_seconds", 0.0)
    PlatformLicenseGuard.clear_for_user(user)

    # The seat stays valid for the machine it was activated on ...
    PlatformLicenseGuard().verify(user, force=True, machine_code=licensed_host)

    # ... but it must not authorize a different host.
    with pytest.raises(PlatformLicenseDenied):
        PlatformLicenseGuard().verify(user, force=True, machine_code=other_host)


def test_authenticated_account_can_move_license_to_current_device(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    service = PlatformUserService(database)
    old_machine = "STOCK-OLD-LICENSE-0001"
    current_machine = "STOCK-NEW-LICENSE-0002"
    user = service.activate_licensed_machine(
        machine_code=old_machine,
        registration_code="STOCK-MOVE-LICENSE-CODE",
        username="move_license_user",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "迁移用户",
                "type": "Professional",
                "expirationDate": "2027-09-20T12:02:16",
                "isPermanent": False,
            },
        },
    )
    bound: dict[str, str] = {}

    def fake_status(self, *, machine_code, app_code=None):
        if machine_code == current_machine and bound:
            return {
                "registered": True,
                "revoked": False,
                "notFound": False,
                "isPermanent": False,
                "expiryDate": "2027-09-20T12:02:16",
                "daysRemaining": 364,
                "licenseType": "Professional",
                "licenseId": "L-MOVED",
            }
        if machine_code == current_machine:
            return {
                "registered": False,
                "revoked": False,
                "notFound": True,
                "isPermanent": False,
                "licenseType": "",
                "licenseId": "",
            }
        return {
            "registered": True,
            "revoked": False,
            "notFound": False,
            "isPermanent": False,
            "expiryDate": "2027-09-20T12:02:16",
            "daysRemaining": 364,
            "licenseType": "Professional",
            "licenseId": "L-OLD",
        }

    def fake_bind_machine(self, *, machine_code, payload):
        bound["machine_code"] = machine_code
        bound["license_id"] = payload["licenseId"]
        return {
            "Success": True,
            "LicenseId": "L-MOVED",
            "ExpirationDate": payload["expiryDate"],
            "IsPermanent": False,
        }

    monkeypatch.setattr(LicenseActivationService, "status", fake_status)
    monkeypatch.setattr(LicenseActivationService, "bind_machine", fake_bind_machine)
    monkeypatch.setattr(
        platform_auth_module,
        "_current_user",
        lambda request, **kwargs: user,
    )
    monkeypatch.setattr(
        platform_auth_module,
        "_request_machine_code",
        lambda request: current_machine,
    )
    PlatformLicenseGuard.clear_for_user(user)
    request = SimpleNamespace(
        headers={"X-Device-Machine-Code": current_machine},
        cookies={},
        client=SimpleNamespace(host="127.0.0.1"),
        state=SimpleNamespace(request_id="rebind-test"),
    )

    detail = asyncio.run(
        platform_auth_module.platform_rebind_current_device(request)
    )

    assert bound == {
        "machine_code": current_machine,
        "license_id": "L-OLD",
    }
    assert detail.machine_code == current_machine
    assert detail.entitlement_machine_code == current_machine
    assert detail.machine_matches_entitlement is True
    assert detail.registration.license_id == "L-MOVED"
    assert service.primary_device_machine_code(user) == current_machine


def test_licensed_account_binds_additional_browser_to_primary_device(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    primary_machine = "STOCK-PRIMARY-DEVICE-0001"
    second_browser = "STOCK-SECOND-BROWSER-0002"
    user = service.activate_licensed_machine(
        machine_code=primary_machine,
        registration_code="STOCK-ACCOUNT-CODE",
        username="stock_account",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "账号用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    authenticated = service.authenticate(
        username="stock_account",
        password="account-password",
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": True,
            "licenseType": "Professional",
        },
    )

    PlatformLicenseGuard.clear_for_user(authenticated)
    PlatformLicenseGuard().verify(
        authenticated,
        force=True,
        machine_code=second_browser,
    )
    service.bind_device(authenticated, second_browser)

    assert service.primary_device_machine_code(user) == primary_machine
    with database.session() as session:
        bindings = (
            session.query(PlatformDeviceBinding)
            .filter(PlatformDeviceBinding.user_id == int(user.id))
            .all()
        )
    assert {binding.machine_code for binding in bindings} == {
        primary_machine,
        second_browser,
    }


def test_licensed_account_can_move_to_new_machine_without_duplicate_account(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    old_machine = "STOCK-OLD-MACHINE-0001"
    new_machine = "STOCK-NEW-MACHINE-0002"
    user = service.activate_licensed_machine(
        machine_code=old_machine,
        registration_code="STOCK-MOVE-CODE",
        username="moving_account",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "换机用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )

    moved = service.activate_licensed_machine(
        machine_code=new_machine,
        registration_code="STOCK-MOVE-CODE",
        username="moving_account",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "换机用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )

    assert int(moved.id) == int(user.id)
    assert service.primary_device_machine_code(moved) == new_machine
    with database.session() as session:
        licenses = list(
            session.scalars(
                select(PlatformMachineLicense).where(
                    PlatformMachineLicense.user_id == int(user.id)
                )
            )
        )
        bindings = list(
            session.scalars(
                select(PlatformDeviceBinding).where(
                    PlatformDeviceBinding.user_id == int(user.id)
                )
            )
        )
    assert len(licenses) == 1
    assert licenses[0].machine_key == hashlib.sha256(
        new_machine.encode("utf-8")
    ).hexdigest()
    assert next(binding for binding in bindings if binding.is_primary).machine_code == new_machine


def test_licensed_account_move_requires_existing_password(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    service.activate_licensed_machine(
        machine_code="STOCK-OLD-MACHINE-0003",
        registration_code="STOCK-MOVE-CODE-2",
        username="secure_account",
        password="account-password",
        license_payload={"success": True, "licenseInfo": {"isPermanent": True}},
    )

    with pytest.raises(PlatformUserError) as exc_info:
        service.activate_licensed_machine(
            machine_code="STOCK-NEW-MACHINE-0004",
            registration_code="STOCK-MOVE-CODE-2",
            username="secure_account",
            password="wrong-password",
            license_payload={"success": True, "licenseInfo": {"isPermanent": True}},
        )

    assert exc_info.value.code == "invalid_credentials"


def test_remote_license_guard_blocks_revoked_machine_and_recovers(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.activate_licensed_machine(
        machine_code="STOCK-LICENSE-MACHINE-0001",
        registration_code="STOCK-VALID-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "Licensed User",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": True,
            "licenseType": "Professional",
        },
    )
    PlatformLicenseGuard.clear_for_user(user)
    PlatformLicenseGuard().verify(user)

    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": True,
            "isPermanent": False,
        },
    )
    with pytest.raises(PlatformLicenseDenied, match="吊销"):
        PlatformLicenseGuard().verify(user, force=True)
    blocked = service.get_user(int(user.id))
    assert blocked is not None
    assert blocked.status == "active"

    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": True,
            "licenseType": "Professional",
        },
    )
    PlatformLicenseGuard().verify(user, force=True)
    recovered = service.get_user(int(user.id))
    assert recovered is not None
    assert recovered.status == "active"


def test_remote_license_guard_does_not_bypass_administrator(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.bootstrap(
        username="revoked_admin",
        password="admin-password",
        display_name="被吊销管理员",
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": True,
            "isPermanent": False,
            "licenseType": "Expired",
        },
    )
    PlatformLicenseGuard.clear_for_user(user)

    with pytest.raises(PlatformLicenseDenied, match="吊销"):
        PlatformLicenseGuard().verify(user, force=True)


def test_administrator_license_check_does_not_steal_machine_license_row(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    admin = service.bootstrap(
        username="shared_admin",
        password="admin-password",
        display_name="共享管理员",
    )
    machine_code = "STOCK-SHARED-MACHINE-0001"
    licensed = service.activate_licensed_machine(
        machine_code=machine_code,
        registration_code="STOCK-SHARED-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "授权用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": True,
            "licenseType": "Professional",
        },
    )

    PlatformLicenseGuard.clear_for_user(admin)
    PlatformLicenseGuard().verify(admin, force=True)
    PlatformLicenseGuard.clear_for_user(licensed)
    PlatformLicenseGuard().verify(licensed, force=True)

    with database.session() as session:
        rows = session.query(PlatformMachineLicense).all()
    assert len(rows) == 1
    assert int(rows[0].user_id) == int(licensed.id)


def test_remote_license_updates_do_not_disconnect_active_session(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.activate_licensed_machine(
        machine_code="STOCK-UPDATE-MACHINE-0001",
        registration_code="STOCK-UPDATE-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "更新用户",
                "type": "Professional",
                "expirationDate": "2027-01-01T00:00:00",
                "isPermanent": False,
            },
        },
    )
    token_version = int(user.token_version or 1)
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": False,
            "expiryDate": "2028-01-01T00:00:00",
            "daysRemaining": 730,
            "licenseType": "Enterprise",
        },
    )

    PlatformLicenseGuard().verify(user, force=True)

    assert user.status == "active"
    assert int(user.token_version or 1) == token_version
    access = service.access_info(user)
    assert access["plan"] == "Enterprise"
    assert access["expires_at"] == "2028-01-01T00:00:00"


def test_unregistered_during_remote_license_replacement_keeps_session_temporarily(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.activate_licensed_machine(
        machine_code="STOCK-REPLACE-MACHINE-0001",
        registration_code="STOCK-REPLACE-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "替换用户",
                "type": "Professional",
                "expirationDate": "2027-01-01T00:00:00",
                "isPermanent": False,
            },
        },
    )
    token_version = int(user.token_version or 1)
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "isPermanent": False,
            "expiryDate": "2027-01-01T00:00:00",
            "daysRemaining": 100,
        },
    )
    PlatformLicenseGuard.clear_for_user(user)
    PlatformLicenseGuard().verify(user, force=True)

    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": False,
            "notFound": True,
            "revoked": False,
            "isPermanent": False,
        },
    )
    PlatformLicenseGuard().verify(user, force=True)
    assert user.status == "active"
    assert int(user.token_version or 1) == token_version

    monkeypatch.setattr(PlatformLicenseGuard, "_update_grace_seconds", -1.0)
    with pytest.raises(PlatformLicenseDenied, match="未在授权中心注册"):
        PlatformLicenseGuard().verify(user, force=True)


def test_license_status_falls_back_to_same_machine_legacy_jyai_record(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    calls: list[str] = []
    migrations: list[tuple[str, str]] = []
    monkeypatch.setattr(
        LicenseActivationService,
        "_legacy_migration_attempts",
        {},
    )

    def fake_fetch_status(self, *, base_url, machine_code, app_code):
        calls.append(app_code)
        if app_code == "JYAI":
            return {
                "registered": True,
                "revoked": False,
                "notFound": False,
                "isPermanent": False,
                "expiryDate": "2027-01-01T00:00:00",
                "daysRemaining": 365,
                "userName": "旧版用户",
                "licenseType": "Professional",
                "licenseId": "L-LEGACY",
            }
        return {
            "registered": False,
            "revoked": False,
            "notFound": True,
            "isPermanent": False,
        }

    monkeypatch.setattr(
        LicenseActivationService,
        "_fetch_status_payload",
        fake_fetch_status,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "migrate_legacy_app_code",
        lambda self, *, machine_code, payload: migrations.append(
            (machine_code, payload["licenseId"])
        ) or True,
    )

    payload = LicenseActivationService().status(
        machine_code="STOCK-LEGACY-MACHINE-0001",
        app_code="STOCK",
    )

    assert calls == ["STOCK", "JYAI"]
    assert payload["registered"] is True
    assert payload["licenseId"] == "L-LEGACY"
    assert payload["legacyAppCode"] == "JYAI"
    assert payload["requestedAppCode"] == "STOCK"
    assert migrations == [("STOCK-LEGACY-MACHINE-0001", "L-LEGACY")]


def test_license_status_prefers_stronger_legacy_license_over_stock_trial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    calls: list[str] = []
    migrations: list[tuple[str, str]] = []
    monkeypatch.setattr(
        LicenseActivationService,
        "_legacy_migration_attempts",
        {},
    )

    def fake_fetch_status(self, *, base_url, machine_code, app_code):
        calls.append(app_code)
        if app_code == "JYAI":
            return {
                "registered": True,
                "revoked": False,
                "notFound": False,
                "isPermanent": False,
                "expiryDate": "2027-09-20T12:02:16",
                "daysRemaining": 364,
                "userName": "高级用户",
                "licenseType": "Professional",
                "licenseId": "L-STRONG",
            }
        return {
            "registered": True,
            "revoked": False,
            "notFound": False,
            "isPermanent": False,
            "expiryDate": "2026-10-20T08:49:57",
            "daysRemaining": 29,
            "userName": "高级用户",
            "licenseType": "Trial",
            "licenseId": "L-TRIAL",
        }

    monkeypatch.setattr(
        LicenseActivationService,
        "_fetch_status_payload",
        fake_fetch_status,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "migrate_legacy_app_code",
        lambda self, *, machine_code, payload: migrations.append(
            (machine_code, payload["licenseId"])
        ) or True,
    )

    payload = LicenseActivationService().status(
        machine_code="STOCK-STRONG-MACHINE-0001",
        app_code="STOCK",
    )

    assert calls == ["STOCK", "JYAI"]
    assert payload["registered"] is True
    assert payload["licenseId"] == "L-STRONG"
    assert payload["licenseType"] == "Professional"
    assert migrations == [("STOCK-STRONG-MACHINE-0001", "L-STRONG")]


def test_legacy_migration_runs_when_monotonic_is_below_retry_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新机器开机时长 < 迁移重试间隔时，首次 JYAI 回退仍要触发迁移。

    ``time.monotonic()`` 是开机时长；CI 的 runner 刚启动时可能只有几百秒，
    旧实现用 ``0.0`` 表示「从未尝试」，会把首次迁移误判成「刚试过」而跳过。
    """
    import src.stock_platform.license_activation as license_activation_module

    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    monkeypatch.setattr(LicenseActivationService, "_legacy_migration_attempts", {})
    monkeypatch.setattr(license_activation_module.time, "monotonic", lambda: 12.5)
    migrations: list[tuple[str, str]] = []

    def fake_fetch_status(self, *, base_url, machine_code, app_code):
        if app_code == "JYAI":
            return {
                "registered": True,
                "revoked": False,
                "notFound": False,
                "isPermanent": False,
                "expiryDate": "2027-01-01T00:00:00",
                "daysRemaining": 365,
                "licenseType": "Professional",
                "licenseId": "L-FRESH",
            }
        return {
            "registered": False,
            "revoked": False,
            "notFound": True,
            "isPermanent": False,
        }

    monkeypatch.setattr(
        LicenseActivationService,
        "_fetch_status_payload",
        fake_fetch_status,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "migrate_legacy_app_code",
        lambda self, *, machine_code, payload: migrations.append(
            (machine_code, payload["licenseId"])
        ) or True,
    )

    first = LicenseActivationService().status(
        machine_code="STOCK-FRESH-MACHINE-0001",
        app_code="STOCK",
    )
    assert first["licenseId"] == "L-FRESH"
    assert migrations == [("STOCK-FRESH-MACHINE-0001", "L-FRESH")]

    # 同一机器在窗口期内再次回退 → 仍按节流跳过，避免重复请求授权中心
    LicenseActivationService().status(
        machine_code="STOCK-FRESH-MACHINE-0001",
        app_code="STOCK",
    )
    assert len(migrations) == 1


def test_license_status_does_not_fallback_after_stock_record_is_revoked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    calls: list[str] = []

    def fake_fetch_status(self, *, base_url, machine_code, app_code):
        calls.append(app_code)
        return {
            "registered": True,
            "revoked": True,
            "notFound": False,
            "isPermanent": False,
        }

    monkeypatch.setattr(
        LicenseActivationService,
        "_fetch_status_payload",
        fake_fetch_status,
    )

    payload = LicenseActivationService().status(
        machine_code="STOCK-REVOKED-MACHINE-0001",
        app_code="STOCK",
    )

    assert calls == ["STOCK"]
    assert payload["revoked"] is True


def test_authorization_detail_checks_remote_license_for_administrator(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.bootstrap(
        username="remote_admin",
        password="admin-password",
        display_name="远端管理员",
    )
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    monkeypatch.setattr(
        platform_auth_module,
        "_current_user",
        lambda request, **kwargs: user,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "notFound": False,
            "isPermanent": False,
            "expiryDate": "2026-12-31T00:00:00",
            "daysRemaining": 103,
            "userName": "远端管理员",
            "licenseType": "Professional",
            "licenseId": "L-ADMIN-REMOTE",
        },
    )

    detail = asyncio.run(
        platform_auth_module.platform_authorization_detail(object(), refresh=True)
    )

    assert detail.registration.status == "active"
    assert detail.registration.license_id == "L-ADMIN-REMOTE"
    assert detail.registration.days_remaining == 103
    assert detail.registration.is_permanent is False


def test_auth_status_uses_remote_revocation_for_administrator(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.bootstrap(
        username="status_admin",
        password="admin-password",
        display_name="状态管理员",
    )
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    monkeypatch.setattr(
        platform_auth_module,
        "_current_user",
        lambda request, **kwargs: user,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": True,
            "notFound": False,
            "isPermanent": False,
            "expiryDate": "2026-09-18T14:41:58",
            "daysRemaining": -1,
            "licenseType": "Expired",
        },
    )

    request = SimpleNamespace(
        state=SimpleNamespace(request_id="admin-revocation-status"),
        client=SimpleNamespace(host="127.0.0.1"),
    )
    status = asyncio.run(platform_auth_module.platform_auth_status(request))

    assert status.authenticated is True
    assert status.access is not None
    assert status.access.label == "已吊销"
    assert status.access.is_permanent is False
    assert status.access.expires_at is None


def test_auth_status_exposes_account_machine_code_for_new_browser(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    primary_machine = "STOCK-PRIMARY-ACCOUNT-0001"
    current_machine = "STOCK-NEW-BROWSER-0002"
    user = service.activate_licensed_machine(
        machine_code=primary_machine,
        registration_code="STOCK-ACCOUNT-MACHINE-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "账号机器码用户",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    monkeypatch.setattr(
        platform_auth_module,
        "_current_user",
        lambda request, **kwargs: user,
    )
    monkeypatch.setattr(
        platform_auth_module,
        "_request_machine_code",
        lambda request: current_machine,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: (
            {
                "registered": True,
                "revoked": False,
                "isPermanent": True,
                "licenseType": "Professional",
                "licenseId": "L-ACCOUNT",
            }
            if machine_code == current_machine
            else {
                "registered": False,
                "notFound": True,
                "revoked": False,
            }
        ),
    )

    request = SimpleNamespace(
        state=SimpleNamespace(request_id="new-browser-account-code"),
        client=SimpleNamespace(host="127.0.0.1"),
    )
    status = asyncio.run(platform_auth_module.platform_auth_status(request))

    assert status.authenticated is True
    assert status.machine_code == current_machine
    assert status.account_machine_code == current_machine
    assert service.primary_device_machine_code(user) == current_machine


def test_heartbeat_reports_legacy_app_code_after_compatibility_fallback(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.bootstrap(
        username="heartbeat_admin",
        password="admin-password",
        display_name="心跳管理员",
    )
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": True,
            "legacyAppCode": "JYAI",
            "appCode": "JYAI",
        },
    )

    async def fake_heartbeat(
        self,
        *,
        machine_code,
        user_name="",
        status="",
        app_code=None,
    ):
        captured["machine_code"] = machine_code
        captured["app_code"] = app_code

    monkeypatch.setattr(
        LicenseActivationService,
        "heartbeat",
        fake_heartbeat,
    )

    asyncio.run(
        platform_auth_module._report_heartbeat(
            user,
            "STOCK-HEARTBEAT-MACHINE-0001",
        )
    )

    assert captured["machine_code"]
    assert captured["app_code"] == "JYAI"


def test_authorization_detail_registration_status_matches_remote_contract() -> None:
    access = {
        "access_type": "licensed",
        "label": "注册版",
        "is_permanent": False,
        "expires_at": "2026-12-31T00:00:00",
    }

    assert _registration_status(
        access=access,
        remote={"registered": True, "revoked": False, "isPermanent": False},
    ) == ("active", "授权有效")
    assert _registration_status(
        access=access,
        remote={"registered": True, "revoked": True, "isPermanent": False},
    ) == ("revoked", "已吊销")
    assert _registration_status(
        access=access,
        remote={"registered": False, "notFound": True},
    ) == ("unregistered", "未在授权中心注册")


def test_authorization_detail_exposes_registration_device_and_vendor(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    user = service.activate_licensed_machine(
        machine_code="STOCK-DETAIL-MACHINE-0001",
        registration_code="STOCK-DETAIL-CODE",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "详情用户",
                "type": "Professional",
                "expirationDate": "2027-01-01T00:00:00",
                "isPermanent": False,
            },
        },
    )
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local")
    monkeypatch.setattr(
        platform_auth_module,
        "_current_user",
        lambda request, **kwargs: user,
    )
    monkeypatch.setattr(
        LicenseActivationService,
        "status",
        lambda self, *, machine_code, app_code=None: {
            "registered": True,
            "revoked": False,
            "notFound": False,
            "isPermanent": False,
            "expiryDate": "2027-01-01T00:00:00",
            "daysRemaining": 103,
            "userName": "详情用户",
            "licenseType": "Professional",
            "licenseId": "L-STOCK-DETAIL",
            "MaxSessions": 3,
            "companyName": "示例科技",
            "contactPhone": "13800000000",
            "email": "detail@example.com",
            "remark": "年度授权",
            "createdAt": "2026-01-01T00:00:00",
        },
    )

    detail = asyncio.run(
        platform_auth_module.platform_authorization_detail(object(), refresh=True)
    )

    assert detail.registration.status == "active"
    assert detail.registration.registration_code_label == "已绑定本机"
    assert detail.registration.license_id == "L-STOCK-DETAIL"
    assert detail.registration.max_sessions == 3
    assert detail.registration.company_name == "示例科技"
    assert detail.registration.days_remaining == 103
    assert detail.device.hostname
    assert detail.vendor.app_code == "STOCK"
    assert detail.vendor.license_service_configured is True


def test_file_published_membership_notices_are_loaded_independently(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    membership_file = tmp_path / "stock.json"
    authorization_file = tmp_path / "stock1.json"
    membership_file.write_text(
        json.dumps(
            {
                "title": "会员公告",
                "message": "会员服务正常",
                "updated_at": "2026-09-26",
                "items": [{"title": "续费", "content": "联系管理员"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    authorization_file.write_text(
        json.dumps(
            {
                "title": "授权公告",
                "content": "恢复授权后 30 秒内生效",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("STOCK_PLATFORM_MEMBERSHIP_INFO_FILE", str(membership_file))
    monkeypatch.setenv("STOCK_PLATFORM_AUTHORIZATION_NOTICE_FILE", str(authorization_file))

    membership = _load_membership_notice()
    authorization = _load_authorization_notice()

    assert membership.available is True
    assert membership.title == "会员公告"
    assert membership.content == "会员服务正常"
    assert membership.items[0].content == "联系管理员"
    assert authorization.available is True
    assert authorization.title == "授权公告"
    assert authorization.content == "恢复授权后 30 秒内生效"


def test_published_notice_falls_back_to_remote_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        headers = {
            "content-type": "application/json",
            "last-modified": "Sat, 26 Sep 2026 00:00:00 GMT",
        }
        text = '{"title":"远程会员公告","content":"远程文件已发布"}'

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, _url: str, **_kwargs) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setenv(
        "STOCK_PLATFORM_MEMBERSHIP_INFO_FILE",
        str(tmp_path / "missing.json"),
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_MEMBERSHIP_INFO_URL",
        "https://jiayiai.vip/download/stock.json",
    )
    monkeypatch.setattr("httpx.Client", FakeClient)

    notice = _load_membership_notice()

    assert notice.available is True
    assert notice.title == "远程会员公告"
    assert notice.content == "远程文件已发布"


def test_published_notice_prefers_newer_remote_over_stale_local(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    membership_file = tmp_path / "stock.json"
    membership_file.write_text(
        json.dumps(
            {
                "title": "旧会员公告",
                "content": "旧内容",
                "updated_at": "2026-09-20",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    os.utime(membership_file, (0, 0))

    class FakeResponse:
        headers = {
            "content-type": "application/json",
            "last-modified": "Sat, 26 Sep 2026 00:00:00 GMT",
        }
        text = '{"title":"新会员公告","content":"新内容","updated_at":"2026-09-26"}'

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, _url: str, **_kwargs) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setenv("STOCK_PLATFORM_MEMBERSHIP_INFO_FILE", str(membership_file))
    monkeypatch.setenv(
        "STOCK_PLATFORM_MEMBERSHIP_INFO_URL",
        "https://jiayiai.vip/download/stock.json",
    )
    monkeypatch.setattr("httpx.Client", FakeClient)

    notice = _load_membership_notice()

    assert notice.title == "新会员公告"
    assert notice.content == "新内容"


def test_license_max_sessions_accepts_camel_case_response() -> None:
    assert _max_sessions_from_license_payload({"maxSessions": 3}) == 3
    assert _max_sessions_from_license_payload(
        {"LicenseInfo": {"maxSessions": 4}}
    ) == 4


def test_owned_machine_codes_only_returns_account_licensed_devices(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    owned_machine = "STOCK-OWNED-DEVICE-0001"
    other_machine = "STOCK-OTHER-DEVICE-0002"

    user = service.activate_licensed_machine(
        machine_code=owned_machine,
        registration_code="STOCK-OWNED-DEVICE-CODE",
        username="owned_device_user",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "owned_device_user",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    service.bind_device(user, other_machine)

    assert service.owned_machine_codes(user) == [owned_machine]
    assert service.user_owns_machine_license(user, owned_machine) is True
    assert service.user_owns_machine_license(user, other_machine) is False


def test_account_session_limit_uses_only_owned_licenses(
    platform_env: tuple[StockPlatformDatabase, PlatformUserDatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database, _user_databases = platform_env
    service = PlatformUserService(database)
    owned_machine = "STOCK-ACCOUNT-LICENSE-0001"
    second_owned_machine = "STOCK-ACCOUNT-LICENSE-0003"
    unowned_machine = "STOCK-UNOWNED-REQUEST-0002"

    user = service.activate_licensed_machine(
        machine_code=owned_machine,
        registration_code="STOCK-ACCOUNT-LICENSE-CODE",
        username="account_limit_user",
        password="account-password",
        license_payload={
            "success": True,
            "licenseInfo": {
                "userName": "account_limit_user",
                "type": "Professional",
                "isPermanent": True,
            },
        },
    )
    service.bind_device(user, unowned_machine)
    service.bind_device(user, second_owned_machine)
    with database.transaction(immediate=True) as session:
        session.add(
            PlatformMachineLicense(
                machine_key=hashlib.sha256(
                    second_owned_machine.encode("utf-8")
                ).hexdigest(),
                user_id=int(user.id),
                plan="Professional",
                is_permanent=True,
                registration_code_hash="",
            )
        )

    def fake_status(self, *, machine_code, app_code=None):
        limits = {
            owned_machine: 3,
            second_owned_machine: 5,
            unowned_machine: 9,
        }
        return {
            "registered": True,
            "revoked": False,
            "notFound": False,
            "isPermanent": True,
            "maxSessions": limits[machine_code],
        }

    monkeypatch.setattr(LicenseActivationService, "status", fake_status)
    PlatformLicenseGuard.clear_for_user(user)
    with PlatformLicenseGuard._lock:
        PlatformLicenseGuard._cache.clear()
        PlatformLicenseGuard._resolution_cache.clear()

    assert _account_max_sessions(user) == 5
