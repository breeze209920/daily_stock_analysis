# -*- coding: utf-8 -*-
"""
Auth middleware: protect /api/v1/* when admin auth is enabled.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from api.platform_session import has_platform_session_cookie, resolve_platform_user
from src.auth import COOKIE_NAME, is_auth_enabled, verify_session
from src.utils.simple_ttl_cache import TTLCache

logger = logging.getLogger(__name__)

# 这个开关只在系统设置里改，没必要每个请求都 get_config() 一遍。
# get_config() 在 .env 被别处改写时会整份重新解析（dotenv 文件 IO），
# 测试/构建并发时会成为每请求的固定开销（2026-10-17 py-spy 抓到）。
_PLATFORM_AUTH_ENABLED_CACHE = TTLCache(ttl_seconds=30, max_entries=1)

EXEMPT_PATHS = frozenset({
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/status",
    "/api/v1/platform/auth/status",
    "/api/v1/platform/auth/activate",
    "/api/v1/platform/auth/trial",
    "/api/v1/platform/auth/bootstrap",
    "/api/v1/platform/auth/login",
    "/api/v1/platform/auth/register",
    "/api/health",
    "/api/v1/health",
    "/api/v1/system/version",
    "/health",
    "/docs",
    "/redoc",
    "/openapi.json",
})

# 这些路径由路由层自行校验专用凭据（Admin session 或服务端桥接令牌），
# 避免与全局中间件的错误体不一致。
EXEMPT_PATH_PREFIXES = (
    "/api/v1/decision-signals",
    "/api/v1/internal/platform/users",
)


def _path_exempt(path: str) -> bool:
    """Check if path is exempt from auth."""
    normalized = path.rstrip("/") or "/"
    if normalized in EXEMPT_PATHS:
        return True
    return normalized.startswith(EXEMPT_PATH_PREFIXES)


async def _has_platform_session(request: Request) -> bool:
    """Return whether a valid, active multi-user platform session is present."""
    # 会话解析可能同步读库或调用授权服务，不能占用 uvicorn 事件循环。
    user = await run_in_threadpool(resolve_platform_user, request)
    return user is not None


def _platform_auth_enabled() -> bool:
    """Return whether the multi-user identity service is enabled."""
    hit = _PLATFORM_AUTH_ENABLED_CACHE.get("flag")
    if hit is not None:
        return bool(hit)
    from src.config import get_config

    value = bool(getattr(get_config(), "stock_platform_enabled", False))
    _PLATFORM_AUTH_ENABLED_CACHE.set("flag", value)
    return value


def _is_sse_request(request: Request) -> bool:
    """Whether the client expects an SSE stream (EventSource)."""
    accept = (request.headers.get("accept") or "").lower()
    return "text/event-stream" in accept


def _auth_failure_response(request: Request, error: str, message: str):
    """Build auth failure response.

    对 SSE 请求（EventSource / fetchEventSource）返回 **401**，且 Content-Type
    保持 text/event-stream（否则原生 EventSource 会以 "MIME type mismatch"
    中止并无限重连）：
    - fetch 系客户端（@microsoft/fetch-event-source）能读到 401 状态码，
      直接走 onopen 的鉴权分支；
    - 原生 EventSource 读不到状态码，会在 onerror 后按既有逻辑重试/降级轮询，
      最终由 axios 全局 401 拦截器统一接管（会话刷新 / 引导登录）。
    同时保留 ``auth_required`` 事件体，便于能读取响应体的客户端拿到失败原因。
    """
    if _is_sse_request(request):
        payload = json.dumps({"error": error, "message": message}, ensure_ascii=False)
        body = f"event: auth_required\ndata: {payload}\n\n"
        return StreamingResponse(
            iter([body]),
            status_code=401,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    return JSONResponse(status_code=401, content={"error": error, "message": message})


class AuthMiddleware(BaseHTTPMiddleware):
    """Require valid session for /api/v1/* when auth is enabled."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable,
    ):
        auth_enabled = is_auth_enabled()
        platform_enabled = _platform_auth_enabled()
        if not auth_enabled and not platform_enabled:
            return await call_next(request)

        path = request.url.path
        if _path_exempt(path):
            return await call_next(request)

        if not path.startswith("/api/v1/"):
            return await call_next(request)

        # --- Sanctum gate: /api/v1/sanctum/* 统一功能门控 ---
        # 放在认证检查之前，让功能未启用时直接返回 503，
        # 比 401 (未登录) 更能让调用方理解"功能未上线"。
        if path.startswith("/api/v1/sanctum/"):
            from src.services.sanctum_service import sanctum_enabled
            if not sanctum_enabled():
                return JSONResponse(
                    status_code=503,
                    content={
                        "error": "sanctum_disabled",
                        "message": "静研堂功能未启用（SANCTUM_ENABLED=false）",
                    },
                )

        if platform_enabled:
            if await _has_platform_session(request):
                return await call_next(request)
            if has_platform_session_cookie(request):
                return _auth_failure_response(
                    request,
                    "platform_session_invalid",
                    "平台登录状态已失效，请重新登录或激活",
                )

        if not auth_enabled:
            return _auth_failure_response(request, "platform_unauthorized", "请先注册或登录")

        cookie_val = request.cookies.get(COOKIE_NAME)
        if not cookie_val:
            return _auth_failure_response(request, "no_token", "未检测到登录信息")

        if not verify_session(cookie_val):
            return _auth_failure_response(request, "token_expired", "登录信息已过期")

        return await call_next(request)


def add_auth_middleware(app):
    """Add auth middleware to protect API routes.

    The middleware is always registered; whether auth is enforced is determined
    at request time by is_auth_enabled() so the decision stays consistent across
    any runtime configuration reload.
    """
    app.add_middleware(AuthMiddleware)
