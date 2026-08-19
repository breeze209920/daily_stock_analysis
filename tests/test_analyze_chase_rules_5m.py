# -*- coding: utf-8 -*-
"""5m 追涨类规则验证脚本测试（合成台账回放）。"""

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
_SCRIPT = _ROOT / "scripts" / "analyze_chase_rules_5m.py"


class ChaseRules5mTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "chase_test.db"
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
            for i in range(100):  # 追涨类：多为负收益
                rows.append({
                    "code": f"600{i:03d}", "record_date": date(2026, 7, 1),
                    "horizon_bars": 5, "kline_interval": "5m", "ts": i,
                    "score": 70.0, "probability_up": 0.6, "bias": "看多", "action": "buy",
                    "future_return": -0.3 if i % 3 else 0.2, "hit": 1 if i % 3 else 0,
                    "features": json.dumps(["放量上攻(量比2.5)(+10)", "RSI超买(75)(-8)"], ensure_ascii=False),
                    "bar_date": date(2026, 7, 1), "regime": "range", "regime_score": 0.0,
                    "created_at": datetime(2026, 7, 1, 10, 0),
                })
            for i in range(100):  # 其余样本：正负均衡
                rows.append({
                    "code": f"700{i:03d}", "record_date": date(2026, 7, 2),
                    "horizon_bars": 5, "kline_interval": "5m", "ts": i,
                    "score": 50.0, "probability_up": 0.5, "bias": "中性", "action": "hold",
                    "future_return": 0.1 if i % 2 else -0.1, "hit": 1 if i % 2 else 0,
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
        self._spec = importlib.util.spec_from_file_location("analyze_chase_rules_5m", _SCRIPT)
        self.mod = importlib.util.module_from_spec(self._spec)
        assert self._spec and self._spec.loader
        self._spec.loader.exec_module(self.mod)

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("DATABASE_PATH", None)
        self.tmp.cleanup()

    def test_chase_group_negative_gain(self) -> None:
        samples = self.mod.load_samples(horizon=5)
        self.assertEqual(len(samples), 200)
        report = self.mod.build_report(samples, horizon=5)
        chase = report["groups"]["追涨类（chase）"]
        self.assertEqual(chase["n"], 100)
        # 追涨类 1/3 正收益 → 命中率 33%，低于基线（含其余样本的正负均衡）
        self.assertLess(chase["gain_pp"], -5.0)
        self.assertLess(chase["hit"], report["base_hit"])

    def test_risk_off_group_present(self) -> None:
        samples = self.mod.load_samples(horizon=5)
        report = self.mod.build_report(samples, horizon=5)
        self.assertIn("风险类（risk-off）", report["groups"])

    def test_render_md_contains_headers(self) -> None:
        samples = self.mod.load_samples(horizon=5)
        md = self.mod.render_md(self.mod.build_report(samples, horizon=5))
        self.assertIn("追涨类", md)
        self.assertIn("基线命中率", md)


if __name__ == "__main__":
    unittest.main()
