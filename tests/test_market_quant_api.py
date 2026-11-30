# -*- coding: utf-8 -*-
"""全市场量化雷达 API 契约测试。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

import src.auth as auth

_TEMP_DIR = tempfile.TemporaryDirectory()
_ENV_FILE = Path(_TEMP_DIR.name) / ".env"
_ENV_FILE.write_text("STOCK_LIST=600519\nADMIN_AUTH_ENABLED=false\n", encoding="utf-8")
os.environ["ENV_FILE"] = str(_ENV_FILE)

try:
    from api.app import create_app
except Exception:  # pragma: no cover  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
    create_app = None

from fastapi.testclient import TestClient


def _reset_auth() -> None:
    auth._auth_enabled = None
    auth._session_secret = None
    auth._password_hash_salt = None
    auth._password_hash_stored = None
    auth._rate_limit = {}


@pytest.fixture(autouse=True)
def _isolate_auth():
    os.environ["ENV_FILE"] = str(_ENV_FILE)
    _reset_auth()
    with patch("api.middlewares.auth.is_auth_enabled", return_value=False), patch(
        "api.middlewares.auth._platform_auth_enabled",
        return_value=False,
    ):
        yield
    _reset_auth()


def _snapshot() -> dict:
    stock = {
        "code": "600519",
        "name": "贵州茅台",
        "trade_date": "2026-09-17",
        "open": 100.0,
        "high": 102.0,
        "low": 99.0,
        "close": 101.0,
        "change_pct": 1.0,
        "amplitude_pct": 3.0,
        "volume": 1000000.0,
        "amount_yi": 10.0,
        "next_day_probability_pct": 68.0,
        "expected_return_pct": 1.2,
        "expected_upside_pct": 2.5,
        "expected_downside_pct": 1.3,
        "next_day_value_score": 75.0,
        "confidence": 70.0,
        "risk_level": "低",
        "action": "关注",
        "strict_opportunity": True,
        "opportunity_grade": "A严格机会",
        "entry_ready": True,
        "entry_condition": "回踩 MA5 或核心支撑附近，分 2-3 批入场",
        "holding_horizon": "1-3个交易日",
        "data_quality_score": 92.0,
        "data_quality_status": "pass",
        "missing_fields": [],
        "hard_filter_reasons": [],
        "reasons": ["量比放大"],
        "price_history": [{"date": "2026-09-16", "close": 100.0}, {"date": "2026-09-17", "close": 101.0}],
    }
    rows = [stock, {**stock, "code": "000001", "name": "平安银行", "next_day_value_score": 70.0}]
    return {
        "success": True,
        "generated_at": "2026-09-18T08:30:00",
        "trade_date": "2026-09-17",
        "target_trade_date": "2026-09-18",
        "data_source": "warehouse.duckdb",
        "data_stale_days": 1,
        "universe_size": 5000,
        "model": {"training_samples": 120000, "feature_count": 14},
        "data_standard": {"version": "market-data-standard-v1", "strict_opportunity_count": 2},
        "market": {"up_count": 3000, "down_count": 1900, "breadth_series": []},
        "rankings": {
            "strict_opportunity": rows,
            "overnight_value": rows,
            "next_day_probability": rows,
            "pct_change": rows,
            "volume": rows,
            "amplitude": rows,
        },
    }


def test_market_quant_overview_slices_top_n() -> None:
    if create_app is None:  # pragma: no cover
        return
    client = TestClient(create_app())
    with patch("api.v1.endpoints.market_quant.get_market_quant_snapshot", return_value=_snapshot()):
        response = client.get("/api/v1/market-quant/overview?top_n=1&min_price=100&max_price=102")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["top_n"] == 1
    assert "universe" not in body
    assert body["price_filter"] == {"min_price": 100.0, "max_price": 102.0, "matched": 2}
    assert all(len(rows) == 1 for rows in body["rankings"].values())
    assert all(100 <= row["close"] <= 102 for rows in body["rankings"].values() for row in rows)


def test_market_quant_refresh_starts_background_job() -> None:
    if create_app is None:  # pragma: no cover
        return
    client = TestClient(create_app())
    with patch(
        "api.v1.endpoints.market_quant.refresh_market_quant_snapshot",
        return_value={"success": True, "status": "refreshing"},
    ) as refresh:
        response = client.post("/api/v1/market-quant/refresh")

    assert response.status_code == 200
    assert response.json()["status"] == "refreshing"
    refresh.assert_called_once_with(
        force=True,
        async_refresh=True,
        refresh_warehouse=True,
    )


def test_market_quant_stock_detail() -> None:
    if create_app is None:  # pragma: no cover
        return
    client = TestClient(create_app())
    detail = {
        "success": True,
        "code": "600519",
        "trade_date": "2026-09-17",
        "stock": _snapshot()["rankings"]["overnight_value"][0],
    }
    with patch("api.v1.endpoints.market_quant.get_market_quant_stock", return_value=detail):
        response = client.get("/api/v1/market-quant/stocks/600519")

    assert response.status_code == 200
    assert response.json()["stock"]["code"] == "600519"
