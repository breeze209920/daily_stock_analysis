# -*- coding: utf-8 -*-
"""统一响应包络中间件测试：默认关闭零变化 + 开启态包络/跳过规则。"""
from __future__ import annotations

import importlib

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.testclient import TestClient

from api.middlewares import response_envelope as re_mod
from api.middlewares.response_envelope import (
    ResponseEnvelopeMiddleware,
    _env_enabled,
    add_response_envelope_middleware,
)


def _build_app(*, enabled: bool) -> FastAPI:
    app = FastAPI()
    app.add_middleware(ResponseEnvelopeMiddleware, enabled=enabled, api_prefix="/api/v1")

    @app.get("/api/v1/object")
    def object_endpoint():
        return {"code": "000001", "name": "平安银行"}

    @app.get("/api/v1/list")
    def list_endpoint():
        return [1, 2, 3]

    @app.get("/api/v1/already")
    def already_endpoint():
        return {"success": True, "message": None, "data": {"x": 1}}

    @app.get("/api/v1/errdetail")
    def errdetail_endpoint():
        return {"detail": {"error": "x"}}

    @app.get("/api/v1/error")
    def error_endpoint():
        raise HTTPException(status_code=400, detail="bad")

    @app.get("/api/v1/text")
    def text_endpoint():
        return PlainTextResponse("plain")

    @app.get("/api/v1/manual")
    def manual_endpoint():
        return JSONResponse({"manual": True})

    @app.get("/health")
    def health_endpoint():
        return {"status": "ok"}

    return app


def test_env_default_off(monkeypatch):
    monkeypatch.delenv(re_mod.ENABLE_ENV, raising=False)
    assert _env_enabled() is False
    for truthy in ("1", "true", "YES", "on"):
        monkeypatch.setenv(re_mod.ENABLE_ENV, truthy)
        assert _env_enabled() is True
    monkeypatch.setenv(re_mod.ENABLE_ENV, "0")
    assert _env_enabled() is False


def test_add_middleware_noop_when_off(monkeypatch):
    monkeypatch.delenv(re_mod.ENABLE_ENV, raising=False)
    app = FastAPI()
    before = len(app.user_middleware)
    assert add_response_envelope_middleware(app) is False
    assert len(app.user_middleware) == before


def test_add_middleware_registers_when_on(monkeypatch):
    monkeypatch.setenv(re_mod.ENABLE_ENV, "1")
    app = FastAPI()
    before = len(app.user_middleware)
    assert add_response_envelope_middleware(app) is True
    assert len(app.user_middleware) == before + 1


def test_disabled_passthrough_all():
    client = TestClient(_build_app(enabled=False))
    assert client.get("/api/v1/object").json() == {"code": "000001", "name": "平安银行"}
    assert client.get("/api/v1/list").json() == [1, 2, 3]
    assert client.get("/health").json() == {"status": "ok"}


def test_enabled_wraps_json_object():
    client = TestClient(_build_app(enabled=True))
    body = client.get("/api/v1/object").json()
    assert body["success"] is True
    assert body["message"] is None
    assert body["data"] == {"code": "000001", "name": "平安银行"}


def test_enabled_wraps_manual_json_response():
    client = TestClient(_build_app(enabled=True))
    body = client.get("/api/v1/manual").json()
    assert body["success"] is True
    assert body["data"] == {"manual": True}


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/api/v1/list", [1, 2, 3]),  # 数组不包裹
        ("/api/v1/already", {"success": True, "message": None, "data": {"x": 1}}),  # 已包裹不二次包
        ("/api/v1/errdetail", {"detail": {"error": "x"}}),  # detail 误判防护
    ],
)
def test_enabled_skips(path, expected):
    client = TestClient(_build_app(enabled=True))
    assert client.get(path).json() == expected


def test_enabled_skips_error_status():
    client = TestClient(_build_app(enabled=True))
    response = client.get("/api/v1/error")
    assert response.status_code == 400
    assert response.json() == {"detail": "bad"}


def test_enabled_skips_non_json_and_non_api():
    client = TestClient(_build_app(enabled=True))
    assert client.get("/api/v1/text").text == "plain"
    assert client.get("/health").json() == {"status": "ok"}


def test_real_app_default_off_openapi_unchanged():
    """真实 app 在默认关闭态下 OpenAPI 路径集合不因中间件改变。"""
    import os

    previous = os.environ.pop(re_mod.ENABLE_ENV, None)
    try:
        importlib.reload(re_mod)
        from api.app import create_app

        spec = create_app().openapi()
        assert "/api/v1/watchlists" in spec["paths"]
    finally:
        if previous is not None:
            os.environ[re_mod.ENABLE_ENV] = previous
        importlib.reload(re_mod)
