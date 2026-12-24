# -*- coding: utf-8 -*-
"""双身份鉴权中间件契约网（P1-7 统一 principal 前置）。

当前系统存在两套身份：管理员会话（``ADMIN_AUTH_ENABLED`` / ``dsa_session``）
与平台多用户会话（``STOCK_PLATFORM_ENABLED`` / 平台 cookie）。报告 P1-7 指出
双身份并存导致部分接口对管理员返回 401；彻底统一 principal 模型涉及平台主体
映射与越权风险，须谨慎推进。本测试**不改任何生产代码**，先以最小 FastAPI app
固化 ``AuthMiddleware.dispatch`` 在当前语义下的完整身份×路径决策矩阵，
作为后续统一 principal 的零回归基线。

覆盖维度：
- 身份开关组合（全关 / 仅管理员 / 仅平台 / 双开）；
- 会话有效性（无 cookie / 无效管理员 cookie / 有效平台会话 / 失效平台 cookie）；
- 路径豁免（EXEMPT_PATHS / EXEMPT_PATH_PREFIXES / 文档路径）；
- SSE 401 响应保持 text/event-stream（避免 EventSource MIME mismatch）。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middlewares import auth as auth_mw
from src.auth import COOKIE_NAME


def _client():
    app = FastAPI()

    @app.get("/api/v1/ping")
    def ping():
        return {"ok": True}

    @app.get("/api/v1/decision-signals/probe")
    def ds_probe():
        return {"ok": True}

    @app.get("/api/v1/auth/status")
    def auth_status():
        return {"ok": True}

    @app.get("/docs")
    def docs():
        return {"ok": True}

    auth_mw.add_auth_middleware(app)
    return TestClient(app)


def _configure(monkeypatch, *, admin: bool, platform: bool,
               platform_user: bool = False, platform_cookie: bool = False,
               admin_valid: bool = False):
    monkeypatch.setattr(auth_mw, "is_auth_enabled", lambda: admin)
    monkeypatch.setattr(auth_mw, "_platform_auth_enabled", lambda: platform)
    monkeypatch.setattr(auth_mw, "_has_platform_session", lambda request: _async(platform_user))
    monkeypatch.setattr(auth_mw, "has_platform_session_cookie", lambda request: platform_cookie)
    monkeypatch.setattr(auth_mw, "verify_session", lambda cookie: admin_valid)


def _async(value):
    async def _inner():
        return value
    return _inner()


def test_both_disabled_allows_all(monkeypatch):
    _configure(monkeypatch, admin=False, platform=False)
    r = _client().get("/api/v1/ping")
    assert r.status_code == 200


def test_admin_only_no_cookie_returns_no_token(monkeypatch):
    _configure(monkeypatch, admin=True, platform=False)
    r = _client().get("/api/v1/ping")
    assert r.status_code == 401
    assert r.json()["error"] == "no_token"


def test_admin_only_invalid_cookie_returns_token_expired(monkeypatch):
    _configure(monkeypatch, admin=True, platform=False, admin_valid=False)
    r = _client().get("/api/v1/ping", cookies={COOKIE_NAME: "bad"})
    assert r.status_code == 401
    assert r.json()["error"] == "token_expired"


def test_admin_only_valid_cookie_allowed(monkeypatch):
    _configure(monkeypatch, admin=True, platform=False, admin_valid=True)
    r = _client().get("/api/v1/ping", cookies={COOKIE_NAME: "good"})
    assert r.status_code == 200


def test_platform_only_anonymous_returns_platform_unauthorized(monkeypatch):
    """仅平台身份启用时，无平台会话统一返回 platform_unauthorized（含管理员会话）。

    这是 P1-7 待统一的已知语义：管理员会话此时不被识别，前端须走平台登录或
    双登录。此测试锁定当前行为，避免后续 principal 改造引入静默越权。
    """
    _configure(monkeypatch, admin=False, platform=True, admin_valid=True)
    r = _client().get("/api/v1/ping", cookies={COOKIE_NAME: "good"})
    assert r.status_code == 401
    assert r.json()["error"] == "platform_unauthorized"


def test_platform_only_valid_session_allowed(monkeypatch):
    _configure(monkeypatch, admin=False, platform=True, platform_user=True)
    assert _client().get("/api/v1/ping").status_code == 200


def test_platform_only_invalid_cookie_returns_session_invalid(monkeypatch):
    _configure(monkeypatch, admin=False, platform=True, platform_cookie=True)
    r = _client().get("/api/v1/ping")
    assert r.status_code == 401
    assert r.json()["error"] == "platform_session_invalid"


def test_both_enabled_platform_session_or_admin_session_allowed(monkeypatch):
    _configure(monkeypatch, admin=True, platform=True, platform_user=True)
    assert _client().get("/api/v1/ping").status_code == 200
    _configure(monkeypatch, admin=True, platform=True, admin_valid=True)
    assert _client().get("/api/v1/ping", cookies={COOKIE_NAME: "good"}).status_code == 200


def test_exempt_paths_and_prefixes_always_allowed(monkeypatch):
    _configure(monkeypatch, admin=True, platform=True)
    c = _client()
    assert c.get("/api/v1/auth/status").status_code == 200
    assert c.get("/api/v1/decision-signals/probe").status_code == 200


def test_docs_require_session_when_auth_enabled(monkeypatch):
    _configure(monkeypatch, admin=True, platform=False)
    assert _client().get("/docs").status_code == 401
    _configure(monkeypatch, admin=True, platform=False, admin_valid=True)
    assert _client().get("/docs", cookies={COOKIE_NAME: "good"}).status_code == 200


def test_sse_401_keeps_event_stream_media_type(monkeypatch):
    _configure(monkeypatch, admin=True, platform=False)
    r = _client().get("/api/v1/ping", headers={"Accept": "text/event-stream"})
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: auth_required" in r.text
