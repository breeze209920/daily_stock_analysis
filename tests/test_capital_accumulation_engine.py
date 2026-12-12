# -*- coding: utf-8 -*-
"""主力吸筹识别引擎单测：正例、普通波动反例、派发反例、前瞻验证与早期信号。"""

from __future__ import annotations

import math
import unittest
from datetime import date, timedelta

from src.services.capital_accumulation.config import AccumulationConfig
from src.services.capital_accumulation.engine import detect


def _dates(count: int, start: date = date(2025, 1, 1)) -> list:
    return [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(count)]


def _bar(day: str, open_: float, high: float, low: float, close: float, volume: float) -> dict:
    return {
        "date": day,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": close * volume,
    }


def _baseline(count: int, start: date = date(2025, 1, 1)) -> list:
    """横盘基线：微幅震荡、量能平稳。"""
    days = _dates(count, start)
    bars = []
    for index, day in enumerate(days):
        close = 10.0 + (0.03 if index % 2 == 0 else -0.03)
        bars.append(_bar(day, close - 0.01, close + 0.05, close - 0.05, close, 10_000))
    return bars


def _accumulation_days(count: int, start_date: date, base_price: float = 10.0) -> list:
    """吸筹日：小阳线、温和放量、价格窄幅抬升。"""
    days = _dates(count, start_date)
    bars = []
    price = base_price
    for index, day in enumerate(days):
        open_ = price
        close = price + 0.06
        bars.append(_bar(day, open_, close + 0.02, open_ - 0.02, close, 13_000 + index * 500))
        price = close
    return bars


class DetectTest(unittest.TestCase):
    def test_accumulation_zone_detected_and_validated(self):
        bars = _baseline(60)
        accumulation = _accumulation_days(12, date(2025, 3, 2))
        price = accumulation[-1]["close"]
        markup = []
        for day in _dates(25, date(2025, 3, 14)):
            open_ = price
            price = price + 0.15
            markup.append(_bar(day, open_, price + 0.05, open_ - 0.03, price, 14_000))
        bars.extend(accumulation)
        bars.extend(markup)

        result = detect(bars, AccumulationConfig())

        self.assertEqual(result["data_quality"], "ok")
        self.assertGreaterEqual(len(result["zones"]), 1)
        zone = result["zones"][-1]
        self.assertGreaterEqual(zone["duration_days"], 5)
        self.assertIn(zone["grade"], {"medium", "strong"})
        self.assertGreaterEqual(zone["strength_score"], 62)
        self.assertLessEqual(zone["price_low"], zone["price_high"])
        self.assertGreater(zone["net_flow_ratio"] or 0, 0)
        # 吸筹结束后进入拉升，回溯验证应判定为有效
        self.assertEqual(zone["verification"]["verdict"], "validated")
        self.assertGreater(zone["verification"]["ret_10d_pct"] or 0, 0)
        self.assertGreater(result["stats"]["validated"], 0)

    def test_ordinary_oscillation_produces_no_zone(self):
        days = _dates(120)
        bars = []
        for index, day in enumerate(days):
            close = 10.0 + 0.08 * math.sin(index / 2.0)
            bars.append(_bar(day, close - 0.02, close + 0.06, close - 0.06, close, 10_000 + (index % 3) * 200))

        result = detect(bars, AccumulationConfig())

        self.assertEqual(result["zones"], [])
        self.assertIsNone(result["early_signal"])

    def test_distribution_downtrend_produces_no_zone(self):
        bars = []
        price = 12.0
        for day in _dates(40):
            price += 0.08
            bars.append(_bar(day, price - 0.05, price + 0.08, price - 0.08, price, 12_000))
        for day in _dates(50, date(2025, 2, 10)):
            open_ = price
            price -= 0.12
            # 下跌放量、反弹缩量 → 派发特征
            volume = 22_000 if price < open_ else 7_000
            bars.append(_bar(day, open_, open_ + 0.05, price - 0.05, price, volume))

        result = detect(bars, AccumulationConfig())

        self.assertEqual(result["zones"], [])

    def test_early_signal_on_fresh_accumulation_days(self):
        bars = _baseline(80)
        bars.extend(_accumulation_days(3, date(2025, 3, 22)))

        result = detect(bars, AccumulationConfig())

        signal = result["early_signal"]
        self.assertIsNotNone(signal)
        assert signal is not None
        self.assertEqual(signal["signal"], "capital_accumulation_start")
        self.assertIn(signal["level"], {"watch", "confirm", "strong"})
        self.assertEqual(signal["trigger_date"], bars[-1]["date"])
        self.assertEqual(signal["zone_preview"]["duration_days"], 2)
        self.assertGreater(signal["score"], 0)

    def test_insufficient_bars(self):
        result = detect(_baseline(20), AccumulationConfig())
        self.assertEqual(result["data_quality"], "insufficient")
        self.assertEqual(result["zones"], [])

    def test_stale_accumulation_run_does_not_alert(self):
        bars = _baseline(60)
        bars.extend(_accumulation_days(10, date(2025, 3, 2)))
        bars.extend(_baseline(10, date(2025, 3, 12)))

        result = detect(bars, AccumulationConfig())

        self.assertIsNone(result["early_signal"])


if __name__ == "__main__":
    unittest.main()
