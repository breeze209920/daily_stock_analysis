# -*- coding: utf-8 -*-
"""日线全量历史的近端补拉（本地 stock_daily 停更时）单测。"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import pandas as pd

import api.v1.endpoints.kline as kline


def _frame(dates: list, closes: list) -> pd.DataFrame:
    return pd.DataFrame({
        "date": pd.to_datetime(dates),
        "open": closes,
        "high": closes,
        "low": closes,
        "close": closes,
        "volume": [1000] * len(closes),
        "amount": [10000.0] * len(closes),
        "pct_chg": [0.0] * len(closes),
    })


class DailyTailMergeTest(unittest.TestCase):
    def test_stale_local_merges_fresh_tail(self):
        today = datetime.now().date()
        local = _frame(
            [today - timedelta(days=10), today - timedelta(days=9)],
            [10.0, 10.1],
        )
        # 上游返回重叠日（以更近口径覆盖）+ 最新一日
        fresh = _frame(
            [today - timedelta(days=9), today],
            [10.15, 10.5],
        )
        with patch.object(kline, "_cache_get", return_value=fresh):
            merged, flag = kline._merge_recent_daily_bars("TEST", local, 365)

        self.assertTrue(flag)
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged.iloc[-1]["date"].date(), today)
        overlap = merged[merged["date"] == pd.Timestamp(today - timedelta(days=9))]
        self.assertAlmostEqual(float(overlap.iloc[0]["close"]), 10.15)

    def test_fresh_local_skips_upstream(self):
        today = datetime.now().date()
        local = _frame([today], [10.0])
        with patch.object(kline, "_cache_get") as cache_get:
            merged, flag = kline._merge_recent_daily_bars("TEST", local, 365)

        self.assertFalse(flag)
        cache_get.assert_not_called()
        self.assertEqual(len(merged), 1)

    def test_missing_fresh_keeps_local(self):
        today = datetime.now().date()
        local = _frame([today - timedelta(days=10)], [10.0])
        with patch.object(kline, "_cache_get", return_value=None), \
                patch.object(kline, "_fetch_bars_single_flight", side_effect=RuntimeError("offline")):
            merged, flag = kline._merge_recent_daily_bars("TEST", local, 365)

        self.assertFalse(flag)
        self.assertEqual(len(merged), 1)
        self.assertEqual(float(merged.iloc[-1]["close"]), 10.0)


if __name__ == "__main__":
    unittest.main()
