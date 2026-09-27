# -*- coding: utf-8 -*-
"""策略资金账本回归测试：初始资金入账、购买力校验、冻结/释放与成交结算。

覆盖 ``src/stock_platform/cash.py`` 的全链路：

创建策略 → 账户入账 → 买入冻结 → 资金不足被拦 → 成交结算退回多冻结 → 撤单解冻 → 卖出回款，
并在每一步校验不变式 ``sum(ledger.amount) == account.cash_available``。
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import delete

from src.core.trading_costs import COMMISSION_RATE
from src.stock_platform.cash import (
    FEE_BUFFER_RATE,
    CashService,
    estimate_buy_cost,
    order_frozen_amount,
    to_money,
)
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import StrategyAccountRecord, StrategyCashLedgerRecord
from src.stock_platform.orders import OrderPlatformError, OrderService
from src.stock_platform.users import PlatformUserService
from src.stock_platform.worker import StockTradingWorker

# 单笔买入 2 股 @ 100：名义 200 + 最低佣金 5 + 滑点缓冲 0.26 = 205.26
BUY_2_AT_100_RESERVE = 205.26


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


def _bootstrap_trader(db: StockPlatformDatabase):
    return PlatformUserService(db).bootstrap(username="trader", password="password123")


def _create_strategy(db: StockPlatformDatabase, actor, *, initial_capital: float):
    return StrategyCommandService(db).create_strategy(
        owner_id=int(actor.id),
        name="AAPL paper trend",
        market="us",
        symbol="AAPL",
        initial_capital=initial_capital,
    )


def test_estimate_buy_cost_applies_minimum_commission() -> None:
    # 小额买入：佣金不足最低佣金时按 5 元计，滑点缓冲按名义金额计
    assert estimate_buy_cost(100, 2) == to_money("205.26")
    # 大额买入：佣金按万分之三计，不再受最低佣金约束
    notional = Decimal("1000000")
    commission = to_money(notional * Decimal(str(COMMISSION_RATE)))
    buffer = to_money(notional * FEE_BUFFER_RATE)
    assert estimate_buy_cost(1000, 1000) == to_money(notional + commission + buffer)


def test_strategy_creation_seeds_cash_account_with_initial_ledger(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=50_000)

    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["initial_capital"] == 50_000.0
    assert account["cash_available"] == 50_000.0
    assert account["cash_frozen"] == 0.0
    assert account["total_cash"] == 50_000.0

    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert len(ledger) == 1
    assert ledger[0]["event_type"] == "initial"
    assert ledger[0]["amount"] == 50_000.0
    assert ledger[0]["cash_after"] == 50_000.0
    assert ledger[0]["order_intent_id"] is None

    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_buy_intent_freezes_cash(platform_db: StockPlatformDatabase) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=10_000)

    order = OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-freeze-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )

    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["cash_frozen"] == BUY_2_AT_100_RESERVE
    assert account["cash_available"] == float(to_money(10_000 - BUY_2_AT_100_RESERVE))

    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["event_type"] for row in ledger] == ["freeze", "initial"]
    freeze = ledger[0]
    assert freeze["amount"] == -BUY_2_AT_100_RESERVE
    assert freeze["order_intent_id"] == int(order.id)
    assert freeze["frozen_after"] == BUY_2_AT_100_RESERVE

    with platform_db.session() as session:
        assert order_frozen_amount(session, int(order.id)) == to_money(BUY_2_AT_100_RESERVE)
    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_buy_intent_rejects_when_cash_is_insufficient(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=100)

    with pytest.raises(OrderPlatformError) as excinfo:
        OrderService(platform_db).create_intent(
            actor=actor,
            market="us",
            symbol="AAPL",
            side="buy",
            quantity=2,
            idempotency_key="buy-insufficient-0001",
            strategy_id=int(strategy.id),
            reference_price=100,
        )
    assert excinfo.value.code == "insufficient_funds"
    assert excinfo.value.status_code == 409

    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    # 下单事务整体回滚：账户未变、未留下冻结流水
    assert account["cash_available"] == 100.0
    assert account["cash_frozen"] == 0.0
    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["event_type"] for row in ledger] == ["initial"]


def test_fill_settles_cash_and_returns_over_reserved_amount(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=10_000)

    order = OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-fill-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    result = StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()
    assert result["orders"] == 1

    # 纸面撮合：成交价 100、费用按 1bp = 0.02，故实扣 200.02；多冻结的 5.24 退回
    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["cash_frozen"] == 0.0
    assert account["cash_available"] == 9_799.98

    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["event_type"] for row in ledger] == ["buy", "freeze", "initial"]
    assert ledger[0]["amount"] == 5.24
    assert ledger[0]["order_intent_id"] == int(order.id)
    assert ledger[0]["cash_after"] == 9_799.98

    with platform_db.session() as session:
        assert order_frozen_amount(session, int(order.id)) == to_money(0)
    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_cancelled_order_releases_frozen_cash(platform_db: StockPlatformDatabase) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=10_000)

    orders = OrderService(platform_db)
    order = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-cancel-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    assert orders.cancel_order(actor=actor, order_id=int(order.id)) is True

    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["cash_available"] == 10_000.0
    assert account["cash_frozen"] == 0.0

    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["event_type"] for row in ledger] == ["unfreeze", "freeze", "initial"]
    assert ledger[0]["amount"] == BUY_2_AT_100_RESERVE
    assert ledger[0]["order_intent_id"] == int(order.id)
    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_sell_fill_credits_cash(platform_db: StockPlatformDatabase) -> None:
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=10_000)

    orders = OrderService(platform_db)
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-then-sell-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    assert StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()["orders"] == 1

    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="sell",
        quantity=2,
        idempotency_key="sell-then-sell-0001",
        strategy_id=int(strategy.id),
        reference_price=110,
    )
    assert StockTradingWorker(worker_id="worker-b", database=platform_db).run_once()["orders"] == 1

    # 卖出成交额 220 - 费用 0.022 → 入账 219.98；卖出不占用资金冻结
    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["cash_available"] == 10_019.96
    assert account["cash_frozen"] == 0.0

    ledger = service.list_ledger(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["event_type"] for row in ledger] == ["sell", "buy", "freeze", "initial"]
    assert ledger[0]["amount"] == 219.98
    assert ledger[0]["cash_after"] == 10_019.96
    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_legacy_strategy_account_is_lazily_created(
    platform_db: StockPlatformDatabase,
) -> None:
    """历史策略（无账户）在首次读取时按 initial_capital 懒创建，不会报错。"""
    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=20_000)

    # 模拟 P1 上线前创建的历史策略：清掉资金账户与流水
    with platform_db.transaction(immediate=True) as session:
        session.execute(
            delete(StrategyCashLedgerRecord).where(
                StrategyCashLedgerRecord.strategy_id == int(strategy.id)
            )
        )
        session.execute(
            delete(StrategyAccountRecord).where(
                StrategyAccountRecord.strategy_id == int(strategy.id)
            )
        )

    service = CashService(platform_db)
    account = service.get_account(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert account["initial_capital"] == 20_000.0
    assert account["cash_available"] == 20_000.0
    assert service.verify_invariant(strategy_id=int(strategy.id))["consistent"] is True


def test_strategy_cash_http_endpoints(
    platform_db: StockPlatformDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.v1.endpoints.platform_strategies import router as strategies_router

    actor = _bootstrap_trader(platform_db)
    strategy = _create_strategy(platform_db, actor, initial_capital=10_000)
    OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-http-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: actor)
    app = FastAPI()
    app.include_router(strategies_router, prefix="/api/v1/platform/strategies")
    client = TestClient(app)

    account = client.get(f"/api/v1/platform/strategies/{int(strategy.id)}/account")
    assert account.status_code == 200
    body = account.json()
    assert body["initial_capital"] == 10_000.0
    assert body["cash_available"] == float(to_money(10_000 - BUY_2_AT_100_RESERVE))
    assert body["cash_frozen"] == BUY_2_AT_100_RESERVE
    assert body["total_cash"] == 10_000.0

    ledger = client.get(f"/api/v1/platform/strategies/{int(strategy.id)}/cash-ledger")
    assert ledger.status_code == 200
    assert [row["event_type"] for row in ledger.json()] == ["freeze", "initial"]

    # 他人的策略不可见，返回 404 而不是泄露资金数据
    other = PlatformUserService(platform_db).create_user(
        actor=actor,
        username="other",
        password="password123",
        role="viewer",
    )
    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: other)
    denied = client.get(f"/api/v1/platform/strategies/{int(strategy.id)}/account")
    assert denied.status_code == 404
    assert denied.json()["detail"]["error"] == "strategy_not_found"


def test_strategy_cash_http_endpoints_require_platform_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.v1.endpoints.platform_strategies import router as strategies_router

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: None)
    app = FastAPI()
    app.include_router(strategies_router, prefix="/api/v1/platform/strategies")
    response = TestClient(app).get("/api/v1/platform/strategies/1/cash-ledger")
    assert response.status_code == 401
