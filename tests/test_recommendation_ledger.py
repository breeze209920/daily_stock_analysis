# -*- coding: utf-8 -*-
"""推荐-命中台账服务单元测试（RecommendationLedger）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src.config import Config
from src.services import recommendation_ledger as ledger
from src.storage import DatabaseManager, RecommendationRecord


def _daily(closes: list[float], start: date) -> pd.DataFrame:
    rows, prev = [], closes[0]
    for i, c in enumerate(closes):
        rows.append({
            "date": start + timedelta(days=i),
            "open": prev, "high": max(prev, c) * 1.002, "low": min(prev, c) * 0.998,
            "close": c, "volume": 1e6,
        })
        prev = c
    return pd.DataFrame(rows)


class RecommendationLedgerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "ledger_test.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        self.temp_dir.cleanup()

    def _insert_pending(self, code: str, record_date: date, price: float) -> None:
        with self.db.get_session() as session:
            session.add(RecommendationRecord(
                code=code, name="测试", record_date=record_date, direction="up",
                price=price, horizon_days=5, status="pending",
            ))
            session.commit()

    def test_persist_is_idempotent(self) -> None:
        result = {
            "stocks": [
                {"code": "600000", "name": "A", "current_price": 10.0,
                 "accuracy_rate": 0.7, "predicted_3d_up_prob": 0.7,
                 "predicted_5d_up_prob": 0.72, "is_top_pick": True},
                {"code": "000001", "name": "B", "current_price": 12.0,
                 "accuracy_rate": 0.6, "predicted_3d_up_prob": 0.6,
                 "predicted_5d_up_prob": 0.65, "is_top_pick": False},
            ]
        }
        n1 = ledger.persist_recommendations(result)
        n2 = ledger.persist_recommendations(result)
        self.assertEqual(n1, 2)
        self.assertEqual(n2, 0)
        with self.db.get_session() as session:
            total = len(session.query(RecommendationRecord).all())
        self.assertEqual(total, 2)

    def test_backfill_scores_hit_and_miss(self) -> None:
        record_date = date.today() - timedelta(days=20)
        self._insert_pending("600000", record_date, price=10.0)   # 后续上涨 → hit
        self._insert_pending("600001", record_date, price=10.0)   # 后续下跌 → miss

        def fake_daily(code: str, **_kwargs):
            if code == "600000":
                return _daily([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6], record_date - timedelta(days=1)), "mock"
            return _daily([10.0, 9.9, 9.8, 9.7, 9.6, 9.5, 9.4], record_date - timedelta(days=1)), "mock"

        with patch.object(ledger.DataFetcherManager, "get_daily_data", side_effect=fake_daily):
            stats = ledger.backfill_recommendation_outcomes()
        self.assertEqual(stats["evaluated"], 2)
        self.assertEqual(stats["hit_3d"], 1)
        self.assertEqual(stats["hit_5d"], 1)
        with self.db.get_session() as session:
            rows = {r.code: r for r in session.query(RecommendationRecord).all()}
        self.assertEqual(rows["600000"].status, "hit")
        self.assertEqual(rows["600000"].hit_5d, True)
        self.assertAlmostEqual(rows["600000"].actual_return_5d, 6.0, places=2)
        self.assertEqual(rows["600001"].status, "miss")
        self.assertEqual(rows["600001"].hit_5d, False)

    def test_summary_counts(self) -> None:
        record_date = date.today() - timedelta(days=20)
        self._insert_pending("600000", record_date, price=10.0)
        with patch.object(ledger.DataFetcherManager, "get_daily_data",
                          return_value=(_daily([10.0, 10.2, 10.4, 10.6, 10.8, 11.0, 11.2],
                                               record_date - timedelta(days=1)), "mock")):
            ledger.backfill_recommendation_outcomes()
        summary = ledger.recommendation_summary()
        self.assertEqual(summary["evaluated"], 1)
        self.assertEqual(summary["hit_rate_5d"], 1.0)
        self.assertGreater(summary["avg_return_5d"], 0)


if __name__ == "__main__":
    unittest.main()
