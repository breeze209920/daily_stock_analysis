# -*- coding: utf-8 -*-
"""P3 绩效出口回归测试：持仓 / 成交 / 净值快照与回撤指标。

覆盖 ``src/stock_platform/performance.py`` 与三个读取端点：

- 成交后自动落净值快照，且净值 = 可用资金 + 冻结资金 + 持仓市值；
- 策略运行循环每根 bar 落一个净值点（停止后曲线不再增长）；
- 持仓 / 成交 / 净值曲线 HTTP 端点只对策略所有者可见；
- 净值指标（总收益、最大回撤、累计盈亏）按快照序列计算。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from api.v1.endpoints.platform_strategies import router as strategies_router
from src.stock_platform.cash import CashService
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.orders import OrderService
from src.stock_platform.performance import (
    StrategyPerformanceService,
    equity_metrics,
)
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


def _create_strategy(db: StockPlatformDatabase, actor, *, initial_capital: float = 10_000):
    return StrategyCommandService(db).create_strategy(
        owner_id=int(actor.id),
        name="AAPL paper trend",
        market="us",
        symbol="AAPL",
        initial_capital=initial_capital,
    )


def test_equity_metrics_computes_return_and_drawdown() -> None:
    points = [
        {"captured_at": "2026-09-22T00:00:00", "equity": 10000.0, "initial_capital": 10000.0},
        {"captured_at": "2026-09-23T00:00:00", "equity": 10500.0, "initial_capital": 10000.0},
        {"captured_at": "2026-09-24T00:00:00", "equity": 9450.0, "initial_capital": 10000.0},
        {"captured_at": "2026-09-25T00:00:00", "equity": 10290.0, "initial_capital": 10000.0},
    ]
    metrics = equity_metrics(points)

    assert metrics["initial_capital"] == 10_000.0
    assert metrics["current_equity"] == 10_290.0
    assert metrics["total_return"] == pytest.approx(0.029)
    assert metrics["max_drawdown"] == pytest.approx(-0.1)
    assert metrics["total_pnl"] == pytest.approx(290.0)
    assert metrics["point_count"] == 4
    assert metrics["started_at"] == "2026-09-22T00:00:00"
    assert metrics["updated_at"] == "2026-09-25T00:00:00"

    empty = equity_metrics([])
    assert empty["point_count"] == 0
    assert empty["total_return"] == 0.0
    assert empty["max_drawdown"] == 0.0


def test_fill_creates_equity_snapshot_and_position(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)

    orders = OrderService(platform_db)
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="perf-buy-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    assert StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()["orders"] == 1

    service = StrategyPerformanceService(platform_db)
    curve = service.equity_curve(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert len(curve["items"]) == 1
    point = curve["items"][0]
    # 净值 = 可用资金 9799.98 + 持仓 2 股 @100 = 9999.98（等于初始资金扣掉手续费 0.02）
    assert point["equity"] == 9_999.98
    assert point["initial_capital"] == 10_000.0
    assert curve["metrics"]["total_return"] == pytest.approx(-2e-06, abs=1e-9)
    assert curve["metrics"]["max_drawdown"] == pytest.approx(-2e-06, abs=1e-9)

    positions = service.list_positions(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert len(positions) == 1
    assert positions[0]["symbol"] == "AAPL"
    assert positions[0]["quantity"] == 2
    assert positions[0]["avg_entry_price"] == 100.0
    assert positions[0]["market_value"] == 200.0
    assert positions[0]["unrealized_pnl"] == 0.0

    trades = service.list_trades(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert len(trades) == 1
    assert trades[0]["side"] == "buy"
    assert trades[0]["quantity"] == 2
    assert trades[0]["notional"] == 200.0
    assert trades[0]["symbol"] == "AAPL"


def test_sell_fill_records_realized_pnl_and_second_snapshot(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    orders = OrderService(platform_db)

    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="perf-roundtrip-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="sell",
        quantity=2,
        idempotency_key="perf-roundtrip-0002",
        strategy_id=int(strategy.id),
        reference_price=110,
    )
    StockTradingWorker(worker_id="worker-b", database=platform_db).run_once()

    service = StrategyPerformanceService(platform_db)
    trades = service.list_trades(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert [row["side"] for row in trades] == ["sell", "buy"]
    # 卖出实现盈亏 = (110 - 100) * 2 - 手续费 0.022 = 19.978，接口按分四舍五入为 19.98
    assert trades[0]["realized_pnl"] == 19.98

    curve = service.equity_curve(strategy_id=int(strategy.id), user_id=int(actor.id))
    assert len(curve["items"]) == 2
    assert curve["items"][-1]["equity"] == 10_019.96
    # 平仓后没有持仓，持仓列表为空但历史成交保留
    assert service.list_positions(strategy_id=int(strategy.id), user_id=int(actor.id)) == []
    assert curve["metrics"]["total_return"] == pytest.approx(0.001996)
    assert curve["metrics"]["max_drawdown"] <= 0.0


def test_equity_http_endpoints_are_scoped_to_the_owner(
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
        quantity=2,
        idempotency_key="perf-http-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: actor)
    app = FastAPI()
    app.include_router(strategies_router, prefix="/api/v1/platform/strategies")
    client = TestClient(app)
    base = f"/api/v1/platform/strategies/{int(strategy.id)}"

    positions = client.get(f"{base}/positions")
    assert positions.status_code == 200
    assert positions.json()[0]["symbol"] == "AAPL"

    trades = client.get(f"{base}/trades", params={"limit": 10})
    assert trades.status_code == 200
    assert [row["side"] for row in trades.json()] == ["buy"]

    equity = client.get(f"{base}/equity")
    assert equity.status_code == 200
    body = equity.json()
    assert body["items"][-1]["equity"] == 9_999.98
    assert body["metrics"]["initial_capital"] == 10_000.0

    other = PlatformUserService(platform_db).create_user(
        actor=actor,
        username="other",
        password="password123",
        role="viewer",
    )
    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: other)
    assert client.get(f"{base}/positions").status_code == 404
    assert client.get(f"{base}/trades").status_code == 404
    assert client.get(f"{base}/equity").status_code == 404


def test_equity_endpoints_require_platform_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr("api.deps.resolve_platform_user", lambda _request: None)
    app = FastAPI()
    app.include_router(strategies_router, prefix="/api/v1/platform/strategies")
    client = TestClient(app)
    assert client.get("/api/v1/platform/strategies/1/positions").status_code == 401
    assert client.get("/api/v1/platform/strategies/1/trades").status_code == 401
    assert client.get("/api/v1/platform/strategies/1/equity").status_code == 401


def test_cash_ledger_and_equity_stay_consistent_after_round_trip(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = _bootstrap(platform_db)
    strategy = _create_strategy(platform_db, actor)
    orders = OrderService(platform_db)

    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="perf-consistency-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()
    orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="sell",
        quantity=2,
        idempotency_key="perf-consistency-0002",
        strategy_id=int(strategy.id),
        reference_price=110,
    )
    StockTradingWorker(worker_id="worker-b", database=platform_db).run_once()

    account = CashService(platform_db).get_account(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert CashService(platform_db).verify_invariant(strategy_id=int(strategy.id))[
        "consistent"
    ] is True
    curve = StrategyPerformanceService(platform_db).equity_curve(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    # 全部平仓后净值必须等于账户可用余额
    assert curve["items"][-1]["equity"] == account["cash_available"]


class _FakeMarketData:
    """只实现 runtime 需要的 get_klines 接口。"""

    def __init__(self, closes: tuple[float, ...]):
        from data_provider.equity.base import EquityBar

        self.bars = [
            EquityBar(
                timestamp_utc=1772236800 + index * 86400,
                open=close,
                high=close,
                low=close,
                close=close,
                volume=1000,
                source="fake",
            )
            for index, close in enumerate(closes)
        ]

    def get_klines(self, **kwargs):
        del kwargs
        return list(self.bars)


def test_runtime_tick_records_one_equity_point_per_bar(
    platform_db: StockPlatformDatabase,
) -> None:
    """策略每评估一根 bar 落一个净值点；未持仓时净值等于可用资金。"""
    from src.stock_platform.runtime import StrategyRuntimeService

    actor = _bootstrap(platform_db)
    commands = StrategyCommandService(platform_db)
    strategy = _create_strategy(platform_db, actor)
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code="def evaluate(ctx):\n    return {'action': 'hold'}\n",
    )
    commands.enqueue_command(
        actor=actor,
        strategy_id=int(strategy.id),
        command_type="start",
        idempotency_key="start-perf-0001",
    )
    StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()

    runtime = StrategyRuntimeService(
        database=platform_db,
        market_data=_FakeMarketData((100.0, 102.0, 104.0)),
        worker_id="worker-a",
    )
    assert [item.status for item in runtime.run_tick()] == ["evaluated"]

    curve = StrategyPerformanceService(platform_db).equity_curve(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert len(curve["items"]) == 1
    assert curve["items"][0]["equity"] == 10_000.0
    assert curve["metrics"]["total_return"] == 0.0

    # 同一根 bar 重复 tick 不会重复落点
    assert [item.status for item in runtime.run_tick()] == ["skipped"]
    curve = StrategyPerformanceService(platform_db).equity_curve(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert len(curve["items"]) == 1

    # 出现新 bar 后追加一个点，曲线按时间正序返回
    runtime.market_data = _FakeMarketData((100.0, 102.0, 104.0, 106.0))
    assert [item.status for item in runtime.run_tick()] == ["evaluated"]
    curve = StrategyPerformanceService(platform_db).equity_curve(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert len(curve["items"]) == 2
    assert curve["items"][-1]["equity"] == 10_000.0
