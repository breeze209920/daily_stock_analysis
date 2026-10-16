# -*- coding: utf-8 -*-
"""
单元测试：批量多级与同级并发调度器 (Batch Engine Scheduler)
"""

import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.core.batch_engine_scheduler import BatchEngineScheduler


def _generate_mock_df(days: int = 60) -> pd.DataFrame:
    dates = pd.date_range(end=pd.Timestamp.now(), periods=days)
    np.random.seed(42)
    prices = 100 + np.cumsum(np.random.randn(days))
    df = pd.DataFrame(
        {
            "date": dates,
            "open": prices * 0.99,
            "high": prices * 1.02,
            "low": prices * 0.98,
            "close": prices,
            "volume": np.random.randint(10000, 50000, size=days),
            "amount": np.random.randint(100000, 500000, size=days),
        }
    )
    return df


class TestBatchEngineScheduler(unittest.TestCase):
    def setUp(self):
        self.scheduler = BatchEngineScheduler(max_workers=2, enable_narrative=True)

    @patch("data_provider.base.DataFetcherManager.get_daily_data")
    def test_process_single_stock_success(self, mock_fetch):
        mock_fetch.return_value = (_generate_mock_df(60), "mock_source")

        result = self.scheduler.process_single_stock("600519", "贵州茅台")

        self.assertTrue(result["available"])
        self.assertEqual(result["stock_code"], "600519")
        self.assertIn("kline_prediction", result)
        self.assertIn("narrative", result)
        self.assertTrue(result["narrative"]["success"])

    @patch("data_provider.base.DataFetcherManager.get_daily_data")
    def test_process_batch_peer_parallelism(self, mock_fetch):
        mock_fetch.return_value = (_generate_mock_df(60), "mock_source")

        stocks = [("600519", "贵州茅台"), ("000001", "平安银行"), ("600036", "招商银行")]
        progress_calls = []

        def on_progress(completed, total):
            progress_calls.append((completed, total))

        results = self.scheduler.process_batch(stocks, progress_callback=on_progress)

        self.assertEqual(len(results), 3)
        self.assertTrue(results["600519"]["available"])
        self.assertTrue(results["000001"]["available"])
        self.assertTrue(results["600036"]["available"])
        self.assertEqual(len(progress_calls), 3)
        self.assertEqual(progress_calls[-1], (3, 3))


if __name__ == "__main__":
    unittest.main()
