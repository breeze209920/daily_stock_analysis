# -*- coding: utf-8 -*-
"""个股历史K线模式画像引擎单元测试（StockHistoryPatternEngine）。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import pandas as pd

from src.services.quant.stock_history_pattern_engine import (
    StockHistoryPatternEngine,
    summarize_evidence,
)


def _series(closes: list[float], start: date = date(2026, 8, 1)) -> pd.DataFrame:
    rows, prev = [], closes[0]
    for i, c in enumerate(closes):
        rows.append({
            "date": start + timedelta(minutes=i),
            "open": prev,
            "high": max(prev, c) * 1.0002,
            "low": min(prev, c) * 0.9998,
            "close": c,
            "volume": 1.0,
        })
        prev = c
    return pd.DataFrame(rows)


def _trend(n: int, start: float, step: float) -> pd.DataFrame:
    return _series([start * (1 + step) ** i for i in range(n)])


class StockHistoryPatternEngineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = StockHistoryPatternEngine(min_samples=8, top_k=20)

    def test_uptrend_history_gives_bullish_evidence(self) -> None:
        """单边上涨：历史相似形态之后继续上涨 → 经验概率高。"""
        df = _trend(300, 10.0, 0.002)
        ev = self.engine.query(df, horizon=5)
        self.assertTrue(ev["ok"])
        self.assertFalse(ev["fallback"])
        self.assertGreaterEqual(ev["n"], 8)
        self.assertGreaterEqual(ev["prob_up"], 0.6)
        self.assertGreater(ev["avg_return"], 0)
        self.assertIsNotNone(ev["median"])
        self.assertTrue(ev["matched"])

    def test_downtrend_history_gives_bearish_evidence(self) -> None:
        """单边下跌：历史相似形态之后继续下跌 → 经验概率低。"""
        df = _trend(300, 12.0, -0.002)
        ev = self.engine.query(df, horizon=5)
        self.assertTrue(ev["ok"])
        self.assertFalse(ev["fallback"])
        self.assertLessEqual(ev["prob_up"], 0.4)
        self.assertLess(ev["avg_return"], 0)

    def test_insufficient_data_falls_back(self) -> None:
        """样本不足 → 兜底（fallback=True），供规则分接盘。"""
        df = _series([10.0 + 0.001 * i for i in range(40)])
        ev = self.engine.query(df, horizon=5)
        self.assertTrue(ev["fallback"])
        self.assertIsNone(ev["prob_up"])
        self.assertEqual(ev["n"], 0)

    def test_blend_applies_bounded_adjustment(self) -> None:
        """强证据（概率 0.75、样本充足）→ 规则分上调且幅度有界。"""
        evidence = {
            "ok": True, "fallback": False, "n": 30, "prob_up": 0.75,
            "avg_return": 0.2, "median": 0.1, "p25": -0.1, "p75": 0.4,
            "worst": -0.5, "best": 0.8, "mean_distance": 0.3, "matched": [],
        }
        score, applied, detail = self.engine.blend(50.0, evidence)
        self.assertTrue(applied)
        self.assertGreater(score, 50.0)
        self.assertLessEqual(detail["delta"], 10.0)
        # 中性分 50 + 强看涨证据 → 不超过 +10
        self.assertLessEqual(score - 50.0, 10.0 + 1e-9)

    def test_blend_falls_back_on_weak_evidence(self) -> None:
        evidence = {
            "ok": True, "fallback": False, "n": 30, "prob_up": 0.52,
            "avg_return": 0.0, "median": 0.0, "p25": -0.1, "p75": 0.1,
            "worst": -0.2, "best": 0.2, "mean_distance": 0.3, "matched": [],
        }
        score, applied, detail = self.engine.blend(50.0, evidence)
        self.assertFalse(applied)
        self.assertEqual(score, 50.0)
        self.assertEqual(detail["reason"], "evidence_weak")

    def test_blend_falls_back_on_insufficient_samples(self) -> None:
        evidence = {
            "ok": True, "fallback": False, "n": 3, "prob_up": 0.8,
            "avg_return": 0.3, "median": 0.2, "p25": 0.1, "p75": 0.5,
            "worst": -0.1, "best": 0.6, "mean_distance": 0.2, "matched": [],
        }
        score, applied, detail = self.engine.blend(50.0, evidence)
        self.assertFalse(applied)
        self.assertEqual(detail["reason"], "insufficient_samples")

    def test_summarize_evidence_text(self) -> None:
        evidence = {
            "ok": True, "fallback": False, "n": 15, "prob_up": 0.67,
            "avg_return": 0.18, "median": 0.12, "p25": -0.05, "p75": 0.3,
            "worst": -0.2, "best": 0.5, "mean_distance": 0.25,
            "matched": [{"date": "2026-07-29", "forward_return": 0.2}],
        }
        text = summarize_evidence(evidence, "分钟画像")
        self.assertIn("分钟画像", text)
        self.assertIn("15次相似形态", text)
        self.assertIn("67%", text)

    def test_features_are_scale_invariant(self) -> None:
        """同形态不同价位 → 特征向量近似（尺度不变性）。"""
        df_low = _trend(120, 5.0, 0.002)
        df_high = _trend(120, 100.0, 0.002)
        f_low = self.engine.compute_features(df_low).iloc[-1]
        f_high = self.engine.compute_features(df_high).iloc[-1]
        for col in ("mom1", "bias_ma5", "vol_ratio", "rsi6", "atr_pct", "pos_20", "body_ratio"):
            self.assertAlmostEqual(float(f_low[col]), float(f_high[col]), places=1,
                                   msg=f"feature {col} 应尺度不变")


if __name__ == "__main__":
    unittest.main()
