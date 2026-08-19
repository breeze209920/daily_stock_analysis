# -*- coding: utf-8 -*-
"""放量上攻分值下调模拟脚本测试（合成台账）。"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import text

from src.config import Config
from src.storage import DatabaseManager

_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _ROOT / "scripts" / "simulate_vol_up_weight.py"


class SimulateVolUpWeightTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "sim.db"
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        self.db = DatabaseManager.get_instance()
        with self.db.get_session() as s:
            s.execute(text("DROP TABLE IF EXISTS intraday_eval_samples"))
            s.execute(text("""
                CREATE TABLE intraday_eval_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code VARCHAR(16) NOT NULL,
                    record_date DATE NOT NULL,
                    horizon_bars INTEGER NOT NULL DEFAULT 5,
                    kline_interval VARCHAR(8) NOT NULL DEFAULT '1m',
                    ts INTEGER NOT NULL DEFAULT 0,
                    score FLOAT NOT NULL DEFAULT 50.0,
                    probability_up FLOAT NOT NULL DEFAULT 0.5,
                    bias VARCHAR(8) NOT NULL DEFAULT '中性',
                    action VARCHAR(16) NOT NULL DEFAULT 'hold',
                    future_return FLOAT,
                    hit INTEGER,
                    features TEXT NOT NULL DEFAULT '[]',
                    bar_date DATE,
                    regime VARCHAR(16),
                    regime_score FLOAT,
                    created_at DATETIME
                )
            """))
            rows = []
            # 放量上攻样本：score=72（买入档内），全部负收益 → 应被移出
            for i in range(30):
                rows.append({
                    "code": f"600{i:03d}", "record_date": date(2026, 7, 1),
                    "horizon_bars": 5, "kline_interval": "5m", "ts": i,
                    "score": 72.0, "probability_up": 0.7, "bias": "看多", "action": "buy",
                    "future_return": -0.4, "hit": 0,
                    "features": json.dumps(["放量上攻(量比2.2)(+10)"], ensure_ascii=False),
                    "bar_date": date(2026, 7, 1), "regime": "range", "regime_score": 0.0,
                    "created_at": datetime(2026, 7, 1, 10, 0),
                })
            # 普通样本：score=80（买入档内），全部正收益
            for i in range(20):
                rows.append({
                    "code": f"700{i:03d}", "record_date": date(2026, 7, 2),
                    "horizon_bars": 5, "kline_interval": "5m", "ts": i,
                    "score": 80.0, "probability_up": 0.6, "bias": "看多", "action": "buy",
                    "future_return": 0.5, "hit": 1,
                    "features": "[]", "bar_date": date(2026, 7, 2), "regime": "range",
                    "regime_score": 0.0, "created_at": datetime(2026, 7, 2, 10, 0),
                })
            s.execute(text("""
                INSERT INTO intraday_eval_samples
                (code, record_date, horizon_bars, kline_interval, ts, score, probability_up,
                 bias, action, future_return, hit, features, bar_date, regime, regime_score, created_at)
                VALUES (:code, :record_date, :horizon_bars, :kline_interval, :ts, :score,
                        :probability_up, :bias, :action, :future_return, :hit, :features,
                        :bar_date, :regime, :regime_score, :created_at)
            """), rows)
            s.commit()
        self._spec = importlib.util.spec_from_file_location("simulate_vol_up_weight", _SCRIPT)
        self.mod = importlib.util.module_from_spec(self._spec)
        assert self._spec and self._spec.loader
        self._spec.loader.exec_module(self.mod)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        self.tmp.cleanup()

    def test_moved_out_samples_are_negative_hit(self) -> None:
        samples = self.mod.load_samples(horizon=5)
        self.assertEqual(len(samples), 50)
        r = self.mod.build_report(samples, new_score=5.0)
        # 30 条负收益放量样本移出买入档，20 条正收益普通样本保留
        self.assertEqual(r["moved_out_of_buy_band"], 30)
        self.assertEqual(r["moved_out_hit"], 0.0)
        self.assertEqual(r["baseline"]["n"], 50)
        self.assertEqual(r["simulated"]["n"], 20)
        self.assertLess(r["moved_out_hit"], r["baseline"]["hit"])

    def test_render_md_contains_comparison(self) -> None:
        samples = self.mod.load_samples(horizon=5)
        md = self.mod.render_md(self.mod.build_report(samples, new_score=5.0))
        self.assertIn("改动前", md)
        self.assertIn("改动后（模拟）", md)


if __name__ == "__main__":
    unittest.main()
