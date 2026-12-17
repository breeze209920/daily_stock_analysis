# -*- coding: utf-8 -*-
"""S0/S1 身份主轴测试：决策信号 ↔ 统一预测契约的桥接与落库。

覆盖：
- prediction_id 的确定性/字段敏感性与顺序无关性；
- envelope_from_signal 对 row / dict 的映射、方向判定与 abstain；
- 服务端落库自动生成 prediction_id、显式覆盖优先、刷新不改身份；
- 存量（无该列）库启动迁移幂等补列、旧行保持 NULL（向后兼容）。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, text

from src.config import Config
from src.services.decision_signal_service import DecisionSignalService
from src.services.predictors import (
    envelope_from_signal,
    prediction_id_for_signal,
)
from src.storage import DatabaseManager


@pytest.fixture()
def isolated_db(tmp_path):
    old = os.environ.get("DATABASE_PATH")
    os.environ["DATABASE_PATH"] = str(tmp_path / "pid_bridge.db")
    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()
    try:
        yield db
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        if old is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old


def _identity(**overrides):
    base = {
        "source_type": "analysis",
        "market": "cn",
        "stock_code": "SH600519",
        "action": "buy",
        "horizon": "3d",
        "market_phase": "intraday",
        "source_report_id": 101,
        "trace_id": "trace-101",
    }
    base.update(overrides)
    return base


def test_prediction_id_is_deterministic_and_order_independent():
    a = prediction_id_for_signal(_identity())
    b = prediction_id_for_signal(dict(reversed(list(_identity().items()))))
    assert a == b
    assert len(a) == 24


def test_prediction_id_ignores_mutable_fields():
    baseline = prediction_id_for_signal(_identity())
    with_mutable = prediction_id_for_signal(
        _identity(confidence=0.99, score=88, status="closed")
    )
    assert with_mutable == baseline


def test_prediction_id_changes_with_identity():
    baseline = prediction_id_for_signal(_identity())
    assert prediction_id_for_signal(_identity(action="sell")) != baseline
    assert prediction_id_for_signal(_identity(horizon="5d")) != baseline


def test_envelope_from_dict_maps_direction_and_abstain():
    env = envelope_from_signal(
        {
            **_identity(),
            "prediction_id": "abc123",
            "confidence": 0.72,
            "score": 80,
            "target_price": 1800.0,
        }
    )
    assert env.prediction_id == "abc123"
    assert env.code == "SH600519"
    assert env.direction == "up"
    assert env.abstain is False
    assert env.confidence == pytest.approx(0.72)
    assert env.values["score"] == 80
    assert env.values["target_price"] == 1800.0
    assert env.evidence["trace_id"] == "trace-101"


def test_envelope_from_signal_bearish_and_neutral():
    bear = envelope_from_signal(_identity(action="sell"))
    assert bear.direction == "down"
    assert bear.abstain is False
    neutral = envelope_from_signal(_identity(action="watch"))
    assert neutral.direction is None
    assert neutral.abstain is True


def test_envelope_from_orm_like_row():
    row = SimpleNamespace(**_identity(), prediction_id="rowpid", confidence=0.5)
    env = envelope_from_signal(row)
    assert env.prediction_id == "rowpid"
    assert env.code == "SH600519"
    assert env.direction == "up"


def _payload(**overrides):
    base = {
        "stock_code": "SH600519",
        "stock_name": "贵州茅台",
        "market": "cn",
        "source_type": "analysis",
        "source_report_id": 101,
        "trace_id": "trace-101",
        "market_phase": "intraday",
        "trigger_source": "api",
        "action": "buy",
        "confidence": 0.7,
        "score": 80,
        "horizon": "3d",
        "plan_quality": "complete",
    }
    base.update(overrides)
    return base


def test_service_auto_derives_prediction_id(isolated_db):
    service = DecisionSignalService()
    result = service.create_signal(_payload())
    item = result["item"]
    assert item["prediction_id"]
    assert len(item["prediction_id"]) == 24
    # 派生基于规范化后的身份字段（service 会把 SH600519 → 600519）。
    expected = prediction_id_for_signal(
        {
            "source_type": "analysis",
            "market": "cn",
            "stock_code": item["stock_code"],
            "action": "buy",
            "horizon": "3d",
            "market_phase": "intraday",
            "source_report_id": 101,
            "trace_id": "trace-101",
        }
    )
    assert item["prediction_id"] == expected


def test_service_explicit_prediction_id_wins(isolated_db):
    service = DecisionSignalService()
    result = service.create_signal(_payload(prediction_id="  explicit-pid  "))
    assert result["item"]["prediction_id"] == "explicit-pid"


def test_service_prediction_id_survives_serialization_and_is_immutable(isolated_db):
    service = DecisionSignalService()
    first = service.create_signal(_payload(status="expired", expires_at="2020-01-01T00:00:00"))
    pid = first["item"]["prediction_id"]
    # 过期信号以 active + 未来过期时间刷新时，prediction_id 不应被改写。
    refreshed = service.create_signal(
        _payload(status="active", expires_at="2099-01-01T00:00:00")
    )
    assert refreshed["item"]["prediction_id"] == pid


def test_migration_backfills_prediction_id_column_on_legacy_table(tmp_path):
    """旧库（无 prediction_id 列）在初始化时幂等补列，旧行保持 NULL。"""
    old = os.environ.get("DATABASE_PATH")
    db_path = tmp_path / "legacy.db"
    os.environ["DATABASE_PATH"] = str(db_path)
    Config.reset_instance()
    DatabaseManager.reset_instance()
    try:
        # 先建一个不带 prediction_id 的旧表（最小列集合，满足 NOT NULL 约束）。
        import sqlite3

        con = sqlite3.connect(str(db_path))
        con.execute(
            """
            CREATE TABLE decision_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stock_code VARCHAR(16) NOT NULL,
                market VARCHAR(8) NOT NULL,
                source_type VARCHAR(32) NOT NULL,
                trigger_source VARCHAR(64) NOT NULL,
                action VARCHAR(16) NOT NULL,
                plan_quality VARCHAR(16) NOT NULL DEFAULT 'unknown',
                status VARCHAR(16) NOT NULL DEFAULT 'active',
                created_at DATETIME,
                updated_at DATETIME
            )
            """
        )
        con.execute(
            "INSERT INTO decision_signals "
            "(stock_code, market, source_type, trigger_source, action) "
            "VALUES ('600519', 'cn', 'analysis', 'api', 'buy')"
        )
        con.commit()
        con.close()

        # 初始化 DatabaseManager 应触发 create_all + 补列迁移。
        DatabaseManager.get_instance()
        db = DatabaseManager.get_instance()
        cols = {c["name"] for c in inspect(db._engine).get_columns("decision_signals")}
        assert "prediction_id" in cols
        with db._engine.begin() as conn:
            old_value = conn.execute(
                text("SELECT prediction_id FROM decision_signals LIMIT 1")
            ).scalar()
        assert old_value is None  # 存量行向后兼容
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        if old is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old
