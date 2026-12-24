# -*- coding: utf-8 -*-
"""P1-7 显式 Principal 决策模型单元测试。

与 tests/test_auth_middleware_contract.py（端到端中间件决策矩阵）互补，
直接单测从 AuthMiddleware.dispatch 剥离出的纯决策函数 decide_access：
- 验证各分支产出的 Principal.kind / detail 与 error 契约；
- 验证回调的短路顺序（关掉某身份时不触发对应 I/O 回调），
  这是将身份判断从中间件 I/O 解耦后新增的可测性收益。
不改变任何授权语义。
"""

from __future__ import annotations

import asyncio

from starlette.requests import Request

from api.middlewares.auth import COOKIE_NAME, Principal, decide_access


def _req(path: str, *, cookie: str | None = None) -> Request:
    headers = [(b"cookie", f"{COOKIE_NAME}={cookie}".encode())] if cookie else []
    scope = {
        "type": "http",
        "path": path,
        "root_path": "",
        "method": "GET",
        "headers": headers,
        "query_string": b"",
    }
    return Request(scope)


async def _async(value):
    return value


def _decide(
    request: Request,
    *,
    auth_enabled: bool = True,
    platform_enabled: bool = False,
    platform_user: bool = False,
    platform_cookie: bool = False,
    admin_valid: bool = False,
    calls: list[str] | None = None,
):
    calls = calls if calls is not None else []

    async def _has_platform_session():
        calls.append("platform_session")
        return platform_user

    def _has_platform_cookie():
        calls.append("platform_cookie")
        return platform_cookie

    def _verify_admin_session(cookie: str):
        calls.append("admin_session")
        return admin_valid

    return asyncio.run(
        decide_access(
            request,
            auth_enabled=auth_enabled,
            platform_enabled=platform_enabled,
            has_platform_session=_has_platform_session,
            has_platform_cookie=_has_platform_cookie,
            verify_admin_session=_verify_admin_session,
        )
    )


def test_disabled_returns_disabled_principal_without_io():
    calls: list[str] = []
    d = _decide(_req("/api/v1/ping"), auth_enabled=False, platform_enabled=False, calls=calls)
    assert d.allowed and d.principal == Principal("disabled")
    assert calls == []


def test_exempt_path_returns_anonymous_exempt():
    calls: list[str] = []
    d = _decide(_req("/api/v1/auth/status"), auth_enabled=True, platform_cookie=True, calls=calls)
    assert d.allowed and d.principal == Principal("anonymous", "exempt")
    assert calls == []


def test_non_api_path_returns_anonymous_non_api():
    calls: list[str] = []
    d = _decide(_req("/static/app.js"), auth_enabled=True, calls=calls)
    assert d.allowed and d.principal == Principal("anonymous", "non_api")
    assert calls == []


def test_valid_platform_session_returns_platform_principal():
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping"),
        auth_enabled=False,
        platform_enabled=True,
        platform_user=True,
        calls=calls,
    )
    assert d.allowed and d.principal == Principal("platform")
    assert calls == ["platform_session"]


def test_invalid_platform_cookie_returns_session_invalid():
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping"),
        auth_enabled=False,
        platform_enabled=True,
        platform_cookie=True,
        calls=calls,
    )
    assert not d.allowed
    assert d.error == "platform_session_invalid"
    assert d.principal == Principal("anonymous", "platform_cookie_invalid")
    assert calls == ["platform_session", "platform_cookie"]


def test_platform_only_denies_admin_session_without_verifying_it():
    """仅平台身份启用时，管理员会话不被识别（锁定既有语义，避免静默越权）。"""
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping", cookie="good"),
        auth_enabled=False,
        platform_enabled=True,
        admin_valid=True,
        calls=calls,
    )
    assert not d.allowed
    assert d.error == "platform_unauthorized"
    assert d.principal == Principal("anonymous", "platform_only")
    assert "admin_session" not in calls


def test_admin_only_no_cookie_returns_no_token():
    calls: list[str] = []
    d = _decide(_req("/api/v1/ping"), auth_enabled=True, platform_enabled=False, calls=calls)
    assert not d.allowed and d.error == "no_token"
    assert d.principal == Principal("anonymous", "no_cookie")
    assert calls == []


def test_admin_only_invalid_cookie_returns_token_expired():
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping", cookie="bad"),
        auth_enabled=True,
        platform_enabled=False,
        admin_valid=False,
        calls=calls,
    )
    assert not d.allowed and d.error == "token_expired"
    assert d.principal == Principal("anonymous", "admin_cookie_invalid")
    assert calls == ["admin_session"]


def test_admin_only_valid_cookie_returns_admin_principal():
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping", cookie="good"),
        auth_enabled=True,
        platform_enabled=False,
        admin_valid=True,
        calls=calls,
    )
    assert d.allowed and d.principal == Principal("admin")
    assert calls == ["admin_session"]


def test_platform_disabled_short_circuits_platform_callbacks():
    """platform_enabled=False 时完全不触碰平台会话/cookie 回调。"""
    calls: list[str] = []
    d = _decide(
        _req("/api/v1/ping", cookie="good"),
        auth_enabled=True,
        platform_enabled=False,
        platform_user=True,
        platform_cookie=True,
        admin_valid=True,
        calls=calls,
    )
    assert d.allowed and d.principal == Principal("admin")
    assert calls == ["admin_session"]
