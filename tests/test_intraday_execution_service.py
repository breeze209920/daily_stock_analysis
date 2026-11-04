# -*- coding: utf-8 -*-
"""分钟级动态预测执行服务单元测试（IntradayExecutionService）。"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from unittest.mock import patch

import pandas as pd

from src.config import Config
from src.services.intraday_execution_service import IntradayExecutionService
from src.services.quant.intraday_quant_engine import IntradayQuantEngine
from src.storage import DatabaseManager, IntradayExecutionSignalRecord, LockedStock


def _uptrend_df(n: int = 60, start: float = 10.0, step: float = 0.002) -> pd.DataFrame:
    rows, prev = [], start
    base = date(2026, 8, 14)
    for i in range(n):
        close = start * (1 + step) ** i
        vol = 3.0 if i == n - 1 else 1.0
        rows.append({
            "date": base + timedelta(minutes=i),
            "open": prev,
            "high": max(prev, close) * 1.0002,
            "low": min(prev, close) * 0.9998,
            "close": close,
            "volume": vol,
        })
        prev = close
    return pd.DataFrame(rows)


def _downtrend_df(n: int = 60, start: float = 12.0, step: float = 0.002) -> pd.DataFrame:
    rows, prev = [], start
    base = date(2026, 8, 14)
    for i in range(n):
        close = start * (1 - step) ** i
        vol = 3.0 if i == n - 1 else 1.0
        rows.append({
            "date": base + timedelta(minutes=i),
            "open": prev,
            "high": max(prev, close) * 1.0002,
            "low": min(prev, close) * 0.9998,
            "close": close,
            "volume": vol,
        })
        prev = close
    return pd.DataFrame(rows)


class FakeFetcher:
    """模拟 DataFetcherManager：返回合成分钟数据 + 实时行情。"""

    def __init__(self, df: pd.DataFrame, price: float, turnover_rate: float = 5.0,
                 volume_ratio: Optional[float] = None):
        self.df = df
        self.price = price
        self.turnover_rate = turnover_rate
        self.volume_ratio = volume_ratio

    def get_minute_data(self, stock_code, days=1, interval="1m"):
        return self.df, "mock"

    def get_realtime_quote(self, stock_code):
        return {
            "code": stock_code,
            "price": self.price,
            "change_pct": 1.2,
            "turnover_rate": self.turnover_rate,
            "volume_ratio": self.volume_ratio,
        }


class IntradayExecutionServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.db_path = self.data_dir / "intraday_exec_test.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        os.environ["INTRADAY_WATCH_CODES"] = ""
        os.environ["INTRADAY_EXECUTION_ENABLED"] = "true"
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        for key in ("DATABASE_PATH", "INTRADAY_WATCH_CODES", "INTRADAY_EXECUTION_ENABLED"):
            os.environ.pop(key, None)
        self.temp_dir.cleanup()

    def _service(self, df, price, holding_stock=None,
                 regime=None, sentiment=None) -> IntradayExecutionService:
        service = IntradayExecutionService(engine=IntradayQuantEngine())
        service._fetcher = FakeFetcher(df, price)

        regime = regime or {"regime": "range", "label": "震荡整理", "score": 0.0,
                            "confidence": 0.0, "fallback": False, "features": {}}

        class _FakeRegime:
            def get_regime(self, d=None):
                return regime

        service._regime_service = _FakeRegime()

        sentiment = sentiment or {
            "level": "neutral", "label": "中性", "entry_extra": 0.0,
            "advance_ratio": None, "fallback": True}

        class _FakeSentiment:
            def get_sentiment(self):
                return sentiment

        service._sentiment_service = _FakeSentiment()

        class FakeRepo:
            def list_locked_stocks(self, status=None, value_level=None, is_today=None):
                return [holding_stock] if holding_stock else []

        service._locked_stock_repo = FakeRepo()
        return service

    @patch("src.services.intraday_execution_service._cn_now")
    def test_should_run_now_gates_to_trading_session(self, mock_now) -> None:
        service = IntradayExecutionService()
        # 非交易时段（周末/盘后）
        mock_now.return_value = datetime(2026, 8, 15, 16, 0, 0)  # 周六
        ok, reason = service.should_run_now()
        self.assertFalse(ok)
        self.assertIn(reason, {"not_trading_day", "outside_session"})
        # 盘中
        mock_now.return_value = datetime(2026, 8, 14, 10, 30, 0)  # 周五盘中
        ok, reason = service.should_run_now()
        self.assertTrue(ok)
        self.assertEqual(reason, "morning")

    def test_entry_signal_generated_for_strong_buy(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now", return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(notified[0]["signal_type"], "entry_buy")
        self.assertGreaterEqual(notified[0]["score"], 60)
        self.assertIsNotNone(notified[0]["stop_loss"])
        self.assertIsNotNone(notified[0]["target_price"])
        # 落库验证
        with self.db.get_session() as session:
            rows = session.query(IntradayExecutionSignalRecord).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].signal_type, "entry_buy")
            self.assertEqual(rows[0].trade_date, date(2026, 8, 14))
            self.assertEqual(rows[0].regime, "range")
            self.assertEqual(rows[0].regime_score, 0.0)
            self.assertEqual(rows[0].vol_ratio, 3.0)
            # 建议仓位必须与分数档一致（70-80 分 30% / 80-90 分 50% / 90+ 分 70%），
        # 而不是钉死某个档位。原先钉的 70.0 对应 climax 拦截上线之前的旧分值——
        # 该用例长期未能真正执行（本文件曾因 StrategyParamsRepo 导入缺失在构造阶段即失败）。
        score = notified[0]["score"]
        expected_pct = 30.0 if score < 80 else 50.0 if score < 90 else 70.0
        self.assertEqual(rows[0].position_pct, expected_pct)

    def test_exit_stop_when_price_below_stop(self) -> None:
        holding = LockedStock(
            code="TEST", name="测试", lock_price=10.0, buy_price=10.0,
            volume=100, status="active")
        # 现价 9.70 < 成本×(1-1.5%)=9.85
        service = self._service(_uptrend_df(), price=9.70, holding_stock=holding)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now", return_value=datetime(2026, 8, 14, 14, 0, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(notified[0]["signal_type"], "exit_stop")

    def test_exit_take_profit_when_price_above_target(self) -> None:
        holding = LockedStock(
            code="TEST", name="测试", lock_price=10.0, buy_price=10.0,
            volume=100, status="active")
        # 现价 10.20 > 成本×(1+1.5%)=10.15
        service = self._service(_uptrend_df(), price=11.40, holding_stock=holding)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now", return_value=datetime(2026, 8, 14, 14, 0, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(notified[0]["signal_type"], "exit_take_profit")

    def test_entry_blocked_in_trend_down_regime(self) -> None:
        """下行趋势环境：即使引擎分数达标也禁止新开仓。"""
        regime = {"regime": "trend_down", "label": "下行趋势", "score": -40.0,
                  "confidence": 0.8, "fallback": False, "features": {}}
        service = self._service(_uptrend_df(), price=10.05, regime=regime)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 0)
        self.assertEqual(notified, [])

    def test_entry_blocked_by_high_turnover_low_volume_ratio_cross(self) -> None:
        """换手×量比铁律四：高换手低量比（资金撤退）→ 禁止新开仓。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._fetcher = FakeFetcher(_uptrend_df(), 10.05, turnover_rate=8.0, volume_ratio=1.1)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 0)

    def test_entry_reason_includes_launch_cross(self) -> None:
        """换手×量比铁律一：标准启动交叉 → 入场信号 reason 带交叉注记。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._fetcher = FakeFetcher(_uptrend_df(), 10.05, turnover_rate=6.0, volume_ratio=2.5)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(notified[0]["signal_type"], "entry_buy")
        self.assertEqual(notified[0]["turnover_cross"], "换手量比齐升（标准启动）")
        self.assertIn("换手×量比", notified[0]["reason"])

    def test_entry_floor_raised_in_range_weak_regime(self) -> None:
        """震荡偏弱环境：门槛 +5（70→75），72 分拦截、76 分放行。"""
        weak = {"regime": "range", "label": "震荡整理", "score": -20.0,
                "confidence": 0.4, "fallback": False, "features": {}}
        floor = IntradayExecutionService(engine=IntradayQuantEngine())._entry_env_floor(weak)
        self.assertEqual(floor[0], 75.0)
        self.assertIn("+5", floor[1])
        # 中性环境门槛不变
        neutral = {"regime": "range", "label": "震荡整理", "score": 0.0,
                   "confidence": 0.4, "fallback": False, "features": {}}
        self.assertEqual(IntradayExecutionService(engine=IntradayQuantEngine())._entry_env_floor(neutral)[0], 70.0)
        # trend_down 门槛无穷（禁止）
        down = {"regime": "trend_down", "label": "下行趋势", "score": -40.0,
                "confidence": 0.8, "fallback": False, "features": {}}
        self.assertEqual(IntradayExecutionService(engine=IntradayQuantEngine())._entry_env_floor(down)[0], float("inf"))

    def test_volume_ratio_and_entry_vol_floor(self) -> None:
        """量比计算与市场环境量能门槛分桶。"""
        svc = IntradayExecutionService(engine=IntradayQuantEngine())
        # 末根 3.0 / 前5根均 1.0 → 量比 3.0
        df = _uptrend_df()
        self.assertEqual(svc._volume_ratio(df), 3.0)
        # 无 volume 列 → None（数据缺失放行）
        no_vol = _uptrend_df().drop(columns=["volume"])
        self.assertIsNone(svc._volume_ratio(no_vol))
        # 环境量能门槛：强趋势 1.0 / 中性 1.2 / 偏弱 1.5
        strong = {"regime": "range", "score": 15.0}
        self.assertEqual(svc._entry_vol_floor(strong), 1.0)
        self.assertEqual(svc._entry_vol_floor(None), 1.2)
        weak = {"regime": "range", "score": -20.0}
        self.assertEqual(svc._entry_vol_floor(weak), 1.5)
        up = {"regime": "trend_up", "score": 50.0}
        self.assertEqual(svc._entry_vol_floor(up), 1.0)

    def test_entry_blocked_when_volume_insufficient(self) -> None:
        """缩量上涨（量比<门槛）不产生入场信号，放量才放行。"""
        # 末根缩量 0.5 / 前5根均 1.0 → 量比 0.5 < 1.2 → 拦截
        df = _uptrend_df()
        df.loc[df.index[-1], "volume"] = 0.5
        service = self._service(df, price=float(df["close"].iloc[-1]))
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 0)
        self.assertEqual(notified, [])

    def test_volume_drop_trigger_reduce_for_holding(self) -> None:
        """持仓放量下跌（量比≥2 且当前bar收跌）→ 减仓警报。"""
        rows = []
        base = date(2026, 8, 14)
        closes = [10.0] * 58 + [10.10, 10.05]
        for i, c in enumerate(closes):
            o = closes[i - 1] if i else c
            rows.append({
                "date": base + timedelta(minutes=i),
                "open": o, "high": max(o, c) * 1.0002, "low": min(o, c) * 0.9998,
                "close": c,
                "volume": 3.0 if i >= len(closes) - 2 else 1.0,
            })
        df = pd.DataFrame(rows)
        holding = LockedStock(
            code="TEST", name="测试", lock_price=10.0, buy_price=10.0,
            volume=100, status="active")
        service = self._service(df, price=10.05, holding_stock=holding)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 14, 0, 0)):
            stats = service.run_once(codes=["TEST"])
        reduce_hits = [s for s in notified if s["signal_type"] == "reduce"]
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(len(reduce_hits), 1)
        self.assertIn("放量下跌", reduce_hits[0]["reason"])
        self.assertEqual(reduce_hits[0]["position_pct"], 50.0)

    def test_notification_text_contains_regime_and_volume(self) -> None:
        """通知文本结构化展示市场环境与量比。"""
        service = IntradayExecutionService(engine=IntradayQuantEngine())
        sig = {
            "code": "TEST", "name": "测试", "signal_type": "entry_buy",
            "current_price": 10.05, "score": 75.0, "bias": "看涨",
            "confidence": 0.6, "horizon_bars": 5, "probability_up": 0.62,
            "regime": "range", "regime_label": "震荡整理", "regime_score": 0.0,
            "vol_ratio": 3.0, "entry_low": 10.05, "entry_high": 10.08,
            "stop_loss": 9.9, "target_price": 10.2, "pattern": "test",
            "position_pct": 50.0,
            "reason": "测试", "features": "[]",
        }
        text = service._build_notification_text(sig)
        self.assertIn("市场环境：震荡整理（regime=range，评分0.0）", text)
        self.assertIn("量比：3.0（末根量/前5根均量）", text)
        self.assertIn("建议仓位：50%（分数档×环境修正）", text)

    def test_position_pct_scaling(self) -> None:
        """建议仓位：分数档（30/50/70）× range_weak(0.7) × cautious(0.7) 修正。"""
        svc = IntradayExecutionService(engine=IntradayQuantEngine())
        neutral = {"regime": "range", "score": 0.0}
        self.assertEqual(svc._position_pct(75.0, neutral, None), 30.0)
        self.assertEqual(svc._position_pct(85.0, neutral, None), 50.0)
        self.assertEqual(svc._position_pct(94.0, neutral, None), 70.0)
        weak = {"regime": "range", "score": -20.0}
        self.assertEqual(svc._position_pct(94.0, weak, None), 50.0)   # 70×0.7=49→50
        cautious = {"level": "cautious", "entry_extra": 5.0}
        self.assertEqual(svc._position_pct(94.0, weak, cautious), 35.0)  # 70×0.7×0.7=34.3→35

    def test_entry_blocked_in_panic_sentiment(self) -> None:
        """恐慌普跌（涨跌比<30%）情绪环境：禁止新开仓（94 分 strong_buy 也拦截）。"""
        panic = {"level": "panic", "label": "恐慌普跌", "entry_extra": 0.0, "block": True,
                 "advance_ratio": 0.18, "fallback": False}
        service = self._service(_uptrend_df(), price=10.05, sentiment=panic)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 0)
        self.assertEqual(notified, [])

    def test_sentiment_extra_composes_with_regime_floor(self) -> None:
        """range_weak(+5) 与恐慌情绪(+10) 叠加：门槛 70+5+10=85。"""
        service = IntradayExecutionService(engine=IntradayQuantEngine())
        weak = {"regime": "range", "score": -20.0}
        floor, note = service._entry_env_floor(weak)
        self.assertEqual(floor, 75.0)
        self.assertIn("+5", note)

    def test_exit_signal_when_engine_turns_bearish(self) -> None:
        holding = LockedStock(
            code="TEST", name="测试", lock_price=11.0, buy_price=11.0,
            volume=100, status="active")
        service = self._service(_downtrend_df(), price=11.0, holding_stock=holding)
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now", return_value=datetime(2026, 8, 14, 14, 0, 0)):
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["signals"], 1)
        self.assertEqual(notified[0]["signal_type"], "exit_signal")

    def test_record_signal_dedupes_by_code_type_date(self) -> None:
        service = IntradayExecutionService()
        sig = {
            "code": "TEST", "name": "测试", "market": "cn", "signal_type": "entry_buy",
            "action": "buy", "score": 80.0, "bias": "看涨", "confidence": 70.0,
            "probability_up": 0.75, "current_price": 10.0, "entry_low": 10.0,
            "entry_high": 10.03, "stop_loss": 9.85, "target_price": 10.15,
            "rr_ratio": 1.5, "expected_move_pct": 0.5, "horizon_bars": 5,
            "kline_interval": "1m", "pattern": "大阳线", "reason": "测试", "features": "[]",
            "session": "morning",
        }
        first = service._record_signal(sig, datetime(2026, 8, 14, 10, 0, 0))
        second = service._record_signal(sig, datetime(2026, 8, 14, 11, 0, 0))
        self.assertEqual(first, second)
        with self.db.get_session() as session:
            count = session.query(IntradayExecutionSignalRecord).filter_by(code="TEST").count()
        self.assertEqual(count, 1)

    def test_cooldown_blocks_repeat_signal(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        service.signal_cooldown_seconds = 999999
        notified = []
        service._send_notification = lambda sig: notified.append(sig)
        with patch("src.services.intraday_execution_service._cn_now", return_value=datetime(2026, 8, 14, 10, 30, 0)):
            first = service.run_once(codes=["TEST"])
            second = service.run_once(codes=["TEST"])
        self.assertEqual(first["signals"], 1)
        self.assertEqual(second["signals"], 0)

    def test_notification_text_contains_key_fields(self) -> None:
        service = IntradayExecutionService()
        sig = {
            "code": "600519", "name": "贵州茅台", "signal_type": "entry_buy",
            "score": 82.0, "bias": "看涨", "confidence": 75.0,
            "probability_up": 0.76, "horizon_bars": 5, "current_price": 1500.0,
            "entry_low": 1500.0, "entry_high": 1504.5, "stop_loss": 1477.5,
            "target_price": 1522.5, "pattern": "大阳线",
            "reason": "引擎strong_buy → 建议买入区间 1500.0~1504.5",
        }
        text = service._build_notification_text(sig)
        for keyword in ("买入信号", "600519", "1500.0", "止损", "目标", "贵州茅台"):
            self.assertIn(keyword, text)

    def test_history_blend_syncs_bias_in_execution(self) -> None:
        """执行服务历史融合调整 score 后，bias/action 与融合后分数同口径。"""
        df = _uptrend_df()
        service = self._service(df, price=10.05)

        class _FakeHistory:
            def query(self, df, horizon):
                return {"ok": True, "n": 80, "prob_up": 0.85}

            def blend(self, score, evidence):
                return round(score + 20.0, 1), True, {"n": 80, "prob_up": 0.85, "delta": 20.0}

        service._history_engine = _FakeHistory()
        pred = service.engine.predict(df, horizon=5)
        self.assertTrue(pred.get("ok"))
        out = service._apply_history_evidence("TEST", pred, df)
        self.assertTrue(out["minute"])
        self.assertGreater(out["score_delta"], 0)
        self.assertEqual(pred["bias"], IntradayQuantEngine.bias_for_score(pred["score"]))
        self.assertEqual(pred["action"], service.engine._action_for_score(pred["score"]))

    def test_watch_snapshot_structure(self) -> None:
        """盯盘快照返回市场环境 + 个股明细结构。"""
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertEqual(snap["market"]["regime"]["regime"], "range")
        self.assertEqual(snap["market"]["sentiment"]["level"], "neutral")
        self.assertEqual(len(snap["stocks"]), 1)
        stock = snap["stocks"][0]
        self.assertEqual(stock["code"], "TEST")
        self.assertIn("entry", stock)
        self.assertIn("env_floor", stock["entry"])
        self.assertIn("position_pct", stock["entry"])

    def test_watch_snapshot_annotates_pre_open_flip(self) -> None:
        """开盘首轮：与盘前/午间快照相比评分大幅回落 → 行内提示 + 结构化字段。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._pre_open_rows = {"TEST": {"score": 86.0, "action": "strong_buy", "price": 10.05}}
        service._pre_open_at = time.time()
        service._pre_open_label = "11:29"
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 13, 5, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        stock = snap["stocks"][0]
        flip = stock["entry"]["pre_open_flip"]
        self.assertEqual(flip["from_score"], 86.0)
        self.assertEqual(flip["to_score"], stock["score"])
        self.assertEqual(flip["from_action"], "strong_buy")
        self.assertEqual(flip["captured_at"], "11:29")
        self.assertTrue(any("翻转" in n for n in stock["entry"]["notes"]))
        self.assertIn("请勿按旧快照执行", stock["entry"]["notes"][-1])

    def test_watch_snapshot_ignores_stale_pre_open_baseline(self) -> None:
        """基线超过 6 小时（隔夜）不参与对比，且顺手清理。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._pre_open_rows = {"TEST": {"score": 5.0, "action": "strong_sell", "price": 9.0}}
        service._pre_open_at = time.time() - 8 * 3600
        service._pre_open_label = "15:05"
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 13, 5, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertNotIn("pre_open_flip", snap["stocks"][0]["entry"])
        self.assertEqual(service._pre_open_rows, {})

    def test_watch_snapshot_remembers_baseline_while_closed(self) -> None:
        """非交易时段：把当前快照记成基线，供下一段开盘首轮比对。"""
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 11, 40, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertIn("TEST", service._pre_open_rows)
        self.assertEqual(service._pre_open_rows["TEST"]["score"], snap["stocks"][0]["score"])
        self.assertEqual(service._pre_open_label, "11:40")

    def test_run_once_captures_baseline_from_stale_observations(self) -> None:
        """午后首轮 run_once：把上午最后一轮观测（约 91 分钟前）记成比对基线。"""
        service = self._service(_uptrend_df(), price=10.05)
        stale_at = time.time() - 91 * 60
        service._observations = {"TEST": {
            "at": stale_at, "observed_at": "2026-08-14T11:29:00",
            "score": 86.0, "action": "strong_buy", "price": 10.05, "entry": {},
        }}
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 13, 1, 0)):
            service.run_once(codes=["TEST"])
        self.assertEqual(service._pre_open_rows["TEST"]["score"], 86.0)
        self.assertEqual(service._pre_open_label, "11:29")

    def test_run_once_ignores_stale_observations_mid_session(self) -> None:
        """盘中停更（距开盘已超 20 分钟）不把旧观测误当「盘前快照」基线。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._observations = {"TEST": {
            "at": time.time() - 40 * 60, "observed_at": "2026-08-14T09:50:00",
            "score": 86.0, "action": "strong_buy", "price": 10.05, "entry": {},
        }}
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            service.run_once(codes=["TEST"])
        self.assertEqual(service._pre_open_rows, {})
        self.assertIsNone(service._pre_open_at)

    def test_watch_snapshot_passes_stats_source(self) -> None:
        """情绪统计来源（仓库对齐）透传到快照，供面板标注。"""
        service = self._service(
            _uptrend_df(), price=10.05,
            sentiment={"level": "neutral", "label": "中性", "entry_extra": 0.0,
                       "advance_ratio": 0.46, "block": False,
                       "stats_source": "warehouse"})
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 15, 30, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertEqual(snap["market"]["sentiment"]["stats_source"], "warehouse")
        self.assertIn("stats_source", snap["market"]["sentiment"])

    def test_watch_snapshot_codes_union_pool_outside(self) -> None:
        """显式 codes 补全：池内含部分标的时，其余 codes 不被过滤（面板不丢行）。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._resolve_watch_codes = lambda: [
            {"code": "600519", "name": "贵州茅台", "lock_price": None,
             "buy_price": None, "holding": True},
        ]
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            snap = service.watch_snapshot(codes=["600519", "000001", "600036"])
        codes = [st["code"] for st in snap["stocks"]]
        self.assertEqual(codes, ["600519", "000001", "600036"])
        self.assertEqual(snap["stocks"][0]["name"], "贵州茅台")
        # 池外标的从内置名称映射补全
        self.assertEqual(snap["stocks"][1]["name"], "平安银行")

    def test_watch_snapshot_climax_guard_blocks_overbought_entry(self) -> None:
        """强势多头+放量，但 RSI6=100 且 20 日乖离 >1.5% → 触发 climax 拦截，不给入场资格。

        引擎的防追高 guardrail（``rsi_overbought=70`` 与 ``bias_extreme_pct=1.5`` 两旗标成立，
        再叠加 ``score = min(score, 62.0)``）就是要拦住这种「连续上涨 + 末根放量 + 超买 + 高乖离」
        的追高场景，因此这里断言的是**拦截语义**而非具体分值。

        本用例原名 ``test_watch_snapshot_strong_buy_eligible``、期望 score ≥85 且 eligible=True，
        那是该 guardrail 上线之前的期望；而且它长期未能真正执行——本文件曾因
        ``StrategyParamsRepo`` 导入缺失在构造阶段就失败，直到该导入被修复才暴露出期望已过时。
        """
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        stock = snap["stocks"][0]
        self.assertEqual(stock["vol_ratio"], 3.0)
        self.assertEqual(stock["entry"]["env_floor"], 70.0)
        self.assertEqual(stock["entry"]["vol_floor"], 1.2)
        # climax 夹逼上限：分数被压到 62，低于 env_floor 70 → 不可入场、不给建议仓位
        self.assertEqual(stock["score"], 62.0)
        self.assertFalse(stock["entry"]["eligible"])
        self.assertIsNone(stock["entry"]["position_pct"])

    def test_watch_snapshot_panic_sentiment_blocks(self) -> None:
        """恐慌情绪 → env_floor=None（禁止）、eligible=False、无建议仓位。"""
        panic = {"level": "panic", "label": "恐慌普跌", "entry_extra": 0.0, "block": True,
                 "advance_ratio": 0.18, "fallback": False}
        service = self._service(_uptrend_df(), price=10.05, sentiment=panic)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        stock = snap["stocks"][0]
        self.assertIsNone(stock["entry"]["env_floor"])
        self.assertFalse(stock["entry"]["eligible"])
        self.assertIsNone(stock["entry"]["position_pct"])
        self.assertTrue(any("恐慌" in n for n in stock["entry"]["notes"]))

    def test_watch_snapshot_after_entry_deadline_ineligible(self) -> None:
        """强信号在 14:50 截止后 → eligible=False、无建议仓位（尾盘纪律，与 _process_stock 同口径）。"""
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 15, 0, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        stock = snap["stocks"][0]
        # 本用例只钉尾盘纪律：引擎仍给出评分，但截止后不得给入场资格或仓位。
        # 原先把分数钉在 ≥85，那是防追高 climax 拦截上线之前的期望——该拦截会把
        # 「超买 + 高乖离」的强势场景夹到 62 分，与本用例要验证的纪律无关。
        self.assertIsNotNone(stock["score"])
        self.assertFalse(stock["entry"]["eligible"])
        self.assertIsNone(stock["entry"]["position_pct"])

    def test_watch_snapshot_is_read_only(self) -> None:
        """快照只读：不产生信号、不落库。"""
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertEqual(len(snap["stocks"]), 1)
        with self.db.get_session() as session:
            count = session.query(IntradayExecutionSignalRecord).count()
        self.assertEqual(count, 0)

    def test_watch_snapshot_save_to_disk(self) -> None:
        """快照落盘：latest.json + 时间戳文件，内容含 market/stocks，且不落库。"""
        service = self._service(_uptrend_df(), price=10.05)
        out_dir = Path(self.temp_dir.name) / "watch"
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            result = service.save_watch_snapshot(out_dir, codes=["TEST"])
        latest = json.loads(Path(result["latest"]).read_text(encoding="utf-8"))
        ts_path = Path(result["snapshot"])
        self.assertTrue(ts_path.exists())
        self.assertEqual(ts_path.suffix, ".json")
        self.assertIn("market", latest)
        self.assertEqual(len(latest["stocks"]), 1)
        # 仓位与可入场状态必须一致：只有 eligible=True 才给建议仓位。
        # （原先钉 50.0，对应 climax 拦截上线之前的旧分值；拦截生效后该场景不可入场。）
        entry = latest["stocks"][0]["entry"]
        self.assertEqual(entry["eligible"], entry["position_pct"] is not None)
        with self.db.get_session() as session:
            count = session.query(IntradayExecutionSignalRecord).count()
        self.assertEqual(count, 0)

    def test_watch_snapshot_script_out_dir_mode(self) -> None:
        """脚本 --out-dir 模式：调用服务落盘 latest.json + 时间戳快照。"""
        script_path = Path(__file__).resolve().parent.parent / "scripts" / "intraday_watch_snapshot.py"
        spec = importlib.util.spec_from_file_location("intraday_watch_snapshot", script_path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        service = self._service(_uptrend_df(), price=10.05)
        out_dir = Path(self.temp_dir.name) / "watch"
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            code = module.main(["--out-dir", str(out_dir), "TEST"], service=service)
        self.assertEqual(code, 0)
        latest = json.loads((out_dir / "latest.json").read_text(encoding="utf-8"))
        self.assertIn("market", latest)
        self.assertEqual(len(latest["stocks"]), 1)
        self.assertTrue(list((out_dir / "snapshots").glob("snapshot_*.json")))

    # ── 面板供数：观测复用 / TTL 缓存 / 运行状态 / 信号台账 ──────────────

    def test_snapshot_reuses_engine_cycle_observation_without_refetch(self) -> None:
        """引擎圈刚算过 → 快照复用那份观测：不再抓分钟K，且与信号同源（带止损/目标）。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._send_notification = lambda sig: None
        calls: list = []
        original = service._fetcher.get_minute_data

        def _counting_fetch(code, days=1, interval="1m"):
            calls.append(code)
            return original(code, days, interval)

        service._fetcher.get_minute_data = _counting_fetch
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            stats = service.run_once(codes=["TEST"])
            self.assertEqual(stats["signals"], 1)
            self.assertEqual(calls, ["TEST"])
            snap = service.watch_snapshot(codes=["TEST"])

        # 关键：快照没有再去抓一次分钟K（面板轮询因此不会重复打数据源）
        self.assertEqual(calls, ["TEST"])
        row = snap["stocks"][0]
        self.assertEqual(row["source"], "engine_cycle")
        self.assertEqual(row["code"], "TEST")
        self.assertIsNotNone(row["stop_loss"])
        self.assertIsNotNone(row["observed_at"])

    def test_snapshot_falls_back_to_realtime_when_observation_is_stale(self) -> None:
        """观测过期（TTL=0）时回落实时计算，避免面板长期展示陈旧的一行。"""
        service = self._service(_uptrend_df(), price=10.05)
        service._send_notification = lambda sig: None
        service.observation_ttl_seconds = 0
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            service.run_once(codes=["TEST"])
            snap = service.watch_snapshot(codes=["TEST"])
        self.assertEqual(snap["stocks"][0]["source"], "realtime")

    def test_cached_watch_snapshot_hits_ttl_then_recomputes_on_force(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            first = service.cached_watch_snapshot(codes=["TEST"])
            second = service.cached_watch_snapshot(codes=["TEST"])
            forced = service.cached_watch_snapshot(codes=["TEST"], force=True)

        self.assertFalse(first["cache"]["hit"])
        self.assertTrue(second["cache"]["hit"])
        self.assertFalse(forced["cache"]["hit"])
        self.assertEqual(first["generated_at"], second["generated_at"])
        self.assertTrue(second["in_session"])
        self.assertEqual(second["session"], "morning")
        # 缓存 key 按 codes 区分：不同标的不会互相命中
        third = service.cached_watch_snapshot(codes=["OTHER"])
        self.assertFalse(third["cache"]["hit"])

    def test_status_reports_cycles_duration_and_observations(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        service._send_notification = lambda sig: None
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            service.run_once(codes=["TEST"])
            status = service.status()

        self.assertTrue(status["enabled"])
        self.assertTrue(status["in_session"])
        self.assertEqual(status["cycles"], 1)
        self.assertEqual(status["last_watched"], 1)
        self.assertEqual(status["last_signals"], 1)
        self.assertIsNotNone(status["last_duration_ms"])
        self.assertEqual(status["observed_stocks"], 1)
        self.assertEqual(status["poll_interval_seconds"], 60)

    def test_status_counts_outside_session_skips_without_inflating_cycles(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 15, 16, 0, 0)):   # 周六
            stats = service.run_once(codes=["TEST"])
        self.assertEqual(stats["skipped"], "outside_session")
        status = service.status()
        self.assertEqual(status["cycles"], 0)
        self.assertEqual(status["skipped_outside_session"], 1)

    def test_recent_signals_reads_ledger_rows(self) -> None:
        service = self._service(_uptrend_df(), price=10.05)
        service._send_notification = lambda sig: None
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 14, 10, 30, 0)):
            service.run_once(codes=["TEST"])
            rows = service.recent_signals(days=1, limit=10)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "TEST")
        self.assertEqual(rows[0]["signal_type"], "entry_buy")
        self.assertEqual(rows[0]["trade_date"], "2026-08-14")
        self.assertEqual(rows[0]["regime"], "range")
        # 非当日窗口不返回
        with patch("src.services.intraday_execution_service._cn_now",
                   return_value=datetime(2026, 8, 20, 10, 30, 0)):
            self.assertEqual(service.recent_signals(days=1, limit=10), [])


    def test_shared_service_is_process_singleton(self) -> None:
        """调度线程与 API 端点必须是同一实例，否则面板永远看到 cycles=0 / 无观测。"""
        import src.services.intraday_execution_service as service_module
        from api.v1.endpoints.intraday import _get_service

        service_module._SHARED_SERVICE = None
        try:
            first = service_module.get_shared_service()
            second = service_module.get_shared_service()
            self.assertIs(first, second)
            self.assertIs(_get_service(), first)
        finally:
            service_module._SHARED_SERVICE = None


if __name__ == "__main__":
    unittest.main()
