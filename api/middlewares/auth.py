# -*- coding: utf-8 -*-
"""
Auth middleware: protect /api/v1/* when admin auth is enabled.
"""

from __future__ import annotations

import logging
from typing import Callable

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from src.auth import COOKIE_NAME, is_auth_enabled, verify_session

logger = logging.getLogger(__name__)

EXEMPT_PATHS = frozenset({
    "/api/v1/auth/login",
    "/api/v1/auth/status",
    "/api/health",
    "/api/v1/health",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
})

# 这些路径在路由层声明了 AdminSessionCookie 依赖（见 api/v1/endpoints/decision_signals.py），
# 由路由层统一校验并返回 {"error": "unauthorized"}，避免与全局中间件的错误体不一致。
EXEMPT_PATH_PREFIXES = ("/api/v1/decision-signals",)


def _path_exempt(path: str) -> bool:
    """Check if path is exempt from auth."""
    normalized = path.rstrip("/") or "/"
    if normalized in EXEMPT_PATHS:
        return True
    return normalized.startswith(EXEMPT_PATH_PREFIXES)


class AuthMiddleware(BaseHTTPMiddleware):
    """Require valid session for /api/v1/* when auth is enabled."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable,
    ):
        if not is_auth_enabled():
            return await call_next(request)

        path = request.url.path
        if _path_exempt(path):
            return await call_next(request)

        if not path.startswith("/api/v1/"):
            return await call_next(request)

        cookie_val = request.cookies.get(COOKIE_NAME)
        if not cookie_val:
            return JSONResponse(
                status_code=401,
                content={
                    "error": "no_token",
                    "message": "未检测到登录信息",
                },
            )

        if not verify_session(cookie_val):
            return JSONResponse(
                status_code=401,
                content={
                    "error": "token_expired",
                    "message": "登录信息已过期",
                },
            )

        return await call_next(request)


def add_auth_middleware(app):
    """Add auth middleware to protect API routes.

    The middleware is always registered; whether auth is enforced is determined
    at request time by is_auth_enabled() so the decision stays consistent across
    any runtime configuration reload.
    """
    app.add_middleware(AuthMiddleware)
