# -*- coding: utf-8 -*-
"""分钟级预测回放验证服务单元测试（IntradayVerificationService）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.config import Config
from src.services.intraday_verification_service import IntradayVerificationService
from src.services.quant.intraday_quant_engine import IntradayQuantEngine
from src.storage import DatabaseManager, IntradayEvalRecord, IntradayEvalSample


def _series(closes: list[float], start: date = date(2026, 8, 13)) -> pd.DataFrame:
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


def _uptrend_two_days(n: int = 480, start: float = 10.0, step: float = 0.001) -> pd.DataFrame:
    closes = [start * (1 + step) ** i for i in range(n)]
    return _series(closes)


def _downtrend_two_days(n: int = 480, start: float = 12.0, step: float = 0.001) -> pd.DataFrame:
    closes = [start * (1 - step) ** i for i in range(n)]
    return _series(closes)


class IntradayVerificationServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.db_path = self.data_dir / "intraday_eval_test.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        self.temp_dir.cleanup()

    def _service(self) -> IntradayVerificationService:
        service = IntradayVerificationService(
            horizons=(5,),
            warmup=30,
            max_eval_points=300,
            lookback_days=2,
            engine=IntradayQuantEngine(horizon_bars=5),
        )
        service._regime_service = _FakeRegime()
        return service

    def test_walk_forward_replay_uptrend_high_hit_rate(self) -> None:
        service = self._service()
        result = service.walk_forward_replay(_uptrend_two_days(), horizon_bars=5)
        self.assertGreater(result["evaluations"], 50)
        self.assertGreaterEqual(result["hit_rate"], 0.6)
        self.assertGreater(result["avg_return"], 0)
        self.assertGreater(result["win_rate"], 0.5)
        # 上涨段不应出现看空分档。RSI 统一到 Wilder 后，「无下跌窗口」的 RSI6 按定义为 100
        # （旧实现用 loss→NaN→fillna(50) 把它当中性），超买/见顶扣分会把满分档 strong_buy
        # 下压到 buy，故这里断言「无看空分档」而不钉死具体档位。
        self.assertFalse({"sell", "strong_sell"} & set(result["buckets"]))
        self.assertTrue(set(result["buckets"]) <= {"strong_buy", "buy", "hold_up"})

    def test_walk_forward_replay_downtrend_bearish_hits(self) -> None:
        service = self._service()
        result = service.walk_forward_replay(_downtrend_two_days(), horizon_bars=5)
        self.assertGreater(result["evaluations"], 50)
        self.assertGreaterEqual(result["hit_rate"], 0.6)
        self.assertLess(result["avg_return"], 0)

    def test_insufficient_data_returns_zero_evaluations(self) -> None:
        service = self._service()
        # 36 根 < warmup(30) + horizon(5) + 2，无可评估点
        result = service.walk_forward_replay(_series([10.0] * 36), horizon_bars=5)
        self.assertEqual(result["evaluations"], 0)
        self.assertIsNone(result["hit_rate"])

    def test_run_daily_saves_record_and_dedupes(self) -> None:
        service = self._service()
        service._fetcher = _FakeFetcher(_uptrend_two_days())
        with patch("src.services.intraday_verification_service._cn_now",
                   return_value=datetime(2026, 8, 14, 16, 0, 0)):
            summary = service.run_daily(codes=["TEST"])
        self.assertEqual(summary["records"], 1)
        with self.db.get_session() as session:
            rows = session.query(IntradayEvalRecord).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].code, "TEST")
            self.assertEqual(rows[0].record_date, date(2026, 8, 14))
            self.assertGreaterEqual(rows[0].evaluations, 50)
        # 同日重复生成 → already_done
        os.environ["INTRADAY_EVAL_ENABLED"] = "true"
        try:
            with patch("src.services.intraday_verification_service._cn_now",
                       return_value=datetime(2026, 8, 14, 17, 0, 0)):
                ok, reason = service.should_run_now()
                self.assertFalse(ok)
                self.assertEqual(reason, "already_done")
        finally:
            os.environ.pop("INTRADAY_EVAL_ENABLED", None)

    def test_run_daily_saves_per_sample_ledger(self) -> None:
        """逐样本台账（校准用）随回放落库，重复生成保持幂等。"""
        service = self._service()
        service._fetcher = _FakeFetcher(_uptrend_two_days())
        with patch("src.services.intraday_verification_service._cn_now",
                   return_value=datetime(2026, 8, 14, 16, 0, 0)):
            summary = service.run_daily(codes=["TEST"])
        self.assertEqual(summary["records"], 1)
        with self.db.get_session() as session:
            samples = session.query(IntradayEvalSample).all()
            self.assertGreaterEqual(len(samples), 50)
            smp = samples[0]
            self.assertEqual(smp.code, "TEST")
            self.assertEqual(smp.record_date, date(2026, 8, 14))
            self.assertIn(smp.bias, {"看涨", "看跌", "中性"})
            self.assertIsNotNone(smp.future_return)
            self.assertTrue(0.0 <= smp.probability_up <= 1.0)
        # 同日重复生成 → 样本数不增长（先删后插幂等）
        with patch("src.services.intraday_verification_service._cn_now",
                   return_value=datetime(2026, 8, 14, 17, 0, 0)):
            service.run_daily(codes=["TEST"])
        with self.db.get_session() as session:
            n2 = len(session.query(IntradayEvalSample).all())
        self.assertEqual(n2, len(samples))

    def test_should_run_now_window_gating(self) -> None:
        service = self._service()
        os.environ["INTRADAY_EVAL_ENABLED"] = "true"
        try:
            with patch("src.services.intraday_verification_service._cn_now",
                       return_value=datetime(2026, 8, 14, 12, 0, 0)):  # 盘中，未到收盘窗口
                ok, reason = service.should_run_now()
                self.assertFalse(ok)
                self.assertEqual(reason, "outside_window")
            with patch("src.services.intraday_verification_service._cn_now",
                       return_value=datetime(2026, 8, 14, 16, 0, 0)):  # 收盘后窗口
                ok, reason = service.should_run_now()
                self.assertTrue(ok)
                self.assertEqual(reason, "ready")
        finally:
            os.environ.pop("INTRADAY_EVAL_ENABLED", None)

    def test_aggregate_weekly_pools_samples(self) -> None:
        service = self._service()
        service._fetcher = _FakeFetcher(_uptrend_two_days())
        with patch("src.services.intraday_verification_service._cn_now",
                   return_value=datetime(2026, 8, 14, 16, 0, 0)):
            service.run_daily(codes=["TEST"])
        report = service.aggregate_weekly()
        self.assertEqual(report["records"], 1)
        weekly = report["weekly"]
        self.assertEqual(len(weekly), 1)
        week = list(weekly.values())[0]
        self.assertIn("5", week["horizons"])
        self.assertGreaterEqual(week["horizons"]["5"]["directional_samples"], 50)

    def test_recalibration_advice_detects_overconfidence(self) -> None:
        service = self._service()
        # 构造「80+ 档上涨概率低于 66-79 档」的台账样本
        for i in range(3):
            eval_result = {
                "horizon_bars": 5, "bars": 240, "evaluations": 60,
                "directional_samples": 60, "hit_rate": 0.5, "avg_return": 0.1,
                "win_rate": 0.5,
                "buckets": {
                    "strong_buy": {"n": 30, "up_probability": 0.40, "avg_return": -0.2,
                                   "directional_n": 30, "directional_hit_rate": 0.4},
                    "buy": {"n": 30, "up_probability": 0.60, "avg_return": 0.3,
                            "directional_n": 30, "directional_hit_rate": 0.6},
                },
                "actions": {},
            }
            service._save_record(f"T{i:03d}", "", date(2026, 8, 10) + timedelta(days=i), eval_result)
        advice = service.recalibration_advice()
        self.assertTrue(advice)
        self.assertEqual(advice[0]["issue"], "strong_buy_bucket_underperforms")

    def test_history_blend_syncs_bias_action_and_single_calibration(self) -> None:
        """历史画像融合调整 score 后，bias/action 必须与融合后分数同口径；
        probability_up 只经引擎校准一次（不二次压缩）。"""
        service = self._service()

        class _FakeHistory:
            def query(self, df, horizon):
                return {"ok": True, "n": 80, "prob_up": 0.85}

            def blend(self, score, evidence):
                return round(score + 20.0, 1), True, {"n": 80, "prob_up": 0.85, "delta": 20.0}

        service._history_engine = _FakeHistory()
        prefix = _uptrend_two_days().iloc[:80]
        pred = service._predict(prefix, 5)

        self.assertTrue(pred.get("ok"))
        # 融合后 bias/action 与融合后 score 严格同口径（此前 bias 停留在规则分语义）
        self.assertEqual(pred["bias"], IntradayQuantEngine.bias_for_score(pred["score"]))
        self.assertEqual(pred["action"], IntradayQuantEngine()._action_for_score(pred["score"]))
        # 单一校准：台账 probability_up 与引擎 predict 一致，未二次压缩
        raw = service.engine.predict(prefix, horizon=5)
        self.assertEqual(pred["probability_up"], raw["probability_up"])

    def test_bias_for_score_thresholds(self) -> None:
        self.assertEqual(IntradayQuantEngine.bias_for_score(44.9), "看跌")
        self.assertEqual(IntradayQuantEngine.bias_for_score(45.0), "看跌")
        self.assertEqual(IntradayQuantEngine.bias_for_score(45.1), "中性")
        self.assertEqual(IntradayQuantEngine.bias_for_score(54.9), "中性")
        self.assertEqual(IntradayQuantEngine.bias_for_score(55.0), "看涨")
        self.assertEqual(IntradayQuantEngine.bias_for_score(100.0), "看涨")
        self.assertEqual(IntradayQuantEngine.bias_for_score(0.0), "看跌")


class _FakeFetcher:
    def __init__(self, df: pd.DataFrame):
        self.df = df

    def get_minute_data(self, stock_code, days=1, interval="1m"):
        return self.df, "mock"


class _FakeRegime:
    def get_regime(self, d=None):
        return {"regime": "range", "label": "震荡整理", "score": 0.0,
                "confidence": 0.0, "fallback": False, "features": {}}


if __name__ == "__main__":
    unittest.main()
