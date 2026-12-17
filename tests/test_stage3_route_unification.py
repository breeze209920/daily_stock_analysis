# -*- coding: utf-8 -*-
"""阶段 3 路由收敛回归：统一门面新增、旧路由零移除。"""
from __future__ import annotations

from collections import Counter

from api.app import create_app


def test_unified_routes_added_without_removing_legacy():
    paths = create_app().openapi()["paths"]
    for path in (
        "/api/v1/watchlists",
        "/api/v1/watchlists/{symbol}",
        "/api/v1/monitor/{domain}/snapshot",
        "/api/v1/monitor/{domain}/alerts",
        "/api/v1/monitor/{domain}/config",
        "/api/v1/monitor/trading/universe",
    ):
        assert path in paths, f"unified path missing: {path}"

    # 旧三套 watchlist / 两套 monitor 路由必须仍可路由（零破坏收敛）。
    for path in (
        "/api/v1/watchlist",
        "/api/v1/watchlist/{symbol}",
        "/api/v1/platform/watchlist",
        "/api/v1/stocks/watchlist",
        "/api/v1/stocks/watchlist/add",
        "/api/v1/stocks/watchlist/remove",
        "/api/v1/trading-monitor/snapshot",
        "/api/v1/accumulation-monitor/snapshot",
    ):
        assert path in paths, f"legacy path removed: {path}"


def test_unified_routes_keep_operation_ids_unique():
    spec = create_app().openapi()
    ids = [
        op.get("operationId")
        for path in spec["paths"].values()
        for method, op in path.items()
        if method in ("get", "post", "put", "patch", "delete")
        and isinstance(op, dict)
        and op.get("operationId")
    ]
    dupes = [key for key, count in Counter(ids).items() if count > 1]
    assert not dupes, f"duplicate operationIds: {dupes}"


def test_unified_watchlist_scope_validation_rejects_unknown():
    from fastapi import HTTPException

    from api.v1.endpoints.unified_watchlist import _scope

    assert _scope(" GLOBAL ") == "global"
    assert _scope("user") == "user"
    assert _scope("config") == "config"
    with __import__("pytest").raises(HTTPException) as exc:
        _scope("invalid")
    assert exc.value.status_code == 400
    assert exc.value.detail["error"] == "invalid_scope"
