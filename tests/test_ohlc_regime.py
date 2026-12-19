# -*- coding: utf-8 -*-
"""OHLC 状态自适应漂移门控测试（纯函数 + 接入契约）。"""

from __future__ import annotations

import math

from src.services import ohlc_regime
from src.services.ohlc_forecast import build_ohlc_forecast


def _bars(closes):
    bars = []
    for index, close in enumerate(closes):
        prev = closes[index - 1] if index else close
        bars.append({
            "date": f"2026-01-{index + 1:02d}",
            "open": prev,
            "high": max(close, prev) * 1.005,
            "low": min(close, prev) * 0.995,
            "close": close,
            "volume": 10000 + index,
        })
    return bars


def _alternating_closes(count=30):
    closes = [100.0]
    for index in range(1, count):
        closes.append(round(closes[-1] * (1.0 + (0.02 if index % 2 else -0.02)), 4))
    return closes


def _trending_closes(count=30):
    closes = [100.0]
    for index in range(1, count):
        # 平滑变动的收益率：相邻日同号，形成正 lag-1 自相关（趋势段）
        step = 0.008 + 0.004 * math.sin(index / 2.0)
        closes.append(round(closes[-1] * (1.0 + step), 4))
    return closes


def test_autocorrelation_requires_enough_samples():
    assert ohlc_regime.lag1_return_autocorrelation([100.0, 101.0, 102.0]) is None


def test_autocorrelation_zero_variance_returns_none():
    assert ohlc_regime.lag1_return_autocorrelation([100.0] * 30) is None


def test_autocorrelation_detects_mean_reversion_and_trend():
    alternating = ohlc_regime.lag1_return_autocorrelation(_alternating_closes())
    trending = ohlc_regime.lag1_return_autocorrelation(_trending_closes())
    assert alternating is not None and trending is not None
    assert alternating < -0.5
    assert trending > 0.1


def test_drift_gate_bounds_and_states():
    mean_reversion = ohlc_regime.drift_gate(_bars(_alternating_closes()))
    trend = ohlc_regime.drift_gate(_bars(_trending_closes()))
    assert mean_reversion["state"] == "mean_reversion"
    assert mean_reversion["weight"] == ohlc_regime.MIN_DRIFT_WEIGHT
    assert trend["state"] in ("trend", "transitional")
    assert ohlc_regime.MIN_DRIFT_WEIGHT <= trend["weight"] <= 1.0


def test_drift_gate_insufficient_data_keeps_original_drift():
    result = ohlc_regime.drift_gate(_bars([100.0, 101.0, 102.0]))
    assert result["available"] is False
    assert result["weight"] == 1.0
    assert result["state"] == "insufficient"


def test_build_ohlc_forecast_default_unchanged(monkeypatch):
    monkeypatch.delenv("OHLC_REGIME_DRIFT_GATE", raising=False)
    result = build_ohlc_forecast(_bars(_trending_closes()), code="600519")
    assert result["regime"]["mode"] == "off"
    assert result["regime_adjustment"]["enabled"] is False
    assert result["regime_adjustment"]["drift_before_pct"] == result["regime_adjustment"]["drift_after_pct"]
    assert "+regime" not in result["method"]


def test_build_ohlc_forecast_regime_mode_shrinks_drift(monkeypatch):
    monkeypatch.setattr(
        ohlc_regime, "drift_gate",
        lambda bars, **kwargs: {
            "available": True, "weight": 0.5, "acf_lag1": -0.4,
            "state": "mean_reversion", "samples": 29,
        },
    )
    bars = _bars(_trending_closes())
    off = build_ohlc_forecast(bars, code="600519", regime_mode="off")
    on = build_ohlc_forecast(bars, code="600519", regime_mode="on")
    before = on["regime_adjustment"]["drift_before_pct"]
    after = on["regime_adjustment"]["drift_after_pct"]
    assert math.isclose(after, before * 0.5, abs_tol=1e-6)
    assert on["regime"]["applied"] is True
    assert "+regime" in on["method"]
    assert off["regime_adjustment"]["drift_before_pct"] == off["regime_adjustment"]["drift_after_pct"]


def test_build_ohlc_forecast_honors_env_switch(monkeypatch):
    monkeypatch.setenv("OHLC_REGIME_DRIFT_GATE", "true")
    result = build_ohlc_forecast(_bars(_trending_closes()), code="600519")
    assert result["regime_adjustment"]["enabled"] is True
    assert result["regime"]["mode"] == "on"
