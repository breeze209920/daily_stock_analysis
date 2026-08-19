# -*- coding: utf-8 -*-
"""执行信号复盘脚本单元测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd

from src.config import Config
from src.services.intraday_execution_service import _cn_now
from src.storage import DatabaseManager, IntradayExecutionSignalRecord

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "intraday_signal_review.py"
_SPEC = importlib.util.spec_from_file_location("intraday_signal_review", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_REVIEW = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_REVIEW)


def _bars(closes, start_minute=0, base=date(2026, 8, 14)):
    rows, prev = [], closes[0]
    for i, c in enumerate(closes):
        rows.append({
            "date": datetime.combine(base, time(10, 0)) + timedelta(minutes=start_minute + i),
            "open": prev, "high": max(prev, c) * 1.0002, "low": min(prev, c) * 0.9998,
            "close": c, "volume": 1.0,
        })
        prev = c
    return pd.DataFrame(rows)


class IntradaySignalReviewTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "review.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        self.tmp.cleanup()

    def _add_signal(self, code="600519", name="贵州茅台", signal_type="entry_buy",
                    action="buy", created_at=None, trade_date=None):
        with self.db.get_session() as session:
            session.add(IntradayExecutionSignalRecord(
                code=code, name=name, market="cn", signal_type=signal_type,
                action=action, score=80.0, current_price=10.0,
                trade_date=trade_date or _cn_now().date(),
                created_at=created_at or datetime.combine(_cn_now().date(), datetime.min.time()).replace(hour=10, minute=2)))
            session.commit()

    def test_evaluate_signal_entry_hit_and_exit_hit(self) -> None:
        rising = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7])
        entry = {"code": "600519", "name": "贵州茅台", "signal_type": "entry_buy",
                 "action": "buy", "created_at": datetime(2026, 8, 14, 10, 2)}
        ev = _REVIEW.evaluate_signal(entry, rising, (1, 5))
        self.assertEqual(ev["trigger_idx"], 2)
        self.assertEqual(ev["horizons"]["1"]["hit"], True)
        self.assertGreater(ev["horizons"]["1"]["fwd_ret"], 0)
        self.assertEqual(ev["horizons"]["5"]["hit"], True)

        falling = _bars([10.0, 9.9, 9.8, 9.7, 9.6, 9.5])
        exit_sig = {"code": "600519", "name": "贵州茅台", "signal_type": "exit_stop",
                    "action": "sell", "created_at": datetime(2026, 8, 14, 10, 2)}
        ev2 = _REVIEW.evaluate_signal(exit_sig, falling, (1, 5))
        self.assertEqual(ev2["horizons"]["1"]["hit"], True)

    def test_evaluate_signal_neutral_type_has_no_direction(self) -> None:
        rising = _bars([10.0, 10.1, 10.2])
        hold = {"code": "600519", "signal_type": "hold", "action": "hold",
                "created_at": datetime(2026, 8, 14, 10, 1)}
        ev = _REVIEW.evaluate_signal(hold, rising, (1,))
        self.assertIsNone(ev["horizons"]["1"]["hit"])

    def test_build_review_aggregates_hit_rate(self) -> None:
        signals = [
            {"code": "600519", "name": "A", "signal_type": "entry_buy", "action": "buy",
             "created_at": datetime(2026, 8, 14, 10, 2)},
            {"code": "600519", "name": "A", "signal_type": "entry_buy", "action": "buy",
             "created_at": datetime(2026, 8, 14, 10, 3)},
        ]
        rising = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5])
        review = _REVIEW.build_review(signals, lambda code, days: rising)
        bucket = review["by_type"]["entry_buy|buy"]
        self.assertEqual(bucket["count"], 2)
        self.assertEqual(bucket["horizons"]["1"]["directional"], 2)
        self.assertEqual(bucket["horizons"]["1"]["hits"], 2)
        self.assertEqual(review["totals"]["1"]["hits"], 2)
        text = _REVIEW.render_review(review)
        self.assertIn("h1", text)
        self.assertIn("100.0%", text)

    def test_build_review_by_date_trend(self) -> None:
        """跨日信号 → by_date 按日聚合，走势表渲染。"""
        df1 = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7],
                    base=date(2026, 8, 13))
        df2 = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7],
                    base=date(2026, 8, 14))
        combined = pd.concat([df1, df2], ignore_index=True)
        signals = [
            {"code": "600519", "signal_type": "entry_buy", "action": "buy",
             "created_at": datetime(2026, 8, 13, 10, 2), "trade_date": date(2026, 8, 13)},
            {"code": "600519", "signal_type": "entry_buy", "action": "buy",
             "created_at": datetime(2026, 8, 14, 10, 2), "trade_date": date(2026, 8, 14)},
        ]
        review = _REVIEW.build_review(signals, lambda code, days: combined)
        self.assertEqual(review["evaluated"], 2)
        self.assertIn("2026-08-13", review["by_date"])
        self.assertIn("2026-08-14", review["by_date"])
        self.assertEqual(review["by_date"]["2026-08-13"]["1"]["hits"], 1)
        self.assertEqual(review["totals"]["1"]["hits"], 2)
        text = _REVIEW.render_review(review)
        self.assertIn("命中率走势（按日）", text)
        self.assertIn("2026-08-13", text)

    def test_main_writes_json_with_temp_db(self) -> None:
        # 用「今天」而非硬编码日期：load_signals 的窗口为今日±2 日历日，
        # 硬编码 08-14 在周一（窗口起点=周六）会被过滤导致 0 信号（日期依赖失败）。
        today = _cn_now().date()
        self._add_signal(created_at=datetime.combine(today, time(10, 2)),
                         trade_date=today)
        rising = _bars([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7], base=today)
        out_json = Path(self.tmp.name) / "review.json"
        code = _REVIEW.main(["--json", str(out_json)], df_provider=lambda c, d: rising)
        self.assertEqual(code, 0)
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["review"]["evaluated"], 1)
        self.assertEqual(data["review"]["totals"]["1"]["hits"], 1)


if __name__ == "__main__":
    unittest.main()
