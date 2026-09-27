"""Bind protected API requests to the authenticated platform user's data store."""

from __future__ import annotations

from fastapi import Request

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

        user = resolve_platform_user(Request(scope))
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
