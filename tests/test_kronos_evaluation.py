# -*- coding: utf-8 -*-
"""Unit tests for Kronos walk-forward self-evaluation (no ML deps)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.services.kronos.evaluation import (
    _bias_pct,
    _cache_key,
    _eval_cache,
    _mae,
    _mape,
    _store_evaluation,
    evaluate_forecast_history,
    get_cached_evaluation,
)


def _make_history(n=160, start="2026-01-05") -> pd.DataFrame:
    """构造合成日线历史（近似随机游走）。"""
    rng = np.random.default_rng(42)
    closes = 100.0 * np.cumprod(1 + rng.normal(0, 0.01, n))
    dates = pd.bdate_range(start, periods=n)
    highs = closes * (1 + np.abs(rng.normal(0, 0.005, n)))
    lows = closes * (1 - np.abs(rng.normal(0, 0.005, n)))
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    return pd.DataFrame(
        {
            "timestamps": dates,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": rng.integers(1_000_000, 5_000_000, n).astype(float),
            "amount": closes * rng.integers(1_000_000, 5_000_000, n).astype(float),
        }
    )


class TestMetricHelpers:
    def test_mape(self) -> None:
        assert _mape(np.array([100.0, 110.0]), np.array([100.0, 100.0])) == pytest.approx(5.0)
        assert _mape(np.array([100.0]), np.array([0.0])) is None

    def test_mae(self) -> None:
        assert _mae(np.array([100.0, 110.0]), np.array([100.0, 100.0])) == pytest.approx(5.0)

    def test_bias(self) -> None:
        assert _bias_pct(np.array([105.0, 110.0]), np.array([100.0, 100.0])) == pytest.approx(7.5)


class TestEvaluateForecastHistory:
    def test_perfect_predictor(self) -> None:
        """完美预测器：方向准确率 100%，MAPE≈0，区间覆盖率 100%。"""
        df = _make_history()
        calls = {"n": 0}

        def perfect(history_df: pd.DataFrame, y_timestamp) -> pd.DataFrame:
            calls["n"] += 1
            # 从全量数据中查真实未来收盘价
            actual = df[df["timestamps"].isin(y_timestamp)]
            closes = actual.set_index("timestamps")["close"].reindex(y_timestamp)
            pred = pd.DataFrame({"close": closes.to_numpy()}, index=y_timestamp)
            pred["upper_bound"] = pred["close"] * 1.05
            pred["lower_bound"] = pred["close"] * 0.95
            pred["upper_bound_95"] = pred["close"] * 1.1
            pred["lower_bound_95"] = pred["close"] * 0.9
            return pred

        result = evaluate_forecast_history(
            "TEST01",
            lookback=60,
            pred_len=5,
            max_steps=6,
            eval_stride=1,
            predictor_fn=perfect,
            history_df=df,
            use_cache=False,
        )
        assert result["success"] is True
        assert result["evaluated_steps"] == 6
        assert result["metrics"]["direction_accuracy"] == 100.0
        assert result["metrics"]["overall_mape"] == pytest.approx(0.0, abs=0.01)
        assert result["metrics"]["next_day_mae"] == pytest.approx(0.0, abs=0.01)
        # 覆盖率为 None 表示没有判定样本（误差为 0 且区间包含实际值时应为 100%）
        assert result["horizons"][0]["coverage_86"] == 100.0

    def test_flat_predictor_metrics(self) -> None:
        """平线预测器：预测恒等于最后收盘价，检查指标可计算且方向准确率 <= 100。"""
        df = _make_history()

        def flat(history_df: pd.DataFrame, y_timestamp) -> pd.DataFrame:
            last = float(history_df["close"].iloc[-1])
            return pd.DataFrame({"close": [last] * len(y_timestamp)}, index=y_timestamp)

        result = evaluate_forecast_history(
            "TEST02",
            lookback=60,
            pred_len=5,
            max_steps=4,
            eval_stride=2,
            predictor_fn=flat,
            history_df=df,
            use_cache=False,
        )
        assert result["success"] is True
        assert result["evaluated_steps"] == 4
        assert result["metrics"]["direction_accuracy"] is not None
        assert 0.0 <= result["metrics"]["direction_accuracy"] <= 100.0
        assert result["metrics"]["overall_mape"] is not None
        assert result["horizons"][0]["mape"] is not None

    def test_insufficient_history(self) -> None:
        df = _make_history(n=30)

        def flat(history_df: pd.DataFrame, y_timestamp) -> pd.DataFrame:
            last = float(history_df["close"].iloc[-1])
            return pd.DataFrame({"close": [last] * len(y_timestamp)}, index=y_timestamp)

        result = evaluate_forecast_history(
            "TEST03",
            lookback=60,
            pred_len=5,
            max_steps=3,
            eval_stride=2,
            min_lookback=50,
            predictor_fn=flat,
            history_df=df,
            use_cache=False,
        )
        assert result["success"] is False
        assert "不足" in (result.get("error") or "")

    def test_cache_reuses_result(self) -> None:
        df = _make_history()
        calls = {"n": 0}

        def flat(history_df: pd.DataFrame, y_timestamp) -> pd.DataFrame:
            calls["n"] += 1
            last = float(history_df["close"].iloc[-1])
            return pd.DataFrame({"close": [last] * len(y_timestamp)}, index=y_timestamp)

        kwargs = dict(
            stock_code="TEST04",
            lookback=60,
            pred_len=5,
            max_steps=3,
            eval_stride=2,
            predictor_fn=flat,
            history_df=df,
        )
        first = evaluate_forecast_history(use_cache=True, **kwargs)
        second = evaluate_forecast_history(use_cache=True, **kwargs)
        assert first["success"] is True
        assert second is first
        assert calls["n"] == 3  # 第二次直接命中缓存，不重复推理


def test_cache_key_includes_top_p_and_version() -> None:
    base = dict(
        stock_code="CACHE1", model_type="kronos-mini", lookback=60,
        pred_len=5, sample_count=3, temperature=0.5, max_steps=3, eval_stride=2,
    )
    key_a = _cache_key(**base, top_p=0.9)
    key_b = _cache_key(**base, top_p=0.7)
    assert key_a[0] == "v2"
    assert key_a != key_b


def test_cached_evaluation_respects_top_p() -> None:
    _eval_cache.clear()
    try:
        payload = {
            "stock_code": "CACHE2", "model_type": "kronos-mini", "lookback": 60,
            "pred_len": 5, "sample_count": 3, "temperature": 0.5,
            "top_p": 0.9, "max_steps": 3, "eval_stride": 2,
        }
        _store_evaluation(payload)
        common = dict(
            stock_code="CACHE2", model_type="kronos-mini", lookback=60,
            pred_len=5, sample_count=3, temperature=0.5, max_steps=3, eval_stride=2,
        )
        assert get_cached_evaluation(**common, top_p=0.9) is payload
        assert get_cached_evaluation(**common, top_p=0.7) is None
    finally:
        _eval_cache.clear()
