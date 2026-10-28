# -*- coding: utf-8 -*-
"""信号统计台账脚本单元测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd
from dotenv import dotenv_values

from src.config import Config
from src.services.intraday_execution_service import _cn_now
from src.storage import DatabaseManager, IntradayExecutionSignalRecord

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "update_signal_stats.py"
_SPEC = importlib.util.spec_from_file_location("update_signal_stats", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_STATS = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_STATS)


def _rising_df(base: date) -> pd.DataFrame:
    rows, prev = [], 10.0
    for i in range(8):
        close = 10.0 * (1.01 ** i)
        rows.append({
            "date": datetime.combine(base, time(10, 0)) + timedelta(minutes=i),
            "open": prev, "high": max(prev, close) * 1.0002,
            "low": min(prev, close) * 0.9998, "close": close, "volume": 1.0,
        })
        prev = close
    return pd.DataFrame(rows)


def _canned_review() -> dict:
    return {
        "signals_total": 3, "evaluated": 3,
        "by_type": {
            "entry_buy|buy": {
                "signal_type": "entry_buy", "action": "buy", "count": 3,
                "horizons": {
                    "1": {"n": 3, "hits": 2, "directional": 3},
                    "5": {"n": 3, "hits": 2, "directional": 3},
                },
            },
        },
        "by_date": {"2026-08-14": {"1": {"n": 3, "hits": 2, "directional": 3}}},
        "totals": {"1": {"n": 3, "hits": 2, "directional": 3},
                   "5": {"n": 3, "hits": 2, "directional": 3}},
    }


class UpdateSignalStatsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        # 不用 TemporaryDirectory：CI 上曾出现清理阶段 OSError(ENOTEMPTY)
        # （SQLite 旁路文件/连接释放与 rmtree 竞态），改用 mkdtemp + 容错删除。
        self.tmp = tempfile.mkdtemp(prefix="dsa_signal_stats_")
        self.db_path = Path(self.tmp) / "stats.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        try:
            DatabaseManager.reset_instance()
            Config.reset_instance()
        finally:
            os.environ.pop("DATABASE_PATH", None)
            shutil.rmtree(self.tmp, ignore_errors=True)

    def test_build_stats_adds_hit_rates_and_advisory(self) -> None:
        stats = _STATS.build_stats(_canned_review(), date(2026, 8, 1), date(2026, 8, 15),
                                   threshold=0.50)
        h1 = stats["by_type"]["entry_buy|buy"]["horizons"]["1"]
        self.assertEqual(h1["hit_rate"], round(2 / 3, 4))
        self.assertEqual(stats["totals"]["5"]["hit_rate"], round(2 / 3, 4))
        self.assertIsNotNone(stats["advisory"]["entry_h5_rate"])
        self.assertTrue(any("买入侧 h5 命中率 66.7%" in n for n in stats["advisory"]["notes"]))
        self.assertEqual(stats["window"]["day_from"], "2026-08-01")

    def test_build_stats_no_samples_no_advisory(self) -> None:
        stats = _STATS.build_stats({"signals_total": 0, "evaluated": 0,
                                    "by_type": {}, "by_date": {}, "totals": {}},
                                   date(2026, 8, 14), date(2026, 8, 15))
        self.assertEqual(stats["by_type"], {})
        self.assertEqual(stats["advisory"]["notes"], [])

    def test_build_tuning_raises_entry_floor_when_below_threshold(self) -> None:
        """买入侧命中率显著低于阈值 → 调参草案建议上调评分门槛。"""
        tuning = _STATS.build_tuning(0.42, 8, None, 0, threshold=0.50)
        self.assertIsNotNone(tuning["entry"])
        self.assertEqual(tuning["entry"]["action"], "raise_min_score")
        self.assertEqual(tuning["entry"]["param"], "INTRADAY_ENTRY_MIN_SCORE")
        self.assertGreater(tuning["entry"]["suggested"], tuning["entry"]["current"])
        self.assertIsNone(tuning["exit"])
        self.assertLessEqual(tuning["entry"]["bump"], 15)

    def test_build_tuning_exit_side_and_insufficient_samples(self) -> None:
        """离场侧命中率低 → 止盈目标建议上调；样本不足 → 不调参。"""
        tuning = _STATS.build_tuning(None, 0, 0.44, 7, threshold=0.50)
        self.assertIsNotNone(tuning["exit"])
        self.assertEqual(tuning["exit"]["action"], "hold_longer")
        self.assertEqual(tuning["exit"]["param"], "INTRADAY_TAKE_PROFIT_PCT")
        empty = _STATS.build_tuning(0.40, 3, None, 0, threshold=0.50)
        self.assertIsNone(empty["entry"])
        self.assertTrue(empty["notes"])

    def test_main_writes_json_ledger(self) -> None:
        today = _cn_now().date()
        yesterday = today - timedelta(days=1)
        with self.db.get_session() as session:
            for day in (yesterday, today):
                session.add(IntradayExecutionSignalRecord(
                    code="600519", name="贵州茅台", market="cn", signal_type="entry_buy",
                    action="buy", score=80.0, current_price=10.0, trade_date=day,
                    created_at=datetime.combine(day, time(10, 2))))
            session.commit()
        combined = pd.concat([
            _rising_df(yesterday), _rising_df(today),
        ], ignore_index=True)
        out_json = Path(self.tmp) / "stats.json"
        code = _STATS.main(["--days", "3", "--out", str(out_json)],
                           df_provider=lambda c, d: combined)
        self.assertEqual(code, 0)
        stats = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(stats["evaluated"], 2)
        self.assertEqual(stats["by_type"]["entry_buy|buy"]["count"], 2)
        self.assertEqual(stats["by_type"]["entry_buy|buy"]["horizons"]["1"]["hit_rate"], 1.0)
        self.assertEqual(len(stats["by_date"]), 2)
        self.assertTrue(stats["advisory"]["notes"])
        self.assertIn("tuning", stats)

    def test_apply_tuning_writes_env_and_history(self) -> None:
        """应用草案：.env 更新 + 历史记录含 before/after。"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            history_path = td_path / "history.json"
            tuning = {
                "entry": {"param": "INTRADAY_ENTRY_MIN_SCORE", "current": 70.0,
                          "suggested": 75.0, "action": "raise_min_score",
                          "reason": "买入侧命中率低", "n": 8},
                "exit": None,
            }
            result = _STATS.apply_tuning(tuning, env_path, history_path)
            self.assertTrue(result["applied"])
            self.assertEqual(dotenv_values(env_path)["INTRADAY_ENTRY_MIN_SCORE"], "75")
            history = json.loads(history_path.read_text(encoding="utf-8"))
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["changes"][0]["before"], "70")

    def test_apply_tuning_records_baseline_snapshot(self) -> None:
        """应用时记录基线命中率快照（供后续 A/B 对比）。"""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            history_path = td_path / "history.json"
            baseline = {"entry_h5_rate": 0.42, "entry_h5_n": 8,
                        "exit_h5_rate": None, "exit_h5_n": 0,
                        "generated_at": "2026-08-15T10:00:00",
                        "window": {"days": 10, "day_from": "2026-08-01", "day_to": "2026-08-15"}}
            _STATS.apply_tuning(
                {"entry": {"param": "INTRADAY_ENTRY_MIN_SCORE", "current": 70.0,
                           "suggested": 75.0, "action": "raise_min_score",
                           "reason": "r", "n": 8}, "exit": None},
                env_path, history_path, baseline=baseline)
            history = json.loads(history_path.read_text(encoding="utf-8"))
            self.assertEqual(history[0]["baseline"]["entry_h5_rate"], 0.42)

    def test_apply_tuning_no_suggestions_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            result = _STATS.apply_tuning({"entry": None, "exit": None}, env_path,
                                         td_path / "history.json")
            self.assertFalse(result["applied"])
            self.assertEqual(dotenv_values(env_path)["INTRADAY_ENTRY_MIN_SCORE"], "70")

    def test_build_tuning_track_compares_rates(self) -> None:
        """调参跟踪：当前命中率 vs 应用前基线 → 改善/恶化判定。"""
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "history.json"
            hp.write_text(json.dumps([
                {"applied_at": "2026-08-10T16:00:00", "changes": [],
                 "baseline": {"entry_h5_rate": 0.40, "exit_h5_rate": None}},
            ]), encoding="utf-8")
            improved = _STATS.build_tuning_track(
                {"advisory": {"entry_h5_rate": 0.52, "exit_h5_rate": None}}, hp)
            self.assertEqual(len(improved["comparisons"]), 1)
            self.assertEqual(improved["comparisons"][0]["delta_pp"], 12.0)
            self.assertEqual(improved["comparisons"][0]["verdict"], "改善")
            worsened = _STATS.build_tuning_track(
                {"advisory": {"entry_h5_rate": 0.35, "exit_h5_rate": None}}, hp)
            self.assertEqual(worsened["comparisons"][0]["verdict"], "恶化")
            self.assertEqual(
                _STATS.build_tuning_track({"advisory": {}}, Path(td) / "none.json")["comparisons"], [])

    def test_build_stats_includes_tuning_track(self) -> None:
        """台账携带调参跟踪段，advisory 含「调参跟踪」行。"""
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "history.json"
            hp.write_text(json.dumps([
                {"applied_at": "2026-08-10T16:00:00", "changes": [],
                 "baseline": {"entry_h5_rate": 0.40, "exit_h5_rate": None}},
            ]), encoding="utf-8")
            stats = _STATS.build_stats(_canned_review(), date(2026, 8, 1), date(2026, 8, 15),
                                       history_path=hp)
            self.assertIn("tuning_track", stats)
            self.assertEqual(len(stats["tuning_track"]["comparisons"]), 1)
            self.assertTrue(any("调参跟踪" in n for n in stats["advisory"]["notes"]))

    def test_rollback_restores_previous_value(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            history_path = td_path / "history.json"
            _STATS.apply_tuning(
                {"entry": {"param": "INTRADAY_ENTRY_MIN_SCORE", "current": 70.0,
                           "suggested": 80.0, "action": "raise_min_score",
                           "reason": "t", "n": 8}, "exit": None},
                env_path, history_path)
            result = _STATS.rollback_tuning(env_path, history_path)
            self.assertTrue(result["rolled_back"])
            self.assertEqual(dotenv_values(env_path)["INTRADAY_ENTRY_MIN_SCORE"], "70")
            self.assertEqual(json.loads(history_path.read_text(encoding="utf-8")), [])

    def _seed_low_hit_signals(self, day) -> None:
        with self.db.get_session() as session:
            for minute in range(5):
                session.add(IntradayExecutionSignalRecord(
                    code="600519", name="贵州茅台", market="cn", signal_type="entry_buy",
                    action="buy", score=80.0, current_price=10.0, trade_date=day,
                    created_at=datetime.combine(day, time(10, minute))))
            session.commit()

    def _low_hit_df(self, day) -> pd.DataFrame:
        closes = [10.0, 10.2, 10.4, 10.6, 10.8, 10.6, 10.4, 10.2, 10.0, 9.8]
        rows, prev = [], closes[0]
        for i, c in enumerate(closes):
            rows.append({
                "date": datetime.combine(day, time(10, 0)) + timedelta(minutes=i),
                "open": prev, "high": max(prev, c) * 1.0002,
                "low": min(prev, c) * 0.9998, "close": c, "volume": 1.0,
            })
            prev = c
        return pd.DataFrame(rows)

    def test_main_apply_requires_yes_confirmation(self) -> None:
        """--apply 无 --yes → 返回 2 且不写入 .env。"""
        day = _cn_now().date()
        self._seed_low_hit_signals(day)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            code = _STATS.main(["--days", "2", "--apply", "--env", str(env_path),
                                "--history", str(td_path / "history.json"),
                                "--out", str(td_path / "stats.json")],
                               df_provider=lambda c, d: self._low_hit_df(day))
            self.assertEqual(code, 2)
            self.assertEqual(dotenv_values(env_path)["INTRADAY_ENTRY_MIN_SCORE"], "70")

    def test_main_apply_yes_updates_env(self) -> None:
        """--apply --yes → 门槛上调写入 .env + 回滚点。"""
        day = _cn_now().date()
        self._seed_low_hit_signals(day)
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            env_path = td_path / ".env"
            env_path.write_text("INTRADAY_ENTRY_MIN_SCORE=70\n", encoding="utf-8")
            history_path = td_path / "history.json"
            code = _STATS.main(["--days", "2", "--apply", "--yes", "--env", str(env_path),
                                "--history", str(history_path),
                                "--out", str(td_path / "stats.json")],
                               df_provider=lambda c, d: self._low_hit_df(day))
            self.assertEqual(code, 0)
            self.assertEqual(dotenv_values(env_path)["INTRADAY_ENTRY_MIN_SCORE"], "75")
            history = json.loads(history_path.read_text(encoding="utf-8"))
            self.assertEqual(history[0]["changes"][0]["before"], "70")
            self.assertIsNotNone(history[0]["baseline"].get("entry_h5_rate"))

    def test_build_notification_alerts_on_tightening(self) -> None:
        """advisory 含建议收紧 → 提醒内容含草案与回滚指引；无收紧 → None。"""
        stats = {
            "window": {"day_from": "2026-08-01", "day_to": "2026-08-15"},
            "signals_total": 10, "evaluated": 8,
            "advisory": {"notes": ["买入侧 h5 命中率 40.0%（阈值 50%）：建议收紧"]},
            "tuning": {"entry": {"param": "INTRADAY_ENTRY_MIN_SCORE", "current": 70.0,
                                 "suggested": 75.0, "reason": "命中率低", "n": 8},
                       "exit": None},
        }
        payload = _STATS.build_notification(stats)
        self.assertIsNotNone(payload)
        self.assertIn("调参提醒", payload["content"])
        self.assertIn("INTRADAY_ENTRY_MIN_SCORE 70.0 → 75.0", payload["content"])
        self.assertIn("--rollback", payload["content"])
        quiet = _STATS.build_notification({"window": {}, "signals_total": 0,
                                           "evaluated": 0,
                                           "advisory": {"notes": []},
                                           "tuning": {"entry": None, "exit": None}})
        self.assertIsNone(quiet)

    def test_should_run_after_close_window(self) -> None:
        """盘后窗口：交易日 15:05-23:59；非交易日/盘前不在窗口。"""
        self.assertTrue(_STATS.should_run_after_close(datetime(2026, 8, 14, 16, 0)))   # 周五盘后
        self.assertTrue(_STATS.should_run_after_close(datetime(2026, 8, 14, 23, 0)))
        self.assertFalse(_STATS.should_run_after_close(datetime(2026, 8, 14, 10, 0)))  # 盘中
        self.assertFalse(_STATS.should_run_after_close(datetime(2026, 8, 15, 16, 0)))  # 周六

    def test_main_notify_calls_sender_when_alert(self) -> None:
        """--notify：有收紧建议时触发发送。"""
        day = _cn_now().date()
        self._seed_low_hit_signals(day)
        sent = []
        original = _STATS.send_notification
        _STATS.send_notification = lambda stats: sent.append(stats) or True
        try:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                code = _STATS.main(["--days", "2", "--notify", "--out", str(td_path / "stats.json")],
                                   df_provider=lambda c, d: self._low_hit_df(day))
                self.assertEqual(code, 0)
                self.assertEqual(len(sent), 1)
        finally:
            _STATS.send_notification = original


if __name__ == "__main__":
    unittest.main()
