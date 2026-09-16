# -*- coding: utf-8 -*-
"""请求上下文中间件：为每个 HTTP 请求绑定 request_id 并输出结构化访问日志。

背景：仓库此前完全没有请求级关联标识（唯一存在的 trace_id 只在 MCP / 节点内部使用），
排查一次跨层调用（Web -> API -> service -> repository）只能靠时间戳对齐。
本模块补齐最小可用的请求关联能力：

- 优先复用上游传入的 ``X-Request-ID``，缺失时生成 uuid4 hex；
- 写入 contextvar，供日志过滤器与业务代码读取（``src.logging_config.get_request_id``）；
- 回写 ``X-Request-ID`` 响应头，便于前端 / 网关串联同一请求；
- 以 key=value 输出访问日志（method/path/status/duration_ms/request_id）。

实现刻意使用**纯 ASGI 中间件**而非 ``BaseHTTPMiddleware``：后者会包裹响应体，
对仓库内的 SSE 流式接口（``/agent/chat/stream`` 等）有额外风险；
本实现只改写响应起始消息的 headers，不触碰 body 分片。

覆盖边界：Starlette 的 ``ServerErrorMiddleware`` 恒定位于所有用户中间件之外，
未处理异常产生的 500 响应由它直接生成，因此**不会**带 ``X-Request-ID``
（访问日志同样不会记录该次请求）；由 ``ExceptionMiddleware`` 处理的业务错误
（HTTPException / 校验失败等）则正常带上该响应头。
"""

from __future__ import annotations

import logging
import time
import uuid

from src.logging_config import reset_request_id, set_request_id

REQUEST_ID_HEADER = "X-Request-ID"
_ENCODED_HEADER = REQUEST_ID_HEADER.lower().encode("latin-1")

logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    """纯 ASGI 中间件：绑定 request_id，回写响应头，并记录访问日志。"""

    def __init__(self, app, access_logger_name: str = "api.access"):
        self.app = app
        self.access_logger = logging.getLogger(access_logger_name)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = self._resolve_request_id(scope)

        # 让 FastAPI 的 request.state.request_id 可用（Request.state 用 setdefault 读取该键）
        state = scope.setdefault("state", {})
        state["request_id"] = request_id

        token = set_request_id(request_id)
        started = time.perf_counter()
        status_holder = {"status": None}

        async def send_with_request_id(message):
            if message.get("type") == "http.response.start":
                status_holder["status"] = message.get("status")
                headers = list(message.get("headers") or [])
                headers.append((_ENCODED_HEADER, request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            reset_request_id(token)
            self.access_logger.info(
                "request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
                request_id,
                scope.get("method"),
                scope.get("path"),
                status_holder["status"],
                (time.perf_counter() - started) * 1000,
            )

    @staticmethod
    def _resolve_request_id(scope) -> str:
        raw = dict(scope.get("headers") or ()).get(_ENCODED_HEADER)
        if raw:
            incoming = raw.decode("latin-1").strip()
            if incoming:
                return incoming
        return uuid.uuid4().hex


def add_request_context_middleware(app) -> None:
    """注册请求上下文中间件。

    必须在其它业务中间件之后注册：Starlette 的 ``add_middleware`` 采用头插，
    最后注册者位于调用栈最外层，这样鉴权 401、CORS 预检等响应也能带上
    ``X-Request-ID``，且内层中间件的日志能读到同一 request_id。
    """
    app.add_middleware(RequestContextMiddleware)
