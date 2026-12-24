# -*- coding: utf-8 -*-
"""P1-7 管理员会话 → 平台 admin 主体桥接测试（隔离临时平台库，不碰真实平台库）。

验证：
1. 桥接核心安全边界（开关、管理员认证、管理员 cookie、平台 cookie 混淆护栏）；
2. 幂等创建/复用平台 admin 主体，ORM 属性脱离 session 后可安全读取；
3. 端到端全链路：AuthMiddleware、require_platform_user、端点内 resolve_platform_user、
   user_data_scope 数据隔离对管理员会话一致生效，且权限与数据归属正确。
"""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from api import deps as api_deps
from api.middlewares import auth as auth_mw
from api.middlewares.user_data_scope import PlatformUserDataScopeMiddleware
from api.platform_session import resolve_platform_user
from src.auth import COOKIE_NAME
from src.stock_platform import admin_bridge
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import PlatformUser
from src.stock_platform.security import SESSION_COOKIE_NAME
from src.stock_platform.users import PlatformUserService


@pytest.fixture
def bridge_env(monkeypatch, tmp_path):
    url = f"sqlite:///{tmp_path / 'platform.db'}"
    monkeypatch.setattr(StockPlatformDatabase, "_database_url", staticmethod(lambda: url))
    StockPlatformDatabase.reset_instance()
    db = StockPlatformDatabase(db_url=url)
    monkeypatch.setattr(
        admin_bridge, "PlatformUserService", lambda: PlatformUserService(database=db)
    )
    monkeypatch.setattr(admin_bridge, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(admin_bridge, "verify_session", lambda cookie: cookie == "good-admin")
    monkeypatch.setenv(admin_bridge.BRIDGE_ENABLED_ENV, "true")
    admin_bridge.clear_admin_bridge_cache()

    def _req(cookies: dict[str, str]) -> Request:
        from starlette.requests import Request as StarletteRequest

        raw = "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()
        return StarletteRequest(
            {
                "type": "http",
                "path": "/api/v1/ping",
                "method": "GET",
                "headers": [(b"cookie", raw)] if raw else [],
                "query_string": b"",
                "root_path": "",
            }
        )

    yield {"db": db, "req": _req}
    admin_bridge.clear_admin_bridge_cache()
    StockPlatformDatabase.reset_instance()


def _create_platform_user(db, username: str, role: str = "viewer") -> int:
    with db.transaction(immediate=True) as session:
        u = PlatformUser(
            username=username,
            password_hash="x",
            role=role,
            status="active",
            display_name=username,
        )
        session.add(u)
        session.flush()
        uid = int(u.id)
    return uid


# ---------------------------------------------------------------------------
# 1. 桥接核心安全边界
# ---------------------------------------------------------------------------


def test_valid_admin_session_bridges_to_platform_admin(bridge_env):
    u = admin_bridge.resolve_admin_bridge_user(bridge_env["req"]({COOKIE_NAME: "good-admin"}))
    assert u is not None
    assert u.role == "admin" and u.status == "active" and int(u.id) > 0
    # ORM 属性在 session 关闭后仍可访问，password_hash 非空且不可用于弱密码登录
    assert u.password_hash and len(u.password_hash) > 20


def test_bridge_is_idempotent_and_reuses_existing_admin(bridge_env):
    db = bridge_env["db"]
    boss_id = _create_platform_user(db, "boss", role="admin")
    admin_bridge.clear_admin_bridge_cache()
    u1 = admin_bridge.resolve_admin_bridge_user(bridge_env["req"]({COOKIE_NAME: "good-admin"}))
    admin_bridge.clear_admin_bridge_cache()
    u2 = admin_bridge.resolve_admin_bridge_user(bridge_env["req"]({COOKIE_NAME: "good-admin"}))
    assert u1.id == boss_id and u2.id == boss_id
    # 已有真实 admin 时不额外创建桥接账号
    assert u1.username == "boss"


def test_bridge_creates_single_principal_under_consecutive_calls(bridge_env):
    db = bridge_env["db"]
    admin_bridge.clear_admin_bridge_cache()
    u1 = admin_bridge.resolve_admin_bridge_user(bridge_env["req"]({COOKIE_NAME: "good-admin"}))
    admin_bridge.clear_admin_bridge_cache()
    u2 = admin_bridge.resolve_admin_bridge_user(bridge_env["req"]({COOKIE_NAME: "good-admin"}))
    assert int(u1.id) == int(u2.id)
    from sqlalchemy import func, select

    with db.session() as session:
        count = session.scalar(select(func.count(PlatformUser.id)))
    assert int(count or 0) == 1


@pytest.mark.parametrize(
    "env_value,admin_auth,cookies",
    [
        ("false", True, {COOKIE_NAME: "good-admin"}),
        ("true", False, {COOKIE_NAME: "good-admin"}),
        ("true", True, {COOKIE_NAME: "bad-admin"}),
        ("true", True, {}),
        # 携带失效平台 cookie + 有效管理员 cookie：绝不桥接（防身份混淆）
        ("true", True, {COOKIE_NAME: "good-admin", SESSION_COOKIE_NAME: "invalid-platform-token"}),
    ],
)
def test_bridge_rejects_unsafe_conditions(bridge_env, monkeypatch, env_value, admin_auth, cookies):
    monkeypatch.setenv(admin_bridge.BRIDGE_ENABLED_ENV, env_value)
    monkeypatch.setattr(admin_bridge, "is_auth_enabled", lambda: admin_auth)
    assert admin_bridge.resolve_admin_bridge_user(bridge_env["req"](cookies)) is None


def test_bridge_does_not_override_valid_platform_session(bridge_env, monkeypatch):
    """有平台会话时优先返回真实平台用户，不替换为桥接 admin。"""
    db = bridge_env["db"]
    viewer_id = _create_platform_user(db, "alice", role="viewer")
    monkeypatch.setattr(
        "api.platform_session.verify_session_token",
        lambda token: {"sub": viewer_id, "ver": 1, "role": "viewer"} if token == "tok" else None,
    )
    monkeypatch.setattr(
        "api.platform_session.session_payload_is_active", lambda payload: True
    )
    monkeypatch.setattr(
        PlatformUserService, "ensure_user_access", lambda self, user: None
    )
    monkeypatch.setattr(
        "src.stock_platform.license_guard.PlatformLicenseGuard.verify",
        lambda self, user, machine_code="": None,
    )
    from starlette.requests import Request as StarletteRequest

    raw = f"{SESSION_COOKIE_NAME}=tok; {COOKIE_NAME}=good-admin".encode()
    req = StarletteRequest(
        {"type": "http", "path": "/api/v1/x", "method": "GET", "headers": [(b"cookie", raw)], "query_string": b"", "root_path": ""}
    )
    resolved = resolve_platform_user(req)
    assert resolved is not None and int(resolved.id) == viewer_id and resolved.role == "viewer"


# ---------------------------------------------------------------------------
# 2. 端到端全链路（中间件 + 依赖注入 + user_data_scope）
# ---------------------------------------------------------------------------


def _build_app(monkeypatch):
    monkeypatch.setattr(auth_mw, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_mw, "_platform_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_mw, "verify_session", lambda cookie: cookie == "good-admin")

    app = FastAPI()

    @app.get("/api/v1/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/v1/me")
    def me(actor: PlatformUser = Depends(api_deps.require_platform_user)):
        return {"id": int(actor.id), "role": actor.role}

    @app.get("/api/v1/direct")
    def direct(request: Request):
        u = resolve_platform_user(request)
        return {"id": int(u.id) if u else None, "role": u.role if u else None}

    @app.get("/api/v1/admin-only")
    def admin_only(actor: PlatformUser = Depends(api_deps.require_platform_roles("admin"))):
        return {"role": actor.role}

    auth_mw.add_auth_middleware(app)
    app.add_middleware(PlatformUserDataScopeMiddleware)
    return TestClient(app)


def test_admin_cookie_passes_all_platform_layers(bridge_env, monkeypatch):
    client = _build_app(monkeypatch)
    c = {COOKIE_NAME: "good-admin"}

    assert client.get("/api/v1/ping", cookies=c).status_code == 200
    r_me = client.get("/api/v1/me", cookies=c)
    assert r_me.status_code == 200 and r_me.json()["role"] == "admin"
    r_direct = client.get("/api/v1/direct", cookies=c)
    assert r_direct.status_code == 200 and r_direct.json()["id"] == r_me.json()["id"]
    r_admin = client.get("/api/v1/admin-only", cookies=c)
    assert r_admin.status_code == 200 and r_admin.json()["role"] == "admin"


def test_anonymous_and_invalid_platform_cookie_still_401(bridge_env, monkeypatch):
    client = _build_app(monkeypatch)
    # 匿名无 cookie → 401（中间件或平台依赖拦截）
    assert client.get("/api/v1/me").status_code == 401
    # 携带失效平台 cookie + 有效管理员 cookie → 401 platform_session_invalid，不桥接
    r = client.get(
        "/api/v1/me",
        cookies={COOKIE_NAME: "good-admin", SESSION_COOKIE_NAME: "bad-token"},
    )
    assert r.status_code == 401
    assert r.json().get("error") == "platform_session_invalid" or (
        isinstance(r.json().get("detail"), dict) and r.json()["detail"].get("error") == "platform_session_invalid"
    )


def test_bridge_disabled_restores_platform_401(bridge_env, monkeypatch):
    monkeypatch.setenv(admin_bridge.BRIDGE_ENABLED_ENV, "false")
    client = _build_app(monkeypatch)
    r = client.get("/api/v1/me", cookies={COOKIE_NAME: "good-admin"})
    # 中间件（admin cookie 有效）放行，但路由层 require_platform_user 仍 401
    assert r.status_code == 401
