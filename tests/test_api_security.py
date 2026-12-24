# -*- coding: utf-8 -*-
"""安全加固回归：安全响应头、文档鉴权/关闭、GET 副作用端点改 POST。"""

from __future__ import annotations

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from api.middlewares.auth import add_auth_middleware
from api.middlewares.security_headers import (
    DEFAULT_CSP,
    add_security_headers_middleware,
)


def _secure_app() -> FastAPI:
    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    add_security_headers_middleware(app)
    return app


def test_security_headers_added_to_success_and_error_responses():
    client = TestClient(_secure_app())

    resp = client.get("/ping")
    assert resp.status_code == 200
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=()" in resp.headers["permissions-policy"]
    assert resp.headers["content-security-policy"] == DEFAULT_CSP

    missing = client.get("/definitely-missing")
    assert missing.status_code == 404
    assert missing.headers["x-content-type-options"] == "nosniff"


def test_security_headers_do_not_override_endpoint_headers(monkeypatch):
    app = FastAPI()

    @app.get("/custom")
    def custom():
        return JSONResponse({"ok": True}, headers={"X-Frame-Options": "SAMEORIGIN"})

    add_security_headers_middleware(app)
    client = TestClient(app)

    resp = client.get("/custom")
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"

    monkeypatch.setenv("SECURITY_CSP", "default-src 'none'")
    resp_csp = client.get("/custom")
    assert resp_csp.headers["content-security-policy"] == "default-src 'none'"

    monkeypatch.setenv("SECURITY_HEADERS_ENABLED", "false")
    resp_off = client.get("/custom")
    assert "x-content-type-options" not in resp_off.headers


def test_docs_require_admin_session_when_auth_enabled():
    app = FastAPI(docs_url="/docs", openapi_url="/openapi.json")
    add_auth_middleware(app)
    add_security_headers_middleware(app)

    with patch("api.middlewares.auth.is_auth_enabled", return_value=True), patch(
        "api.middlewares.auth._platform_auth_enabled", return_value=False
    ), patch("api.middlewares.auth.verify_session", return_value=False):
        client = TestClient(app)
        assert client.get("/docs").status_code == 401
        assert client.get("/openapi.json").status_code == 401

    with patch("api.middlewares.auth.is_auth_enabled", return_value=True), patch(
        "api.middlewares.auth._platform_auth_enabled", return_value=False
    ), patch("api.middlewares.auth.verify_session", return_value=True):
        client = TestClient(app)
        ok = client.get("/docs", cookies={"dsa_session": "valid-session"})
        assert ok.status_code == 200
        assert ok.headers["x-content-type-options"] == "nosniff"


def test_api_docs_can_be_disabled_by_env(monkeypatch):
    from api import app as app_module

    monkeypatch.setenv("API_DOCS_ENABLED", "false")
    assert app_module._api_docs_enabled() is False
    monkeypatch.setenv("API_DOCS_ENABLED", "true")
    assert app_module._api_docs_enabled() is True


def test_monitor_agents_run_endpoints_are_post_only():
    from api.v1.endpoints import monitor_agents

    methods_by_path = {
        route.path: set(route.methods or set())
        for route in monitor_agents.router.routes
        if getattr(route, "path", None)
    }

    assert methods_by_path["/run/{code}"] == {"POST"}
    assert methods_by_path["/agents/{key}/run/{code}"] == {"POST"}
    assert methods_by_path["/agents"] == {"GET"}
    assert methods_by_path["/metrics"] == {"GET"}
