"""Bind protected API requests to the authenticated platform user's data store."""

from __future__ import annotations

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from api.platform_session import resolve_platform_user
from src.stock_platform.user_context import bind_user_data_scope


class PlatformUserDataScopeMiddleware:
    """Expose the current platform user to every database-backed service."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "")
        if not path.startswith("/api/v1/") or path.startswith("/api/v1/platform/auth/"):
            await self.app(scope, receive, send)
            return

        # resolve_platform_user 内部会同步读库、必要时同步 httpx 调授权服务（超时 4s）。
        # 直接在这条协程里调用会把**整个事件循环**堵住：实测 py-spy 抓到 uvicorn 线程停在
        # httpx 的 connect 上，期间 /health 也超时、网关报 502/504（2026-10-17）。
        # 放到线程池执行后，事件循环只负责调度，慢授权不再拖垮所有接口。
        user = await run_in_threadpool(resolve_platform_user, Request(scope))
        if user is None:
            await self.app(scope, receive, send)
            return

        async def send_private_response(message):
            if message.get("type") == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in (message.get("headers") or [])
                    if key.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"private, no-store"))
                message = {**message, "headers": headers}
            await send(message)

        with bind_user_data_scope(int(user.id)):
            await self.app(scope, receive, send_private_response)


def add_platform_user_data_scope_middleware(app) -> None:
    """Register the per-user database scope middleware."""
    app.add_middleware(PlatformUserDataScopeMiddleware)
