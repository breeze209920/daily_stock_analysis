# -*- coding: utf-8 -*-
"""滚动窗口权重校准 API 契约测试（GET /trend-eval/weight-calibration）。"""

import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

import src.auth as auth
from api.app import create_app
from src.config import Config
from src.services.pre_market_service import today_cn
from src.storage import DatabaseManager, TrendEvalRecord


def _reset_auth_globals() -> None:
    auth._auth_enabled = None
    auth._session_secret = None
    auth._password_hash_salt = None
    auth._password_hash_stored = None
    auth._rate_limit = {}


@pytest.fixture()
def client_and_db(tmp_path):
    old_env_file = os.environ.get("ENV_FILE")
    old_database_path = os.environ.get("DATABASE_PATH")
    env_path = tmp_path / ".env"
    db_path = tmp_path / "weight_calibration_api.db"
    static_dir = tmp_path / "empty-static"
    static_dir.mkdir()
    env_path.write_text(
        "\n".join([
            "STOCK_LIST=600519",
            "GEMINI_API_KEY=test",
            "ADMIN_AUTH_ENABLED=false",
            f"DATABASE_PATH={db_path}",
        ]) + "\n",
        encoding="utf-8",
    )
    os.environ["ENV_FILE"] = str(env_path)
    os.environ["DATABASE_PATH"] = str(db_path)
    _reset_auth_globals()
    Config.reset_instance()
    DatabaseManager.reset_instance()
    app = create_app(static_dir=Path(static_dir))
    client = TestClient(app)
    db = DatabaseManager.get_instance()
    try:
        yield client, db
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        _reset_auth_globals()
        if old_env_file is None:
            os.environ.pop("ENV_FILE", None)
        else:
            os.environ["ENV_FILE"] = old_env_file
        if old_database_path is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old_database_path


def _seed_row(db, record_date, subs):
    rec = TrendEvalRecord(
        code="A",
        record_date=record_date,
        bars=1,
        evaluations=1,
        hit_rate_1d=None,
        avg_return_1d=None,
        payload=json.dumps({
            "score_buckets": [],
            "horizons": {"1": {"directional": 1000, "hit": 550},
                         "5": {"directional": 1000, "hit": 520}},
            "sub_signals": subs,
        }, ensure_ascii=False),
    )
    with db.get_session() as session:
        session.add(rec)
        session.commit()


def _sub(key, rate_1d, rate_5d):
    return {key: {"samples": 200, "directional": 100,
                  "hit_rate_1d": rate_1d, "hit_rate_5d": rate_5d, "avg_return_5d": 0.1}}


def test_weight_calibration_api_empty(client_and_db):
    client, _ = client_and_db
    resp = client.get("/api/v1/trend-eval/weight-calibration")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["baseline_1d"] is None
    assert body["data"]["short_term"] == {}
    assert "暂无台账样本" in body["data"]["weight_proposal"][0]


def test_weight_calibration_api_seeded(client_and_db):
    client, db = client_and_db
    _seed_row(db, today_cn(), {
        **_sub("candle_bias:看涨", 80.0, 60.0),
        **_sub("candle_bias:看跌", 55.0, 50.0),
        **_sub("weekly:up", 60.0, 55.0),
        **_sub("weekly:down", 60.0, 55.0),
    })
    resp = client.get("/api/v1/trend-eval/weight-calibration?window_days=30")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["baseline_1d"] == 55.0
    assert data["short_term"]["candle_bias"]["proposed_delta"] == 2
    assert data["short_term"]["weekly"]["proposed_delta"] == 1
    assert data["window_days"] == 30
