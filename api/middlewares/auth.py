# -*- coding: utf-8 -*-
"""
Auth middleware: protect /api/v1/* when admin auth is enabled.
"""

from __future__ import annotations

import json
import logging
from typing import Callable, NamedTuple, Optional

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
})

# 文档路径：开启鉴权时同样要求登录会话（此前完全公开，未认证即可拿到完整 API 面）；
# 生产可再用 API_DOCS_ENABLED=false 彻底关闭。
_DOCS_PATHS = frozenset({"/docs", "/redoc", "/openapi.json"})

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


def _is_docs_path(path: str) -> bool:
    normalized = path.rstrip("/") or "/"
    return normalized in _DOCS_PATHS or normalized.startswith("/docs/")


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


class Principal(NamedTuple):
    """统一身份主体（P1-7 显式化；当前仅用于决策表达，不改变授权语义）。

    kind 取值：
    - "disabled"：鉴权整体关闭；
    - "anonymous"：豁免路径或非 API 路径（未经鉴权直接放行）；
    - "platform"：通过平台多用户会话；
    - "admin"：通过管理员会话。
    """
    kind: str
    detail: str = ""


class AccessDecision(NamedTuple):
    """一次请求的鉴权决策结果。"""
    allowed: bool
    principal: Principal
    error: Optional[str] = None
    message: Optional[str] = None


async def decide_access(
    request: Request,
    *,
    auth_enabled: bool,
    platform_enabled: bool,
    has_platform_session,
    has_platform_cookie,
    verify_admin_session,
) -> AccessDecision:
    """将身份×路径决策收敛为单一可独立单测的决策函数（语义与既有 dispatch 完全一致）。

    has_platform_session 为无参 async 可调用；其余为无参 / 单参同步可调用。
    以回调注入而非在函数内直接读配置或 I/O，便于单测短路顺序与身份矩阵。
    """
    if not auth_enabled and not platform_enabled:
        return AccessDecision(True, Principal("disabled"))

    path = request.url.path
    if _path_exempt(path):
        return AccessDecision(True, Principal("anonymous", "exempt"))

    if not path.startswith("/api/v1/") and not _is_docs_path(path):
        return AccessDecision(True, Principal("anonymous", "non_api"))

    if platform_enabled:
        if await has_platform_session():
            return AccessDecision(True, Principal("platform"))
        if has_platform_cookie():
            return AccessDecision(
                False,
                Principal("anonymous", "platform_cookie_invalid"),
                "platform_session_invalid",
                "平台登录状态已失效，请重新登录或激活",
            )

    if not auth_enabled:
        return AccessDecision(
            False,
            Principal("anonymous", "platform_only"),
            "platform_unauthorized",
            "请先注册或登录",
        )

    cookie_val = request.cookies.get(COOKIE_NAME)
    if not cookie_val:
        return AccessDecision(
            False,
            Principal("anonymous", "no_cookie"),
            "no_token",
            "未检测到登录信息",
        )

    if not verify_admin_session(cookie_val):
        return AccessDecision(
            False,
            Principal("anonymous", "admin_cookie_invalid"),
            "token_expired",
            "登录信息已过期",
        )

    return AccessDecision(True, Principal("admin"))


class AuthMiddleware(BaseHTTPMiddleware):
    """Require valid session for /api/v1/* when auth is enabled."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable,
    ):
        decision = await decide_access(
            request,
            auth_enabled=is_auth_enabled(),
            platform_enabled=_platform_auth_enabled(),
            has_platform_session=lambda: _has_platform_session(request),
            has_platform_cookie=lambda: has_platform_session_cookie(request),
            verify_admin_session=verify_session,
        )
        if not decision.allowed:
            return _auth_failure_response(request, decision.error, decision.message)
        return await call_next(request)


def add_auth_middleware(app):
    """Add auth middleware to protect API routes.

    The middleware is always registered; whether auth is enforced is determined
    at request time by is_auth_enabled() so the decision stays consistent across
    any runtime configuration reload.
    """
    app.add_middleware(AuthMiddleware)
