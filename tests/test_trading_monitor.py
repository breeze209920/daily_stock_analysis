# -*- coding: utf-8 -*-
"""交易监控模块单测：LC/偏差引擎、三级提醒、留痕与调度去重。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.services.trading_monitor import journal
from src.services.trading_monitor.config import MonitorConfig
from src.services.trading_monitor.engine import (
    ACTION_ENTRY,
    ACTION_EXIT,
    LEVEL_DEVIATION_WARN,
    LEVEL_KEY_CONFIRM,
    LEVEL_STRONG_SIGNAL,
    evaluate,
)
from src.services.trading_monitor.service import TradingMonitorService, is_trading_session
from src.services.trading_monitor.snapshot import MarketSnapshot


def _config(**overrides) -> MonitorConfig:
    base = dict(enabled=True, cooldown_seconds=60)
    base.update(overrides)
    return MonitorConfig(**base)


PREDICTION = {
    "stock_code": "600519",
    "stock_name": "贵州茅台",
    "prev_close": 10.0,
    "open": 10.0,
    "high": 10.5,
    "low": 9.8,
    "close": 10.4,
    "target_date": "2026-12-10",
}


class EngineTest(unittest.TestCase):
    def test_strong_signal_and_entry(self):
        quote = {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_STRONG_SIGNAL)
        self.assertEqual(item["action"], ACTION_ENTRY)
        self.assertAlmostEqual(item["lc_actual_low_to_close_pct"], 8.673, places=2)
        self.assertGreaterEqual(item["match_score"], 75)
        # 留痕必需字段齐全
        for key in (
            "actual", "predicted", "dev_pct", "dev_avg_abs_pct",
            "lc_actual_low_to_high_pct", "lc_pred_low_to_close_pct",
        ):
            self.assertIn(key, item)

    def test_key_confirm_when_lc_between_confirm_and_strong(self):
        quote = {"open": 10.0, "high": 10.45, "low": 9.9, "price": 10.32}
        prediction = dict(PREDICTION, close=10.3, high=10.4, low=9.95)
        item = evaluate(prediction, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_KEY_CONFIRM)

    def test_exit_action_when_price_breaks_predicted_low(self):
        quote = {"open": 10.0, "high": 10.05, "low": 9.6, "price": 9.6}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["action"], ACTION_EXIT)
        self.assertTrue(any("跌破预测低点" in reason for reason in item["reasons"]))

    def test_deviation_warn_when_ohlc_mismatch(self):
        quote = {"open": 10.4, "high": 10.5, "low": 10.15, "price": 10.18}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_DEVIATION_WARN)
        self.assertGreaterEqual(item["dev_avg_abs_pct"], 1.5)

    def test_insufficient_input_returns_none(self):
        self.assertIsNone(evaluate(PREDICTION, {"price": 10.0}, _config()))


class JournalTest(unittest.TestCase):
    def test_append_and_tail_skips_corrupt_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.jsonl"
            journal.append(path, {"stock_code": "600519", "level": "strong_signal"})
            with path.open("a", encoding="utf-8") as handle:
                handle.write("not-json\n")
            journal.append(path, {"stock_code": "000001", "level": "key_confirm"})

            rows = journal.tail(path, 10)
            self.assertEqual([row["stock_code"] for row in rows], ["600519", "000001"])


class _FakeNotifier:
    def __init__(self):
        self.sent = 0

    def send_with_results(self, *_args, **_kwargs):
        self.sent += 1
        return None


class _FakeProvider:
    def __init__(self, quotes):
        self.quotes = quotes
        self.calls = 0

    def fetch(self, codes):
        self.calls += 1
        return MarketSnapshot(quotes=dict(self.quotes), fetched_at=1000.0, elapsed_ms=12.0)


class ServiceTest(unittest.TestCase):
    def _service(self, tmp: str, *, now=1000.0):
        config = _config(alert_log_path=Path(tmp) / "alerts.jsonl")
        provider = _FakeProvider({
            "600519": {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
        })
        service = TradingMonitorService(
            config=config,
            provider=provider,
            now_provider=lambda: now,
            predictions_loader=lambda: ("2026-12-10", {"600519": dict(PREDICTION)}, False, "gen"),
            notifier=_FakeNotifier(),
        )
        return service, provider, config

    def test_run_once_emits_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, provider, config = self._service(tmp)

            state = service.run_once()
            self.assertEqual(state["evaluated"], 1)
            self.assertEqual(state["counts"][LEVEL_STRONG_SIGNAL], 1)
            self.assertEqual(len(state["signals"]), 1)

            lines = journal.tail(config.alert_log_path, 10)
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["stock_code"], "600519")
            self.assertEqual(lines[0]["level"], LEVEL_STRONG_SIGNAL)
            self.assertIn("lc_actual_low_to_close_pct", lines[0])
            self.assertIn("actual_ohlc", lines[0])
            self.assertIn("predicted_ohlc", lines[0])
            self.assertIn("dev_pct", lines[0])

            # 强信号只在等级升高时推送一次
            self.assertEqual(service.notifier.sent, 1)

            # 同一等级、cooldown 内不重复写，也不重复推送
            service.run_once()
            self.assertEqual(len(journal.tail(config.alert_log_path, 10)), 1)
            self.assertEqual(service.notifier.sent, 1)

    def test_disabled_service_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, provider, _ = self._service(tmp)
            service.config = _config(enabled=False, alert_log_path=Path(tmp) / "a.jsonl")

            state = service.run_once()
            self.assertFalse(state["enabled"])
            self.assertEqual(provider.calls, 0)

    def test_latest_state_is_json_serializable(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, _, _ = self._service(tmp)
            service.run_once()
            json.dumps(service.latest(), ensure_ascii=False)


class SessionTest(unittest.TestCase):
    def test_weekend_is_not_session(self):
        from datetime import datetime

        self.assertFalse(is_trading_session(datetime(2026, 12, 12, 10, 0)))  # 周六

    def test_weekday_intraday_is_session(self):
        from datetime import datetime

        self.assertTrue(is_trading_session(datetime(2026, 12, 10, 10, 0)))


if __name__ == "__main__":
    unittest.main()
