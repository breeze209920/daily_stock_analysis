# -*- coding: utf-8 -*-
"""Tracked prediction screening_tag 持久化与旧库迁移测试。"""

import os
import tempfile
import unittest
from pathlib import Path

from src.config import Config
from src.storage import DatabaseManager, TrackedPrediction


class TrackedPredictionTagTestCase(unittest.TestCase):
    """screening_tag 列：新库建列、旧库 ALTER 迁移、读写回显。"""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.env_path = Path(self.temp_dir.name) / ".env"
        self.db_path = Path(self.temp_dir.name) / "tracked_test.db"
        self.env_path.write_text(
            "\n".join(
                [
                    "STOCK_LIST=600519",
                    "GEMINI_API_KEY=test",
                    "ADMIN_AUTH_ENABLED=false",
                    f"DATABASE_PATH={self.db_path}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        os.environ["ENV_FILE"] = str(self.env_path)
        os.environ["DATABASE_PATH"] = str(self.db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        os.environ.pop("ENV_FILE", None)
        os.environ.pop("DATABASE_PATH", None)
        try:
            self.temp_dir.cleanup()
        except PermissionError:
            # Windows may retain a short-lived SQLite handle after engine disposal.
            pass

    def test_add_tracked_prediction_persists_tag(self):
        db = DatabaseManager.get_instance()
        record = db.add_tracked_prediction(
            code="600519",
            name="贵州茅台",
            prediction_price=1500.0,
            prediction_score=85.0,
            short_term_prediction="看涨",
            mid_term_prediction="看涨",
            reason="妖股方向龙头",
            screening_tag="妖股",
            payload={"version": 1, "horizon_forecasts": {"3d": {"pred_close": 12.3}}},
        )
        assert record.screening_tag == "妖股"
        payload = db.get_tracked_predictions(limit=10)
        assert len(payload) == 1
        assert payload[0]["screening_tag"] == "妖股"
        assert payload[0]["code"] == "600519"
        assert payload[0]["payload"]["horizon_forecasts"]["3d"]["pred_close"] == 12.3

    def test_legacy_db_gets_column_migrated(self):
        # 预置旧版表结构（无 screening_tag 列），再初始化 DatabaseManager
        import sqlite3
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE tracked_predictions (
                    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                    code VARCHAR(10) NOT NULL,
                    name VARCHAR(50),
                    prediction_date DATETIME NOT NULL,
                    prediction_price FLOAT NOT NULL,
                    prediction_score FLOAT,
                    short_term_prediction VARCHAR(255),
                    mid_term_prediction VARCHAR(255),
                    reason TEXT,
                    is_verified BOOLEAN,
                    verification_date DATETIME,
                    verification_price FLOAT,
                    hit_status VARCHAR(20),
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        db = DatabaseManager.get_instance()
        with db.get_session():
            columns = [c["name"] for c in __import__("sqlalchemy").inspect(db._engine).get_columns(TrackedPrediction.__tablename__)]
        assert "screening_tag" in columns
        assert "payload" in columns
        record = db.add_tracked_prediction(
            code="000001",
            name="平安银行",
            prediction_price=11.0,
            prediction_score=70.0,
            short_term_prediction="震荡",
            mid_term_prediction="看涨",
            reason="稳步上涨",
            screening_tag="稳步上涨",
        )
        assert record.screening_tag == "稳步上涨"
        assert db.get_tracked_predictions(limit=10)[0]["screening_tag"] == "稳步上涨"
