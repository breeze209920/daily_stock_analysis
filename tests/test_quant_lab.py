# -*- coding: utf-8 -*-
"""Quant Lab：本地 OHLC 预测 → 偏差反馈 → 强度权重迭代 的回归测试。"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from src.quant_lab.data import BarsError, load_bars, normalize_frame
from src.quant_lab.feedback import propose_weights
from src.quant_lab.predictor import forecast_next
from src.quant_lab.strength import (
    DEFAULT_WEIGHTS,
    MAX_WEIGHT,
    MIN_WEIGHT,
    dimension_scores,
    load_weights,
    normalize_weights,
    save_weights,
)
from src.quant_lab.walkforward import run_walkforward


def _synthetic_bars(rows: int = 90, seed: int = 7, drift: float = 0.0008) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    returns = rng.normal(drift, 0.018, rows)
    close = 20.0 * np.exp(np.cumsum(returns))
    open_ = close * (1 + rng.normal(0, 0.004, rows))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, rows)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, rows)))
    volume = rng.integers(1_000_000, 5_000_000, rows).astype(float)
    return normalize_frame(
        pd.DataFrame(
            {
                "date": pd.date_range("2026-06-01", periods=rows, freq="B"),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
            }
        )
    )


def test_load_bars_supports_chinese_headers(tmp_path):
    path = tmp_path / "600519.csv"
    path.write_text(
        "日期,开盘,最高,最低,收盘,成交量\n"
        "2026-06-03,10.0,10.6,9.9,10.4,1000\n"
        "2026-06-01,9.5,10.1,9.4,10.0,900\n"
        "2026-06-02,10.0,10.3,9.8,10.2,950\n",
        encoding="utf-8",
    )
    frame = load_bars(path)
    assert list(frame.columns) == ["date", "open", "high", "low", "close", "volume"]
    assert list(frame["date"]) == ["2026-06-01", "2026-06-02", "2026-06-03"]


def test_normalize_frame_drops_inconsistent_rows():
    frame = pd.DataFrame(
        {
            "date": ["2026-06-01", "2026-06-02"],
            "open": [10.0, 10.0],
            "high": [9.0, 11.0],  # 第一行 high < open，应被丢弃
            "low": [9.5, 9.5],
            "close": [10.2, 10.5],
            "volume": [100, 120],
        }
    )
    normalized = normalize_frame(frame)
    assert len(normalized) == 1
    assert float(normalized.iloc[0]["close"]) == pytest.approx(10.5)


def test_normalize_frame_rejects_missing_columns():
    with pytest.raises(BarsError):
        normalize_frame(pd.DataFrame({"date": ["2026-06-01"], "close": [10.0]}))


def test_forecast_contract_and_strength_range():
    frame = _synthetic_bars(90)
    payload = forecast_next(frame, code="600519")
    assert payload["available"] is True
    forecast = payload["forecast"]
    assert forecast["high"] >= max(forecast["open"], forecast["close"])
    assert forecast["low"] <= min(forecast["open"], forecast["close"])
    assert payload["valid"] is True
    assert 0.0 <= payload["strength"]["score"] <= 100.0
    assert math.isclose(sum(payload["strength"]["weights"].values()), 1.0, abs_tol=1e-6)


def test_dimension_scores_short_frame_is_neutral():
    frame = _synthetic_bars(20)
    result = dimension_scores(frame)
    assert result["available"] is False
    assert result["dimensions"] == {name: 50.0 for name in DEFAULT_WEIGHTS}


def test_normalize_weights_keeps_bounds_and_sum():
    normalized = normalize_weights({"trend": 5.0, "momentum": -1.0, "volume": 0.0, "volatility": 9.0})
    assert math.isclose(sum(normalized.values()), 1.0, abs_tol=1e-6)
    for value in normalized.values():
        assert MIN_WEIGHT <= value <= MAX_WEIGHT


def test_propose_weights_rewards_predictive_dimension():
    samples = []
    for index in range(40):
        up = index % 2 == 0
        samples.append(
            {
                "scores": {
                    "trend": 80.0 if up else 20.0,  # 与真实方向完全一致
                    "momentum": 20.0 if up else 80.0,  # 与真实方向相反
                    "volume": 50.0,
                    "volatility": 50.0,
                },
                "next_return_pct": 2.0 if up else -2.0,
            }
        )
    proposal = propose_weights(samples, DEFAULT_WEIGHTS, learning_rate=1.0)
    assert proposal["changed"] is True
    assert proposal["after"]["trend"] > proposal["before"]["trend"]
    assert proposal["after"]["momentum"] < proposal["before"]["momentum"]
    assert math.isclose(sum(proposal["after"].values()), 1.0, abs_tol=1e-6)


def test_propose_weights_requires_enough_samples():
    samples = [
        {"scores": {"trend": 80.0, "momentum": 20.0, "volume": 50.0, "volatility": 50.0},
         "next_return_pct": 1.0}
        for _ in range(5)
    ]
    proposal = propose_weights(samples, DEFAULT_WEIGHTS)
    assert proposal["changed"] is False
    assert proposal["before"] == proposal["after"]


def test_walkforward_end_to_end():
    frame = _synthetic_bars(80)
    result = run_walkforward(frame, code="600519", min_history=45, max_steps=12)
    assert result["available"] is True
    assert 0 < result["steps"] <= 12
    assert result["summary"]["verified"] == result["steps"]
    assert result["latest_forecast"]["available"] is True
    assert "before" in result["weights"] and "after" in result["weights"]


def test_walkforward_rejects_invalid_or_nonchronological_dates():
    frame = _synthetic_bars(40)

    duplicate = frame.copy()
    duplicate.loc[1, "date"] = duplicate.loc[0, "date"]
    result = run_walkforward(duplicate, code="600519", min_history=30)
    assert result["available"] is False
    assert "重复交易日" in result["reason"]

    unsorted = frame.iloc[::-1].reset_index(drop=True)
    result = run_walkforward(unsorted, code="600519", min_history=30)
    assert result["available"] is False
    assert "升序排列" in result["reason"]

    invalid = frame.copy()
    invalid.loc[5, "date"] = "not-a-date"
    result = run_walkforward(invalid, code="600519", min_history=30)
    assert result["available"] is False
    assert "无法解析" in result["reason"]


def test_weight_state_roundtrip(tmp_path):
    path = save_weights({"trend": 0.5, "momentum": 0.3, "volume": 0.1, "volatility": 0.1}, tmp_path)
    assert path.exists()
    loaded = load_weights(tmp_path)
    assert math.isclose(sum(loaded.values()), 1.0, abs_tol=1e-6)
    assert loaded["trend"] > loaded["volume"]
