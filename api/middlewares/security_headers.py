# -*- coding: utf-8 -*-
"""安全响应头中间件（纯 ASGI）。

补齐此前完全缺失的浏览器侧安全基线：

- ``X-Content-Type-Options: nosniff``：禁止 MIME 嗅探；
- ``X-Frame-Options: DENY`` + CSP ``frame-ancestors 'none'``：禁止被第三方站点
  iframe 嵌套（点击劫持）；
- ``Referrer-Policy: strict-origin-when-cross-origin``：跨站只回源站；
- ``Content-Security-Policy``：限制脚本/样式/连接来源（默认允许本站资源、
  ``'unsafe-inline'`` 脚本与样式——前端 index.html 有内联主题脚本与启动兜底
  脚本，收紧到 hash 之前需同步改造构建产物，故用环境变量 ``SECURITY_CSP`` 覆盖）；
- ``Permissions-Policy``：关闭不需要的浏览器能力。

实现使用纯 ASGI 中间件，只改写 ``http.response.start`` 的 headers，不缓冲响应体，
因此不影响 SSE 流式接口。已存在的同名响应头不会被覆盖（端点可自行收紧）。
``SECURITY_HEADERS_ENABLED=false`` 可整体关闭。
"""

from __future__ import annotations

import os
from typing import List, Tuple

DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; "
    "font-src 'self' data:; "
    "connect-src 'self' ws: wss: https:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _headers_enabled() -> bool:
    raw = (os.getenv("SECURITY_HEADERS_ENABLED", "true") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _security_headers() -> List[Tuple[bytes, bytes]]:
    csp = (os.getenv("SECURITY_CSP", "") or DEFAULT_CSP).strip()
    headers: List[Tuple[bytes, bytes]] = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
    ]
    if csp:
        headers.append((b"content-security-policy", csp.encode("latin-1", "replace")))
    return headers


class SecurityHeadersMiddleware:
    """纯 ASGI 中间件：为所有 HTTP 响应补充安全响应头。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not _headers_enabled():
            await self.app(scope, receive, send)
            return

        extra = _security_headers()

        async def send_with_headers(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                existing = {name.lower() for name, _ in headers}
                for name, value in extra:
                    if name not in existing:
                        headers.append((name, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def add_security_headers_middleware(app) -> None:
    """注册安全响应头中间件。

    放在最后注册（位于调用栈最外层），这样鉴权 401、CORS 预检、静态资源与
    业务响应都会带上安全头。
    """
    app.add_middleware(SecurityHeadersMiddleware)
