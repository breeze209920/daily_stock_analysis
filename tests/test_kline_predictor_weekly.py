# -*- coding: utf-8 -*-
"""KLinePredictor v3.1 多周期共振（周线趋势确认）单测。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.kline_predictor import KLinePredictor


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


class TestComputeWeekly:
    def test_uptrend_detected(self) -> None:
        weekly = KLinePredictor()._compute_weekly(_trend_df(daily_ret=0.002))
        assert weekly is not None
        assert weekly["available"] is True
        assert weekly["weeks"] >= 8
        assert weekly["trend"] == "up"
        assert weekly["ma12"] > 0

    def test_downtrend_detected(self) -> None:
        weekly = KLinePredictor()._compute_weekly(_trend_df(daily_ret=-0.002))
        assert weekly is not None
        assert weekly["trend"] == "down"

    def test_insufficient_data_returns_none(self) -> None:
        weekly = KLinePredictor()._compute_weekly(_trend_df(n=25))
        assert weekly is None

    def test_macd_filled_when_enough_weeks(self) -> None:
        weekly = KLinePredictor()._compute_weekly(_trend_df(n=400))
        assert weekly is not None
        assert "macd_dif" in weekly and "macd_dea" in weekly and "macd_hist" in weekly
        assert weekly["macd_bullish"] in (True, False)


class TestWeeklySignalFusion:
    def test_evaluate_signal_includes_weekly(self) -> None:
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(_trend_df())
        assert "weekly" in signal
        assert signal["weekly"]["available"] is True
        assert signal["weekly"]["trend"] in ("up", "down", "flat")
        assert signal["metrics"]["weekly_trend"] == signal["weekly"]["trend"]
        assert 0.0 <= signal["score"] <= 100.0

    def test_uptrend_gets_positive_weekly_boost(self) -> None:
        # 单边上涨：日线多头 + 周线多头共振，评分应明显偏多
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(_trend_df(daily_ret=0.002))
        assert signal["weekly"]["trend"] == "up"
        assert signal["score"] >= 60

    def test_downtrend_gets_negative_weekly_pressure(self) -> None:
        # 单边下跌：周线空头压制，评分应偏空侧（新形态引擎可能识别出末根底位十字星等
        # 反向信号 +6 分，属于有意的单根反转计数，不再强约束 ≤40，保留 <50 中性线以下）
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(_trend_df(daily_ret=-0.002))
        assert signal["weekly"]["trend"] == "down"
        assert signal["score"] <= 50

    def test_project_paths_still_valid_with_weekly(self) -> None:
        df = _trend_df()
        paths = KLinePredictor(rr_threshold=1.5).project_paths(
            df, pred_len=5, apply_price_limit=True,
            stock_code="600519", stock_name="贵州茅台",
        )
        for key in ("base", "optimistic", "pessimistic"):
            path = paths[key]
            assert len(path) == 5
            assert (path["high"] >= path[["open", "close"]].max(axis=1) - 1e-9).all()
            assert (path["low"] <= path[["open", "close"]].min(axis=1) + 1e-9).all()
            assert (path["close"] > 0).all()


class TestBiasPenalty:
    """v3.2 乖离修正：远离 MA20 时评分扣分/文案标注（分桶校准驱动）。"""

    @staticmethod
    def _spike_df(n: int = 220, tail: int = 10, target: float = 120.0) -> pd.DataFrame:
        close = np.full(n, 100.0)
        close[-tail:] = np.linspace(100.0, target, tail)
        return pd.DataFrame(
            {
                "timestamps": pd.date_range("2025-01-01", periods=n, freq="B"),
                "open": close * 0.999,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": np.where(np.arange(n) >= n - tail, 3.0e6, 1.0e6),
            }
        )

    def test_high_bias_penalty_marked_in_detail(self) -> None:
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(self._spike_df())
        assert any("乖离过大" in d for d in signal["signal_detail"])

    def test_high_bias_never_strong_buy(self) -> None:
        # 高位追涨场景：即使指标偏多，也应被布林拦截或乖离降级，绝不出强买
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(self._spike_df())
        assert signal["action"] != "strong_buy"
        assert signal["action"] in ("buy", "hold", "watch", "reduce", "sell", "strong_sell")

    def test_deep_negative_bias_gets_oversold_boost(self) -> None:
        # 末段急跌 → 负乖离超卖反弹加分
        close = np.full(220, 100.0)
        close[-10:] = np.linspace(100.0, 82.0, 10)
        df = pd.DataFrame(
            {
                "timestamps": pd.date_range("2025-01-01", periods=220, freq="B"),
                "open": close * 1.001,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": np.full(220, 1.0e6),
            }
        )
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(df)
        assert any("负乖离" in d for d in signal["signal_detail"])
