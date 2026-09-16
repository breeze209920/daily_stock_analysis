# -*- coding: utf-8 -*-
"""请求上下文中间件回归测试：X-Request-ID 生成 / 透传 / 访问日志。"""

from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middlewares.request_context import REQUEST_ID_HEADER, RequestContextMiddleware
from src.logging_config import get_request_id


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/echo")
    async def echo() -> dict:
        # 业务代码应能在请求内读到同一个 request_id（日志与错误排查依赖该一致性）
        return {"request_id": get_request_id()}

    return app


def test_generates_request_id_when_upstream_absent() -> None:
    client = TestClient(_build_app())
    res = client.get("/echo")

    assert res.status_code == 200
    request_id = res.headers.get(REQUEST_ID_HEADER)
    assert request_id
    assert res.json()["request_id"] == request_id


def test_reuses_upstream_request_id() -> None:
    client = TestClient(_build_app())
    res = client.get("/echo", headers={REQUEST_ID_HEADER: "trace-abc-123"})

    assert res.headers.get(REQUEST_ID_HEADER) == "trace-abc-123"
    assert res.json()["request_id"] == "trace-abc-123"


def test_request_id_header_present_on_handled_error_response() -> None:
    """业务错误响应同样要带 request_id，否则线上排障最需要它的场景反而缺失。

    边界：未处理异常由 Starlette 最外层的 ServerErrorMiddleware 直接生成 500，
    该层位于本中间件之外，因此不在覆盖范围内（见模块 docstring）。
    """
    client = TestClient(_build_app())
    res = client.get("/no-such-route")

    assert res.status_code == 404
    assert res.headers.get(REQUEST_ID_HEADER)


def test_access_log_contains_request_id_and_duration(caplog) -> None:
    client = TestClient(_build_app())

    with caplog.at_level(logging.INFO, logger="api.access"):
        client.get("/echo", headers={REQUEST_ID_HEADER: "trace-log-1"})

    assert "request_id=trace-log-1" in caplog.text
    assert "path=/echo" in caplog.text
    assert "status=200" in caplog.text
    assert "duration_ms=" in caplog.text
