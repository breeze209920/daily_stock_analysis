# -*- coding: utf-8 -*-
"""统一 API 响应包络中间件（全量响应包迁移基础设施，opt-in）。

背景
----
后端 432 个端点的响应形态高度异构：裸 ``dict`` / ``JSONResponse`` / Pydantic
模型 / 裸字符串 / DataFrame 等，前端没有全局解包拦截器（265 处 ``response.data``
消费中仅 15 处经 ``unwrapEnvelope``）。因此"后端强制全量包 ``ApiResponse``"
若不改前端会直接弄坏 90+ 处裸数据消费点。

本模块提供一条**可灰度、可回滚、零默认影响**的全量迁移路径：

- 通过环境变量 ``API_RESPONSE_ENVELOPE_ENABLED`` opt-in，**默认关闭**；
  关闭时 ``add_response_envelope_middleware`` 不注册任何中间件，行为与现状完全一致。
- 开启时对 ``/api/v1/`` 下 2xx 的 ``application/json`` 响应统一包成
  ``{"success": true, "message": null, "data": <原响应体>}``。
- 前端配套 ``unwrapEnvelope`` 双模 + opt-in 解包拦截器，可把包络透明还原为裸数据，
  使前端消费点无需改动即可对齐。

跳过规则（保持功能等价，避免破坏既有契约）
------------------------------------------
- 非 ``/api/v1/`` 路径（如 ``/`` 健康检查、静态资源、MCP、agent 流）；
- 非 2xx 状态码（错误响应由 error_handler 统一处理，保持 ``detail`` 结构）；
- 非 ``application/json`` 内容类型（文件下载 / 纯文本）；
- ``text/event-stream``（SSE，请求 Accept 或响应 Content-Type 命中即整条透传）；
- JSON 数组 / 标量（保留裸返回，避免破坏列表端点的既有消费）；
- 已是包络（同时含 ``success`` 与 ``data``）或带 ``error`` / ``detail`` 的响应体，
  避免二次包裹或包裹业务错误。

实现为**纯 ASGI 中间件**：仅在开启态缓冲 ``/api/v1/`` 的 JSON 响应体并在发送前
决定是否包裹；SSE 与非 JSON 响应在 ``http.response.start`` 阶段即切换为直通，
不做缓冲，因而不会引入 BaseHTTPMiddleware 对流式响应的缓冲风险。
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

ENABLE_ENV = "API_RESPONSE_ENVELOPE_ENABLED"
DEFAULT_API_PREFIX = "/api/v1"


def _env_enabled() -> bool:
    """读取开关，默认关闭。真值：1/true/yes/on。"""
    return str(os.getenv(ENABLE_ENV, "0")).strip().lower() in {"1", "true", "yes", "on"}


def _is_sse_accept(scope: dict) -> bool:
    headers = dict(scope.get("headers") or ())
    accept = headers.get(b"accept", b"").decode("latin-1").lower()
    return "text/event-stream" in accept


class ResponseEnvelopeMiddleware:
    """纯 ASGI 响应包络中间件；``enabled=False`` 时完全透传。"""

    def __init__(self, app, enabled: bool = True, api_prefix: str = DEFAULT_API_PREFIX):
        self.app = app
        self.enabled = enabled
        self.api_prefix = api_prefix

    async def __call__(self, scope, receive, send):
        if (
            scope.get("type") != "http"
            or not self.enabled
            or not scope.get("path", "").startswith(self.api_prefix)
            or _is_sse_accept(scope)
        ):
            await self.app(scope, receive, send)
            return

        state: dict[str, Any] = {
            "start": None,
            "chunks": [],
            "passthrough": False,
            "content_type": "",
            "status": 200,
        }

        async def send_wrapper(message):
            mtype = message.get("type")
            if state["passthrough"]:
                await send(message)
                return

            if mtype == "http.response.start":
                state["start"] = message
                state["status"] = int(message.get("status", 200))
                ctype = ""
                for key, value in message.get("headers") or []:
                    if key.lower() == b"content-type":
                        ctype = value.decode("latin-1").lower()
                        break
                state["content_type"] = ctype
                # 非 JSON / 非 2xx / SSE 内容类型：整条响应直通，不缓冲
                if (
                    "application/json" not in ctype
                    or "text/event-stream" in ctype
                    or not (200 <= state["status"] < 300)
                ):
                    state["passthrough"] = True
                    await send(message)
                return

            if mtype == "http.response.body":
                if state["passthrough"]:
                    await send(message)
                    return
                state["chunks"].append(message)
                if not message.get("more_body", False):
                    await self._flush(state, send)
                return

            # 其它消息类型（websocket 等）直通
            state["passthrough"] = True
            await send(message)

        await self.app(scope, receive, send_wrapper)

    async def _flush(self, state: dict, send) -> None:
        """在响应结束时决定原样发送还是包裹后发送。"""
        start = state["start"]
        chunks = state["chunks"]
        if start is None:
            for chunk in chunks:
                await send(chunk)
            return

        raw = b"".join(chunk.get("body", b"") for chunk in chunks)
        wrapped = self._wrap(raw)
        if wrapped is None:
            await send(start)
            for chunk in chunks:
                await send(chunk)
            return

        headers = []
        for key, value in start.get("headers") or []:
            if key.lower() == b"content-length":
                continue
            headers.append((key, value))
        headers.append((b"content-length", str(len(wrapped)).encode("latin-1")))
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": wrapped, "more_body": False})

    @staticmethod
    def _wrap(raw: bytes) -> Optional[bytes]:
        """把 JSON 对象包成统一包络；不适合包裹时返回 ``None``。"""
        if not raw:
            return None
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        if "success" in payload and "data" in payload:
            return None
        if "error" in payload or ("detail" in payload and "data" not in payload):
            return None
        envelope = {"success": True, "message": None, "data": payload}
        return json.dumps(envelope, ensure_ascii=False).encode("utf-8")


def add_response_envelope_middleware(app) -> bool:
    """按环境变量决定是否注册中间件。

    Returns:
        ``True`` 表示已注册（开启态），``False`` 表示未注册（默认关闭态）。
    """
    if not _env_enabled():
        return False
    app.add_middleware(ResponseEnvelopeMiddleware, enabled=True, api_prefix=DEFAULT_API_PREFIX)
    return True
