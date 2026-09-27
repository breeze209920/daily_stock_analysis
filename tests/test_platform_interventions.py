# -*- coding: utf-8 -*-
"""P4 回归测试：订单来源标记、人工干预记录与自动/人工对比。

覆盖：

- ``create_intent`` 的 ``source`` 标记与 ``metadata`` 落库（此前 metadata 形参被丢弃）；
- 策略挂单期间的人工下单会留下 ``strategy.manual_override`` 事件；
- ``intervention_report`` 按来源拆分下单/成交/成交额/已实现盈亏；
- 存量库自动补列（``create_all`` 不会给已存在的表加列）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import select, text

from api.v1.endpoints.platform_strategies import router as strategies_router
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import OrderIntentRecord, StrategyEventRecord
from src.stock_platform.orders import OrderPlatformError, OrderService
from src.stock_platform.performance import StrategyPerformanceService
from src.stock_platform.users import PlatformUserService
from src.stock_platform.worker import StockTradingWorker


@pytest.fixture()
def platform_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StockPlatformDatabase:
    database_path = tmp_path / "stock_platform.db"
    monkeypatch.setenv("STOCK_PLATFORM_DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    monkeypatch.setenv(
        "STOCK_PLATFORM_SESSION_SECRET",
        "test-session-secret-0123456789abcdef",
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_CREDENTIAL_KEY",
        "test-credential-secret-0123456789abcdef",
    )
    StockPlatformDatabase.reset_instance()
    database = StockPlatformDatabase.get_instance()
    try:
        yield database
    finally:
        StockPlatformDatabase.reset_instance()


def _bootstrap(db: StockPlatformDatabase):
    return PlatformUserService(db).bootstrap(username="trader", password="password123")


def _create_strategy(db: StockPlatformDatabase, actor, *, initial_capital: float = 100_000):
    return StrategyCommandService(db).create_strategy(
        owner_id=int(actor.id),
        name="AAPL paper trend",
        market="us",
        symbol="AAPL",
        initial_capital=initial_capital,
    )


def _start_strategy(db: StockPlatformDatabase, actor, strategy, *, worker_id: str = "worker-a"):
    commands = StrategyCommandService(db)
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code="def evaluate(ctx):\n    return {'action': 'hold'}\n",
    )
    commands.enqueue_command(
        actor=actor,
        strategy_id=int(strategy.id),
        command_type="start",
        idempotency_key=f"start-{worker_id}-0001",
    )
    StockTradingWorker(worker_id=worker_id, database=db).run_once()


def test_order_source_and_metadata_are_persisted(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    orders = OrderService(platform_db)

    manual = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=1,
        idempotency_key="source-manual-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    assert manual.source == "manual"
    assert manual.metadata_json == "{}"

    auto = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=1,
        idempotency_key="source-strategy-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
        source="strategy",
        metadata={"reason": "entry", "bar_time": 1772409600, "target_percent": 1.0},
    )
    assert auto.source == "strategy"
    assert "entry" in auto.metadata_json

    with platform_db.session() as session:
        rows = list(
            session.scalars(
                select(OrderIntentRecord).order_by(OrderIntentRecord.id.asc())
            ).all()
        )
    assert [row.source for row in rows] == ["manual", "strategy"]

    with pytest.raises(OrderPlatformError) as excinfo:
        orders.create_intent(
            actor=actor,
            market="us",
            symbol="AAPL",
            side="buy",
            quantity=1,
            idempotency_key="source-invalid-0001",
            strategy_id=int(strategy.id),
            reference_price=100,
            source="robot",
        )
    assert excinfo.value.code == "invalid_source"


def test_manual_order_records_intervention_event(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    _start_strategy(platform_db, actor, strategy)

    OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=3,
        idempotency_key="intervention-manual-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )

    with platform_db.session() as session:
        events = list(
            session.scalars(
                select(StrategyEventRecord).where(
                    StrategyEventRecord.event_type == "strategy.manual_override"
                )
            ).all()
        )
    assert len(events) == 1
    assert "人工介入下单" in events[0].message
    assert '"strategy_running": true' in events[0].payload_json


def test_intervention_report_splits_auto_and_manual(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    _start_strategy(platform_db, actor, strategy)
    orders = OrderService(platform_db)

    # 自动：策略来源买 2 股 @100 并成交
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="report-auto-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
        source="strategy",
        metadata={"reason": "entry", "bar_time": 1772409600},
    )
    StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()

    # 人工：干预卖出 1 股 @110 并成交
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="sell",
        quantity=1,
        idempotency_key="report-manual-0001",
        strategy_id=int(strategy.id),
        reference_price=110,
    )
    StockTradingWorker(worker_id="worker-b", database=platform_db).run_once()

    report = StrategyPerformanceService(platform_db).intervention_report(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert report["auto"]["order_count"] == 1
    assert report["auto"]["filled_count"] == 1
    assert report["auto"]["notional"] == 200.0
    assert report["auto"]["realized_pnl"] == 0.0

    assert report["manual"]["order_count"] == 1
    assert report["manual"]["filled_count"] == 1
    assert report["manual"]["notional"] == 110.0
    # (110 - 100) * 1 - 手续费 0.011 = 9.989
    assert report["manual"]["realized_pnl"] == pytest.approx(9.989, abs=1e-3)

    assert [item["side"] for item in report["items"]] == ["sell"]
    assert report["items"][0]["symbol"] == "AAPL"
    assert report["items"][0]["status"] == "filled"


def test_intervention_http_endpoint_is_scoped_to_the_owner(
    platform_db: StockPlatformDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=1,
        idempotency_key="intervention-http-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: actor)
    app = FastAPI()
    app.include_router(strategies_router, prefix="/api/v1/platform/strategies")
    client = TestClient(app)
    url = f"/api/v1/platform/strategies/{int(strategy.id)}/interventions"

    response = client.get(url)
    assert response.status_code == 200
    body = response.json()
    assert body["manual"]["order_count"] == 1
    assert body["auto"]["order_count"] == 0
    assert body["items"][0]["symbol"] == "AAPL"

    other = PlatformUserService(platform_db).create_user(
        actor=actor,
        username="other",
        password="password123",
        role="viewer",
    )
    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: other)
    assert client.get(url).status_code == 404

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: None)
    assert client.get(url).status_code == 401


def test_legacy_order_table_is_upgraded_in_place(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P4 之前的存量库没有 source / metadata_json 列，启动时应自动补齐。"""
    database_path = tmp_path / "legacy_platform.db"
    monkeypatch.setenv("STOCK_PLATFORM_DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE sp_order_intents ("
            "id INTEGER PRIMARY KEY, status VARCHAR(24) NOT NULL DEFAULT 'pending')"
        )

    StockPlatformDatabase.reset_instance()
    database = StockPlatformDatabase.get_instance()
    try:
        with database.session() as session:
            columns = {
                str(row[1])
                for row in session.execute(text("PRAGMA table_info(sp_order_intents)")).all()
            }
        assert {"source", "metadata_json"} <= columns
    finally:
        StockPlatformDatabase.reset_instance()
