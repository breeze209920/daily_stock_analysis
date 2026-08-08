# -*- coding: utf-8 -*-
"""KLinePredictor v3.3 情绪高潮(climax)修正单测。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.kline_predictor import (
    DEFAULT_CLIMAX_NEAR_HIGH_PCT,
    DEFAULT_CLIMAX_PCTB_THRESHOLD,
    DEFAULT_CLIMAX_RET3_THRESHOLD,
    KLinePredictor,
)


def _trend_df(n: int = 320, daily_ret: float = 0.002) -> pd.DataFrame:
    """构造单边趋势日线（business day，W-FRI 重采样可形成周线）。"""
    rng = np.random.default_rng(11)
    close = 100.0 * np.cumprod(1.0 + daily_ret + rng.normal(0.0, 0.008, n))
    return pd.DataFrame(
        {
            "timestamps": pd.date_range("2025-01-01", periods=n, freq="B"),
            "open": close * (1.0 + rng.normal(0.0, 0.002, n)),
            "high": close * 1.008,
            "low": close * 0.992,
            "close": close,
            "volume": rng.uniform(1.0e6, 5.0e6, n),
        }
    )


def _climax_df(spike: float = 0.05, spike_bars: int = 3) -> pd.DataFrame:
    """单边趋势末端叠加加速大阳：触发 MACD 加速 / 贴新高 / 急涨 / %B 高位。"""
    df = _trend_df()
    close = df["close"].to_numpy().copy()
    for k in range(spike_bars):
        close[-spike_bars + k] = close[-spike_bars + k - 1] * (1 + spike)
    df["close"] = close
    df["high"] = np.maximum(df["high"].to_numpy(), close * 1.002)
    df["low"] = np.minimum(df["low"].to_numpy(), close * 0.998)
    return df


class TestClimaxThresholdsConfigurable:
    def test_constructor_params_override_defaults(self) -> None:
        pred = KLinePredictor(
            rr_threshold=1.5,
            climax_ret3_threshold=2.0,
            climax_pctb_threshold=0.95,
            climax_near_high_pct=0.99,
        )
        assert pred.climax_ret3_threshold == 2.0
        assert pred.climax_pctb_threshold == 0.95
        assert pred.climax_near_high_pct == 0.99
        # evaluate_signal 透传生效阈值到 metrics，供台账滚动再校准溯源
        res = pred.evaluate_signal(_climax_df())
        m = res["metrics"]
        assert m["climax_ret3_threshold"] == 2.0
        assert m["climax_pctb_threshold"] == 0.95
        assert m["climax_near_high_pct"] == 0.99
        # 旗标指标按配置阈值判定（而非硬编码 3.0 / 0.9），供台账溯源口径一致
        assert m["climax_ret3"] == (m["climax_ret3_pct"] > 2.0)
        assert m["climax_pctb"] == (m["climax_pctb_val"] > 0.95)

    def test_env_thresholds_override_defaults(self, monkeypatch) -> None:
        monkeypatch.setenv("KLINE_CLIMAX_RET3_THRESHOLD", "2.5")
        monkeypatch.setenv("KLINE_CLIMAX_PCTB_THRESHOLD", "0.85")
        pred = KLinePredictor()
        assert pred.climax_ret3_threshold == 2.5
        assert pred.climax_pctb_threshold == 0.85
        # 构造参数优先于环境变量
        pred2 = KLinePredictor(climax_ret3_threshold=4.0)
        assert pred2.climax_ret3_threshold == 4.0

    def test_env_invalid_falls_back_to_default(self, monkeypatch) -> None:
        monkeypatch.setenv("KLINE_CLIMAX_RET3_THRESHOLD", "abc")
        monkeypatch.setenv("KLINE_CLIMAX_PCTB_THRESHOLD", "")
        pred = KLinePredictor()
        assert pred.climax_ret3_threshold == DEFAULT_CLIMAX_RET3_THRESHOLD
        assert pred.climax_pctb_threshold == DEFAULT_CLIMAX_PCTB_THRESHOLD
        assert pred.climax_near_high_pct == DEFAULT_CLIMAX_NEAR_HIGH_PCT

    def test_custom_threshold_boundaries(self) -> None:
        pred = KLinePredictor
        # ret3 阈值 2.0：恰好 2.0 不触发、2.1 触发
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 2.0, 0.5, ret3_threshold=2.0) == 0
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 2.1, 0.5, ret3_threshold=2.0) == 1
        # %B 阈值 0.85：恰好 0.85 不触发、0.86 触发
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 1.0, 0.85, pctb_threshold=0.85) == 0
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 1.0, 0.86, pctb_threshold=0.85) == 1
        # near_high 阈值 0.99：98.9% 不触发、99.0% 触发
        assert pred.compute_climax_flags(0.1, 0.2, 98.9, 100.0, 1.0, 0.5, near_high_pct=0.99) == 0
        assert pred.compute_climax_flags(0.1, 0.2, 99.0, 100.0, 1.0, 0.5, near_high_pct=0.99) == 1


class TestComputeClimaxFlags:
    def test_no_flags(self) -> None:
        flags = KLinePredictor.compute_climax_flags(
            macd_hist=0.1, macd_hist_prev3=0.2,  # 减速
            close=90.0, high_20=100.0,            # 距高点 10%
            ret3_pct=1.0, pct_b=0.5,
        )
        assert flags == 0

    def test_each_flag_isolated(self) -> None:
        pred = KLinePredictor
        # accel
        assert pred.compute_climax_flags(0.5, 0.2, 90.0, 100.0, 1.0, 0.5) == 1
        # near_hi（>= 高点*0.98）
        assert pred.compute_climax_flags(0.1, 0.2, 98.0, 100.0, 1.0, 0.5) == 1
        # ret3 > 3%
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 3.1, 0.5) == 1
        # b_high
        assert pred.compute_climax_flags(0.1, 0.2, 90.0, 100.0, 1.0, 0.91) == 1

    def test_boundary_values_not_flagged(self) -> None:
        pred = KLinePredictor
        # ret3 恰好 3.0%、%B 恰好 0.9、距高点 >2%（2.1%）→ 均不触发
        flags = pred.compute_climax_flags(0.1, 0.2, 97.9, 100.0, 3.0, 0.9)
        assert flags == 0

    def test_all_four_flags(self) -> None:
        flags = KLinePredictor.compute_climax_flags(0.5, 0.2, 99.0, 100.0, 5.0, 0.95)
        assert flags == 4


class TestApplyClimaxCorrection:
    def test_below_80_unaffected(self) -> None:
        detail: list = []
        score = KLinePredictor.apply_climax_correction(70.0, 4, detail)
        assert score == 70.0
        assert detail == []

    def test_zero_flags_unaffected(self) -> None:
        detail: list = []
        score = KLinePredictor.apply_climax_correction(92.0, 0, detail)
        assert score == 92.0
        assert detail == []

    def test_one_flag_minus_8(self) -> None:
        detail: list = []
        score = KLinePredictor.apply_climax_correction(90.0, 1, detail)
        assert score == 82.0
        assert len(detail) == 1

    def test_two_flags_neutral_50(self) -> None:
        detail: list = []
        score = KLinePredictor.apply_climax_correction(95.0, 2, detail)
        assert score == 50.0
        assert len(detail) == 1

    def test_three_plus_flags_bearish_32(self) -> None:
        detail: list = []
        score = KLinePredictor.apply_climax_correction(98.0, 3, detail)
        assert score == 32.0
        score4 = KLinePredictor.apply_climax_correction(98.0, 4, [])
        assert score4 == 32.0


class TestClimaxIntegration:
    def test_strong_resonance_single_flag_kept_strong(self) -> None:
        # 单边趋势强共振：仅「贴新高」1 旗标，评分仍处强多档（98-8=90）
        res = KLinePredictor(rr_threshold=1.5).evaluate_signal(_trend_df())
        assert res["metrics"]["climax_flags"] == 1
        assert res["score"] >= 80
        assert res["bias"] == "看多"

    def test_climax_spike_downgrades_to_bearish(self) -> None:
        # 末端加速大阳（4 旗标）：强共振 + 情绪高潮 → 32 分偏空
        res = KLinePredictor(rr_threshold=1.5).evaluate_signal(_climax_df())
        assert res["metrics"]["climax_flags"] >= 3
        assert res["score"] == 32.0
        assert res["bias"] == "看空"
        assert any("情绪高潮" in d for d in res["signal_detail"])

    def test_climax_metrics_exposed(self) -> None:
        res = KLinePredictor(rr_threshold=1.5).evaluate_signal(_climax_df())
        m = res["metrics"]
        assert "climax_flags" in m
        assert "climax_accel" in m
        assert "climax_near_high" in m
        assert "climax_ret3_pct" in m
        # v3.3.1 阈值再校准支撑字段：%B 旗标/原始值 + 修正前评分
        assert "climax_pctb" in m
        assert "climax_pctb_val" in m
        assert isinstance(m["climax_pctb"], bool)
        assert isinstance(m["climax_pctb_val"], (int, float))
        assert "climax_pre_score" in m
        assert m["climax_pre_score"] >= 80.0  # _climax_df 是强共振样本
