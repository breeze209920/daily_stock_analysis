# -*- coding: utf-8 -*-
"""量化选股四维打分真值化测试（QuantScreeningService._evaluate_stock_4d）。"""

from __future__ import annotations

import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from src.services.quant.local_ml_engine import LocalMLEngine
from src.services.quant.quant_data_engine import QuantDataEngine
from src.services.quant_screening_service import QuantScreeningService


def _daily_df(closes: list[float]) -> pd.DataFrame:
    start = date(2026, 1, 1)
    rows = []
    prev = closes[0]
    for i, c in enumerate(closes):
        rows.append({
            "date": start + timedelta(days=i),
            "open": prev, "high": max(prev, c) * 1.002, "low": min(prev, c) * 0.998,
            "close": c, "volume": 1000000.0,
        })
        prev = c
    return pd.DataFrame(rows)


def _quote(pe=None, pb=None, vr=None, tr=None, total_mv=None) -> mock.MagicMock:
    q = mock.MagicMock()
    q.pe_ratio, q.pb_ratio, q.total_mv = pe, pb, total_mv
    q.volume_ratio, q.turnover_rate = vr, tr
    return q


class QuantScreening4DTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = QuantScreeningService()
        self.svc.quant_engine = mock.MagicMock()

    def _patch(self, klines, quote, engine_result=(True, 70.0, ["MACD金叉"], "PASS")):
        dm = mock.MagicMock()
        dm.get_daily_data.return_value = (klines, "test")
        dm.get_realtime_quote.return_value = quote
        dm.get_stock_name.return_value = "测试股"
        self.svc.data_manager = dm
        if isinstance(self.svc.quant_engine, mock.MagicMock):
            self.svc.quant_engine.evaluate_stock.return_value = engine_result

    def test_risk_score_is_real_not_constant(self) -> None:
        """风险分由日K真实计算：高波动+深回撤应显著低于 80 常量。"""
        rng = np.random.default_rng(42)
        closes = [10.0]
        for _ in range(130):
            closes.append(closes[-1] * (1 + rng.normal(0, 0.03)))
        df = _daily_df(closes)
        self._patch(df, _quote(vr=1.2, tr=5.0))
        res = self.svc._evaluate_stock_4d("600000")
        self.assertIsNotNone(res)
        self.assertLess(res["risk_score"], 80.0, "高波动序列风险分不应是常量 80")
        self.assertEqual(res["coverage"]["risk"], 1.0)

    def test_missing_quote_downgrades_to_neutral_with_normalized_weights(self) -> None:
        """实时行情缺失：基本面/情绪降级为中性 50，composite 按 coverage 归一化。"""
        closes = [10.0 * (1 + 0.01) ** i for i in range(130)]
        self._patch(_daily_df(closes), _quote())  # 无任何字段
        res = self.svc._evaluate_stock_4d("600000")
        self.assertIsNotNone(res)
        self.assertEqual(res["fundamental_score"], 50.0)
        self.assertEqual(res["sentiment_score"], 50.0)
        self.assertEqual(res["coverage"]["fundamental"], 0.0)
        self.assertEqual(res["coverage"]["sentiment"], 0.0)
        # 归一化后 composite 应在 0-100
        self.assertGreaterEqual(res["composite_score"], 0.0)
        self.assertLessEqual(res["composite_score"], 100.0)

    def test_fundamentals_score_from_real_pe(self) -> None:
        """低 PE → 基本面加分；高 PE → 减分。"""
        low = self.svc._score_fundamentals(_quote(pe=10.0, pb=1.0))
        high = self.svc._score_fundamentals(_quote(pe=80.0, pb=8.0))
        self.assertGreater(low, 50.0)
        self.assertLess(high, 50.0)

    def test_sentiment_score_from_real_turnover(self) -> None:
        active = self.svc._score_sentiment(_quote(vr=3.0, tr=10.0))
        stale = self.svc._score_sentiment(_quote(vr=0.4, tr=0.5))
        self.assertGreater(active, 50.0)
        self.assertLess(stale, 50.0)

    def test_uses_real_engine_contract_and_returns_result(self) -> None:
        """回归：必须按 QuantDataEngine 真实契约调用，不得再用单参 dict 契约。

        旧实现为 ``evaluate_stock(code)`` 单参调用并按 dict 取值，真实引擎会抛
        TypeError 且被同函数 except 吞掉，导致 _evaluate_stock_4d 恒返回 None、
        每日选股候选清单恒为空。本用例注入真实引擎（仅屏蔽耗时且非确定性的 ML 训练），
        使真实签名契约进入覆盖范围。
        """
        self.svc.quant_engine = QuantDataEngine(config_payload={})
        closes = [10.0 * (1 + 0.004) ** i for i in range(130)]
        self._patch(_daily_df(closes), _quote(pe=12.0, pb=1.2, vr=2.0, tr=6.0))
        with mock.patch.object(LocalMLEngine, "train_on_history", return_value=False):
            res = self.svc._evaluate_stock_4d("600000")
        self.assertIsNotNone(res, "真实引擎签名不匹配会表现为恒返回 None")
        self.assertEqual(res["coverage"]["tech"], 1.0)
        self.assertIn("composite_score", res)

    def test_engine_hard_fail_cannot_reach_entry_threshold(self) -> None:
        """引擎硬过滤不通过（分数 0）时，其它维度即便满分也达不到 68 入池线。"""
        closes = [10.0 * (1 + 0.004) ** i for i in range(130)]
        self._patch(
            _daily_df(closes),
            _quote(pe=12.0, pb=1.2, vr=2.0, tr=6.0),
            engine_result=(False, 0.0, [], "FAIL_TREND_BROKEN_MA20"),
        )
        res = self.svc._evaluate_stock_4d("600000")
        self.assertIsNotNone(res)
        self.assertLess(res["composite_score"], 68.0)
        self.assertEqual(res["reason"], "FAIL_TREND_BROKEN_MA20")

    def test_run_daily_screening_writes_candidates_without_auto_lock(self) -> None:
        """选股后写入候选清单，不再自动锁仓。"""
        hot = mock.MagicMock()
        hot.get_hot_stocks.return_value = [{"code": "600000"}]
        self.svc.data_manager = hot
        # 屏蔽 DuckDB 真实数据仓，强制走热门股 fallback 路径（测试不依赖数据仓状态）。
        # 显式固定入池阈值：本用例验证的是「写候选清单 + 不自动锁仓」，
        # 不应因为 QUANT_COMPOSITE_THRESHOLD 默认值（当前 68）高于用例分数而失败。
        with mock.patch.dict(os.environ, {"QUANT_COMPOSITE_THRESHOLD": "60"}), \
                mock.patch("src.data.data_warehouse_sync.dw_engine") as m_dw, \
                mock.patch.object(self.svc, "_evaluate_stock_4d") as m_eval:
            m_dw.query_high_momentum_stocks.return_value = None
            m_eval.return_value = {
                "code": "600000", "name": "测试", "price": 10.0,
                "tech_score": 70.0, "fundamental_score": 55.0,
                "sentiment_score": 60.0, "risk_score": 65.0,
                "composite_score": 66.0,
            }
            with mock.patch.object(self.svc, "ls_repo") as m_repo:
                codes = self.svc.run_daily_screening()
                self.assertEqual(codes, ["600000"])
                m_repo.lock_stock.assert_not_called()
                cand_file = Path("data/screening_candidates.json")
                self.assertTrue(cand_file.exists())
                cand_file.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
