# -*- coding: utf-8 -*-
"""API 契约测试：/forecast 依赖缺失时确定性引擎降级（mock，不依赖 torch）。"""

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
except Exception:  # pragma: no cover
    create_app = None

from fastapi.testclient import TestClient

from api.v1.endpoints.analysis import _is_kronos_dependency_missing


def _sample_deterministic_result() -> dict:
    return {
        "success": True,
        "stock_code": "600519",
        "stock_name": "贵州茅台",
        "model_type": "engine-v3",
        "engine_tier": "engine",
        "degraded_reason": "Kronos 模型依赖缺失（未安装 requirements-ml）。",
        "historical_data": [
            {"date": "2026-08-01", "open": 100.0, "high": 101.0, "low": 99.0,
             "close": 100.5, "volume": 100000.0},
        ],
        "predicted_data": [
            {"date": "2026-08-04", "open": 100.5, "high": 101.2, "low": 99.8,
             "close": 100.9, "volume": 110000.0, "upper_bound": 102.0,
             "lower_bound": 99.5, "upper_bound_95": 103.0, "lower_bound_95": 98.5,
             "sample_std_pct": 1.5, "prob_up": 0.6, "turn_point": None,
             "reliable_horizon": True},
        ],
        "summary": {
            "last_close": 100.5,
            "pred_final_close": 100.9,
            "pred_change_pct": 0.4,
            "pred_max_close": 100.9,
            "pred_min_close": 100.9,
            "up_days": 1,
            "down_days": 0,
            "up_ratio": 100.0,
            "direction": "range",
            "confidence": 60.0,
            "dispersion_pct": 1.5,
            "reliable_horizon": 1,
            "data_source": "mock",
        },
        "quality": {
            "consensus_score": 55.0,
            "consensus_detail": "mock",
            "market_regime": "choppy",
            "regime_risk_level": "normal",
            "data_anomalies": [],
            "data_quality_score": 80.0,
            "reliable_horizon": 1,
            "adjusted_confidence": 55.0,
            "data_source": "mock",
        },
        "scenario": None,
        "ai_judgment": "**核心结论**：Kronos 模型依赖缺失。本次为确定性引擎降级结果（非 Kronos 大模型）。",
    }


def _missing_dep_error() -> dict:
    return {
        "success": False,
        "stock_code": "600519",
        "error": "Kronos 模型依赖未满足。请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。",
    }


class TestIsKronosDependencyMissing:
    def test_marks_dependency_errors(self) -> None:
        assert _is_kronos_dependency_missing("Kronos 模型依赖未满足。请先安装 requirements-ml.txt")
        assert _is_kronos_dependency_missing("Kronos 服务未安装，请先安装 requirements-ml.txt 中的依赖。")
        assert _is_kronos_dependency_missing("No module named 'torch'")
        assert not _is_kronos_dependency_missing("")

    def test_other_errors_not_marked(self) -> None:
        assert not _is_kronos_dependency_missing("历史数据不足（仅 5 条）")
        assert not _is_kronos_dependency_missing("无法获取 600519 的历史数据")


def test_forecast_falls_back_to_deterministic() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_missing_dep_error(),
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            return_value=_sample_deterministic_result(),
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["model_type"] == "engine-v3"
    assert body["engine_tier"] == "engine"
    assert "requirements-ml" in body["degraded_reason"]
    assert body["summary"]["last_close"] == 100.5
    assert body["predicted_data"][0]["reliable_horizon"] is True
    # 降级文案透传（LLM 不可用时不被覆盖为空）
    assert "降级" in body["ai_judgment"]


def test_forecast_fallback_failure_preserves_error() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_missing_dep_error(),
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            return_value={"success": False, "stock_code": "600519", "error": "无法获取历史数据"},
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={"stock_code": "600519"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert "无法获取历史数据" in body["error"]


def test_forecast_ai_judgment_generated_via_analyzer_backend() -> None:
    """回归：AI 综合趋势判定通过 GeminiAnalyzer 后端生成（修复 create_generation_backend 缺 config 参数）。

    此前 `create_generation_backend(get_config())` 参数错位（config 传入 backend_id，
    且缺 litellm_completion_callable），生产环境每次预测的 AI 判定都静默失败。
    """
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    class _FakeGenResult:
        text = "**核心结论**：短线看涨。"

    class _FakeBackend:
        def generate(self, prompt, generation_config, **kwargs):
            return _FakeGenResult()

    class _FakeAnalyzer:
        def __init__(self, config=None):
            pass

        def _get_generation_backend(self, backend_id):
            return _FakeBackend()

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_missing_dep_error(),
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            return_value=_sample_deterministic_result(),
        ),
        patch("src.analyzer.GeminiAnalyzer", _FakeAnalyzer),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })
    assert resp.status_code == 200, resp.text
    assert "短线看涨" in resp.json()["ai_judgment"]
