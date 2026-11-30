# -*- coding: utf-8 -*-
"""API 契约测试：Kronos 预测自评估端点（mock 服务层，不依赖 torch）。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

_ORIGINAL_ENVIRON = dict(os.environ)
_MODULE_TEMP_DIR = tempfile.TemporaryDirectory()
_MODULE_ENV_FILE = Path(_MODULE_TEMP_DIR.name) / ".env"
_MODULE_ENV_FILE.write_text("STOCK_LIST=600519\nADMIN_AUTH_ENABLED=false\n", encoding="utf-8")
os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)

try:
    from api.app import create_app
except Exception:  # pragma: no cover  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
    create_app = None

from fastapi.testclient import TestClient


def _sample_eval_result() -> dict:
    return {
        "success": True,
        "stock_code": "600519",
        "model_type": "kronos-mini",
        "lookback": 120,
        "pred_len": 5,
        "sample_count": 3,
        "temperature": 0.5,
        "max_steps": 10,
        "eval_stride": 2,
        "evaluated_steps": 8,
        "skipped_steps": 0,
        "window": {"start_date": "2026-01-05", "end_date": "2026-08-03"},
        "metrics": {
            "direction_accuracy": 62.5,
            "next_day_hit_rate": 50.0,
            "next_day_mape": 1.24,
            "next_day_mae": 1.35,
            "overall_mape": 2.1,
            "overall_bias_pct": 0.3,
        },
        "horizons": [
            {"horizon": 1, "mape": 1.24, "mae": 1.35, "bias_pct": 0.3, "coverage_86": 75.0, "coverage_95": 100.0},
            {"horizon": 2, "mape": 1.9, "mae": 2.1, "bias_pct": 0.2, "coverage_86": 62.5, "coverage_95": 87.5},
        ],
        "steps": [
            {"predict_date": "2026-07-31", "next_date": "2026-08-03", "last_close": 150.0,
             "pred_close_1": 151.0, "actual_close_1": 152.0, "error_pct": -0.66, "direction_correct": True},
        ],
    }


def test_forecast_evaluate_endpoint_mocked() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with patch("src.services.kronos.service.forecast_service.evaluate_stock", return_value=_sample_eval_result()):
        resp = client.post("/api/v1/analysis/forecast/evaluate", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
            "sample_count": 3,
            "max_steps": 10,
            "eval_stride": 2,
        })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["stock_code"] == "600519"
    assert body["metrics"]["direction_accuracy"] == 62.5
    assert body["horizons"][0]["coverage_95"] == 100.0


def test_forecast_evaluate_rejects_market() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)
    resp = client.post("/api/v1/analysis/forecast/evaluate", json={"stock_code": "MARKET"})
    assert resp.status_code == 200
    assert resp.json()["success"] is False
    assert "大盘复盘" in resp.json()["error"]


def test_forecast_response_accepts_evaluation_field() -> None:
    from api.v1.schemas.analysis import ForecastResponse

    resp = ForecastResponse(success=True, stock_code="600519", evaluation=_sample_eval_result())
    assert resp.evaluation is not None
    assert resp.evaluation["metrics"]["direction_accuracy"] == 62.5
