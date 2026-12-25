"""CORS policy for the legacy multi-node WebNode application."""

from unittest.mock import patch

from fastapi.middleware.cors import CORSMiddleware

from src.nodes.web import app as web_app


def _cors_middleware(debug: bool):
    with patch.object(web_app.settings, "debug", debug):
        app = web_app.create_app()
    return next(middleware for middleware in app.user_middleware if middleware.cls is CORSMiddleware)


def test_debug_cors_allows_only_local_vite_origins_with_credentials():
    cors = _cors_middleware(True)

    assert cors.kwargs["allow_origins"] == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    assert cors.kwargs["allow_credentials"] is True


def test_production_cors_keeps_the_existing_localhost_origin():
    cors = _cors_middleware(False)

    assert cors.kwargs["allow_origins"] == ["http://localhost:5173"]
    assert cors.kwargs["allow_credentials"] is True
