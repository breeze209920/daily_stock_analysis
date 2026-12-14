# -*- coding: utf-8 -*-
"""吸筹秒级监控单测：动作判定、关注池交集、提醒去重。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.services import monitor_alert_bus
from src.services.accumulation_monitor import journal
from src.services.accumulation_monitor.config import AccumMonitorConfig
from src.services.accumulation_monitor.engine import (
    LEVEL_CRITICAL,
    LEVEL_INFO,
    LEVEL_WARNING,
    evaluate_action,
)
from src.services.trading_monitor.universe import UniverseProvider, WatchUniverse


def _cfg(**overrides):
    base = dict(min_grade="medium", zone_touch_pct=0.3)
    base.update(overrides)
    return AccumMonitorConfig(**base)


ANALYSIS = {
    "stock_code": "600519",
    "active_zone": {
        "status": "active",
        "grade": "strong",
        "price_low": 100.0,
        "price_high": 110.0,
        "duration_days": 12,
    },
    "zones": [],
}


class ActionEngineTest(unittest.TestCase):
    def test_zone_touch_strong_is_warning(self):
        item = evaluate_action(ANALYSIS, 105.0, _cfg())
        assert item is not None
        self.assertEqual(item["action"], "zone_touch")
        self.assertEqual(item["level"], LEVEL_WARNING)

    def test_zone_break_is_critical(self):
        item = evaluate_action(ANALYSIS, 99.0, _cfg())
        assert item is not None
        self.assertEqual(item["action"], "zone_break")
        self.assertEqual(item["level"], LEVEL_CRITICAL)

    def test_breakout_is_info(self):
        item = evaluate_action(ANALYSIS, 112.0, _cfg())
        assert item is not None
        self.assertEqual(item["action"], "zone_breakout")
        self.assertEqual(item["level"], LEVEL_INFO)

    def test_weak_grade_filtered(self):
        weak = dict(ANALYSIS)
        weak["active_zone"] = dict(ANALYSIS["active_zone"], grade="weak")
        self.assertIsNone(evaluate_action(weak, 105.0, _cfg()))

    def test_no_price_returns_none(self):
        self.assertIsNone(evaluate_action(ANALYSIS, None, _cfg()))

    def test_tolerance_separates_touch_from_break(self):
        # low=100、容差 0.3% → 99.8 在区间内，99.5 明确跌破下沿
        inside = evaluate_action(ANALYSIS, 99.8, _cfg())
        assert inside is not None
        self.assertEqual(inside["action"], "zone_touch")
        below = evaluate_action(ANALYSIS, 99.5, _cfg())
        assert below is not None
        self.assertEqual(below["action"], "zone_break")
        self.assertEqual(below["level"], LEVEL_CRITICAL)

    def test_dirty_zones_type_does_not_raise(self):
        # 脏数据（zones 非列表）只降级为无动作，不打断整轮评测
        dirty = {"stock_code": "600519", "zones": 123}
        self.assertIsNone(evaluate_action(dirty, 105.0, _cfg()))


class UniverseTest(unittest.TestCase):
    def test_intersect_predictions_focused(self):
        universe = WatchUniverse(
            mode="focused", codes=["600519", "000001"],
            sources={"600519": "holding", "000001": "pick"},
            counts={"total": 2},
        )
        provider = UniverseProvider(
            _cfg(universe_mode="focused"),
            builder=lambda cfg: universe,
            clock=lambda: 100.0,
        )
        predictions = {"600519": {"close": 10}, "000001": {"close": 20}, "300000": {"close": 30}}
        filtered, u = provider.intersect_predictions(predictions)
        self.assertEqual(set(filtered.keys()), {"600519", "000001"})
        self.assertEqual(u.mode, "focused")

    def test_all_mode_keeps_all(self):
        universe = WatchUniverse(mode="all")
        provider = UniverseProvider(
            _cfg(universe_mode="all"),
            builder=lambda cfg: universe,
            clock=lambda: 100.0,
        )
        predictions = {"600519": {}, "000001": {}}
        filtered, _ = provider.intersect_predictions(predictions)
        self.assertEqual(len(filtered), 2)


class AlertBusTest(unittest.TestCase):
    def setUp(self):
        monitor_alert_bus.reset_for_tests()

    def test_cooldown_dedup(self):
        self.assertTrue(monitor_alert_bus.should_emit("s", "600519", "zone_touch", "warning", 60, now=100))
        self.assertFalse(monitor_alert_bus.should_emit("s", "600519", "zone_touch", "warning", 60, now=120))
        self.assertTrue(monitor_alert_bus.should_emit("s", "600519", "zone_touch", "warning", 60, now=200))


class JournalTest(unittest.TestCase):
    def test_append_and_tail(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "alerts.jsonl"
            journal.append(path, {"stock_code": "600519", "n": 1})
            journal.append(path, {"stock_code": "000001", "n": 2})
            rows = journal.tail(path, 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["stock_code"], "000001")


if __name__ == "__main__":
    unittest.main()
