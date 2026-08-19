# -*- coding: utf-8 -*-
"""分钟级动态预测引擎单元测试（IntradayQuantEngine）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd

from src.services.quant.intraday_quant_engine import IntradayQuantEngine


def _make_minute_df(
    closes: list[float],
    volume_base: float = 1.0,
    volume_pattern: str = "flat",
    base_date: date = date(2026, 8, 14),
) -> pd.DataFrame:
    """构造 1m K线 OHLCV 序列（open/high/low 围绕 close 生成）。"""
    rows = []
    prev_close = closes[0]
    for idx, close in enumerate(closes):
        open_price = prev_close
        high = max(open_price, close) * 1.0002
        low = min(open_price, close) * 0.9998
        if volume_pattern == "flat":
            vol = volume_base
        elif volume_pattern == "surge_up" and idx == len(closes) - 1:
            vol = volume_base * 3.0
        elif volume_pattern == "surge_down" and idx == len(closes) - 1:
            vol = volume_base * 3.0
        else:
            vol = volume_base
        rows.append({
            "date": base_date + timedelta(minutes=idx),
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
        })
        prev_close = close
    return pd.DataFrame(rows)


def _uptrend(n: int = 60, start: float = 10.0, step: float = 0.002) -> pd.DataFrame:
    closes = [start * (1 + step) ** i for i in range(n)]
    return _make_minute_df(closes, volume_pattern="surge_up")


def _downtrend(n: int = 60, start: float = 12.0, step: float = 0.002) -> pd.DataFrame:
    closes = [start * (1 - step) ** i for i in range(n)]
    return _make_minute_df(closes, volume_pattern="surge_down")


def _range_series(n: int = 60, center: float = 10.0) -> pd.DataFrame:
    """低波动规则摆动序列（三角波 ±0.1%/5根），用于验证预期波动幅度与结构输出。"""
    closes: list[float] = []
    c = center
    for i in range(n):
        cycle = i % 10
        step = center * 0.001 if cycle < 5 else -center * 0.001
        c = c + step
        closes.append(round(c, 6))
    return _make_minute_df(closes)


def _climax_spike(n: int = 60, start: float = 10.0) -> pd.DataFrame:
    """末端连续急涨 3 根（>1.2%），制造情绪高潮旗标。"""
    closes = [start * (1 + 0.0005) ** i for i in range(n - 3)]
    base = closes[-1]
    closes.extend([base * 1.006, base * 1.012, base * 1.019, base * 1.026])
    return _make_minute_df(closes, volume_pattern="surge_up")


class IntradayQuantEngineTestCase(unittest.TestCase):

    def test_vol_up_score_default_and_configurable(self) -> None:
        """放量上攻分值默认 +5（保守下调），可经构造器/环境变量覆盖。"""
        self.assertEqual(IntradayQuantEngine().vol_up_score, 5.0)
        self.assertEqual(IntradayQuantEngine(vol_up_score=10.0).vol_up_score, 10.0)

    def test_vol_up_score_reflected_in_feature_and_score(self) -> None:
        """放量上攻触发时特征文本带分值，分值差 5 对应分数差 5。"""
        df = _make_minute_df([10.0 + i * 0.001 for i in range(40)], volume_pattern="surge_up")
        low = IntradayQuantEngine(vol_up_score=5.0).predict(df)
        high = IntradayQuantEngine(vol_up_score=10.0).predict(df)
        self.assertGreaterEqual(low["score"], 0)
        self.assertTrue(any("放量上攻" in f and "(+5)" in f for f in low["features"]))
        self.assertTrue(any("放量上攻" in f and "(+10)" in f for f in high["features"]))
        self.assertAlmostEqual(high["score"] - low["score"], 5.0, places=1)
    def setUp(self) -> None:
        self.engine = IntradayQuantEngine(horizon_bars=5)

    def test_uptrend_generates_bullish_signal(self) -> None:
        pred = self.engine.predict(_uptrend())
        self.assertTrue(pred["ok"])
        self.assertGreaterEqual(pred["score"], 55)
        self.assertIn(pred["action"], {"strong_buy", "buy", "hold"})
        # probability_up 经校准后收缩（首版 isotonic 显示各档实测上涨率 38-47%），
        # 仅保证在 (0,1) 且相对排序单调；不再断言必然 >0.5
        self.assertGreater(pred["probability_up"], 0.0)
        self.assertLess(pred["probability_up"], 1.0)
        self.assertGreaterEqual(pred["confidence"], 0)

    def test_calibrated_probability_preserves_order(self) -> None:
        """校准映射必须保持原始概率的单调序：上涨序列 ≥ 下跌序列。"""
        up = self.engine.predict(_uptrend())
        down = self.engine.predict(_downtrend())
        self.assertTrue(up["ok"] and down["ok"])
        self.assertGreaterEqual(up["probability_up"] + 1e-9, down["probability_up"])

    def test_downtrend_generates_bearish_signal(self) -> None:
        pred = self.engine.predict(_downtrend())
        self.assertTrue(pred["ok"])
        self.assertLessEqual(pred["score"], 45)
        self.assertIn(pred["action"], {"sell", "strong_sell", "watch", "hold"})
        self.assertLess(pred["probability_up"], 0.5)

    def test_low_volatility_range_has_small_expected_move(self) -> None:
        """低波动震荡序列：预期波动幅度应小，且支撑/止损结构完整。"""
        pred = self.engine.predict(_range_series())
        self.assertTrue(pred["ok"])
        self.assertLessEqual(pred["expected_move_pct"], 0.2)
        self.assertGreaterEqual(pred["rr_ratio"], 0)
        self.assertIsNotNone(pred["stop_loss"])
        self.assertIn("vwap", pred["levels"])

    def test_insufficient_data_returns_not_ok(self) -> None:
        pred = self.engine.predict(_make_minute_df([10.0] * 10))
        self.assertFalse(pred["ok"])
        self.assertIn("不足", pred["reason"])

    def test_climax_spike_blocks_strong_buy(self) -> None:
        """急涨+超买+高偏离应触发情绪高潮拦截，强买分封顶。"""
        pred = self.engine.predict(_climax_spike())
        self.assertTrue(pred["ok"])
        self.assertLessEqual(pred["score"], 62.0)
        self.assertNotEqual(pred["action"], "strong_buy")
        joined = " ".join(pred["features"])
        self.assertIn("高潮", joined)

    def test_rr_gate_downgrades_buy_when_rr_below_threshold(self) -> None:
        """RR 门槛硬约束：阈值抬高后强买应降级。"""
        strict = IntradayQuantEngine(horizon_bars=5, rr_threshold=9.0)
        pred = strict.predict(_uptrend())
        self.assertNotIn(pred["action"], {"strong_buy", "buy"})

    def test_pattern_detection_big_bull(self) -> None:
        closes = [10.0] * 40 + [10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.12]
        df = _make_minute_df(closes)
        name, bias = self.engine._detect_pattern(self.engine._compute_indicators(df))
        self.assertEqual(name, "大阳线")
        self.assertEqual(bias, "看涨")

    def test_pattern_detection_hammer(self) -> None:
        rows = []
        prev_close = 10.0
        for i in range(44):
            rows.append({
                "date": date(2026, 8, 14) + timedelta(minutes=i),
                "open": prev_close,
                "high": prev_close * 1.0005,
                "low": prev_close * 0.9995,
                "close": prev_close,
                "volume": 1.0,
            })
        # 锤头线：下影线长、实体小、上影短
        rows.append({
            "date": date(2026, 8, 14) + timedelta(minutes=44),
            "open": 10.0,
            "high": 10.0002,
            "low": 9.95,
            "close": 10.003,
            "volume": 1.0,
        })
        df = pd.DataFrame(rows)
        name, bias = self.engine._detect_pattern(self.engine._compute_indicators(df))
        self.assertEqual(name, "锤头线")
        self.assertEqual(bias, "看涨")

    def test_horizon_and_levels_in_output(self) -> None:
        pred = self.engine.predict(_uptrend())
        self.assertEqual(pred["horizon_bars"], 5)
        self.assertIn("vwap", pred["levels"])
        self.assertIn("support_10", pred["levels"])
        self.assertIsNotNone(pred["stop_loss"])
        self.assertIsNotNone(pred["target_price"])

    def test_project_paths(self) -> None:
        paths = self.engine.project_paths(_uptrend(), pred_len=5)
        self.assertTrue(paths["ok"])
        self.assertGreater(paths["baseline"], paths["pessimistic"])

    def test_short_signal_rr_uses_inverted_geometry(self) -> None:
        """空头信号：止损位应在现价上方、目标位应在现价下方，RR 口径与多头对称。"""
        pred = self.engine.predict(_downtrend())
        self.assertTrue(pred["ok"])
        if pred["action"] in ("sell", "strong_sell") and pred["stop_loss"] and pred["target_price"]:
            close = float(_downtrend().iloc[-1]["close"])
            self.assertGreater(pred["stop_loss"], close, "空头止损应位于现价上方")
            self.assertLess(pred["target_price"], close, "空头目标应位于现价下方")
            risk = pred["stop_loss"] - close
            reward = close - pred["target_price"]
            expected_rr = round(reward / risk, 2)
            self.assertAlmostEqual(pred["rr_ratio"], expected_rr, places=2)

    def test_tilt_distinguishes_bull_neutral_hold(self) -> None:
        """tilt 语义：52-65 偏多、48-51 中性，action 仍兼容为 hold。"""
        self.assertEqual(self.engine._action_tilt(60), "bull")
        self.assertEqual(self.engine._action_tilt(50), "neutral")
        self.assertEqual(self.engine._action_tilt(40), "bear")
        pred = self.engine.predict(_uptrend())
        self.assertIn(pred.get("tilt"), {"bull", "neutral", "bear"})


if __name__ == "__main__":
    unittest.main()
