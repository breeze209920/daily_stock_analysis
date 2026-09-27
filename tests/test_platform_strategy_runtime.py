# -*- coding: utf-8 -*-
"""策略自动运行循环（P2）回归测试：bar → 策略信号 → 下单意图 → 资金账本。

覆盖 ``src/stock_platform/runtime.py``：

- 运行中策略按最新 bar 生成下单意图并落到既有 OrderService 链路；
- 同一根 bar 只下一次单（状态去重 + 幂等键双保险）；
- ``order_target_percent`` 的购买力反解不会因手续费被 409 拒绝；
- 策略报错、数据源异常、租约被其他 worker 持有时的降级行为。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from data_provider.equity.base import EquityBar
from src.stock_platform.cash import CashService
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    OrderIntentRecord,
    StrategyEventRecord,
    StrategyStateRecord,
)
from src.stock_platform.orders import OrderService
from src.stock_platform.runtime import (
    LAST_BAR_STATE_KEY,
    StrategyRuntimeService,
)
from src.stock_platform.users import PlatformUserService
from src.stock_platform.worker import StockTradingWorker

BAR_TIMES = (1772236800, 1772323200, 1772409600)


def _bars(closes=(100.0, 102.0, 104.0)) -> list[EquityBar]:
    return [
        EquityBar(
            timestamp_utc=BAR_TIMES[index],
            open=close,
            high=close,
            low=close,
            close=close,
            volume=1000,
            source="fake",
        )
        for index, close in enumerate(closes)
    ]


class _FakeMarketData:
    """只实现 runtime 需要的 get_klines 接口。"""

    def __init__(self, bars: list[EquityBar]):
        self.bars = list(bars)
        self.calls = 0

    def get_klines(self, **kwargs) -> list[EquityBar]:
        del kwargs
        self.calls += 1
        return list(self.bars)


class _FailingMarketData:
    def get_klines(self, **kwargs):
        del kwargs
        raise RuntimeError("provider unavailable")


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


def _started_strategy(
    platform_db: StockPlatformDatabase,
    *,
    code: str,
    initial_capital: float = 10_000,
    worker_id: str = "worker-a",
):
    """创建策略 + 版本 + 启动命令，并让指定 worker 处理启动命令取得租约。"""
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="Runtime strategy",
        market="us",
        symbol="AAPL",
        initial_capital=initial_capital,
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=code,
    )
    commands.enqueue_command(
        actor=actor,
        strategy_id=int(strategy.id),
        command_type="start",
        idempotency_key=f"start-{worker_id}-0001",
    )
    StockTradingWorker(worker_id=worker_id, database=platform_db).run_once()
    return actor, strategy


def _evaluate_buy_code(quantity: int = 10) -> str:
    return (
        "def evaluate(ctx):\n"
        "    if ctx['position']['quantity'] == 0 and len(ctx['bars']) >= 2:\n"
        f"        return {{'action': 'buy', 'quantity': {quantity}, 'reason': 'entry'}}\n"
        "    return {'action': 'hold'}\n"
    )


def _orders(platform_db: StockPlatformDatabase, strategy_id: int) -> list[OrderIntentRecord]:
    with platform_db.session() as session:
        return list(
            session.scalars(
                select(OrderIntentRecord)
                .where(OrderIntentRecord.strategy_id == int(strategy_id))
                .order_by(OrderIntentRecord.id.asc())
            ).all()
        )


def _runtime(platform_db: StockPlatformDatabase, market_data, *, worker_id: str = "worker-a"):
    return StrategyRuntimeService(
        database=platform_db,
        market_data=market_data,
        worker_id=worker_id,
    )


def test_running_strategy_submits_order_from_latest_bar(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code(quantity=10))
    market_data = _FakeMarketData(_bars())

    service = _runtime(platform_db, market_data)
    results = service.run_tick()

    assert [item.status for item in results] == ["order_created"]
    item = results[0]
    assert item.action == "buy"
    assert item.bar_time == BAR_TIMES[-1]

    orders = _orders(platform_db, int(strategy.id))
    assert len(orders) == 1
    assert orders[0].side == "buy"
    assert orders[0].quantity == 10
    assert orders[0].reference_price == 104.0
    assert orders[0].status == "pending"
    assert item.order_id == int(orders[0].id)

    # 下单即刻占用资金：10 股 @104 名义 1040 + 最低佣金 5 + 滑点缓冲 1.35
    account = CashService(platform_db).get_account(
        strategy_id=int(strategy.id),
        user_id=int(orders[0].user_id),
    )
    assert account["cash_frozen"] == 1046.35
    assert account["cash_available"] == 8953.65

    # 同一根 bar 只评估一次
    again = service.run_tick()
    assert [item.status for item in again] == ["skipped"]
    assert again[0].reason == "bar_already_evaluated"
    assert len(_orders(platform_db, int(strategy.id))) == 1


def test_strategy_hold_creates_no_order(platform_db: StockPlatformDatabase) -> None:
    _actor, strategy = _started_strategy(
        platform_db,
        code="def evaluate(ctx):\n    return {'action': 'hold', 'reason': 'no setup'}\n",
    )
    service = _runtime(platform_db, _FakeMarketData(_bars()))

    results = service.run_tick()
    assert [item.status for item in results] == ["evaluated"]
    assert results[0].action == "hold"
    assert _orders(platform_db, int(strategy.id)) == []

    # hold 也会记账 bar，避免每个 tick 重复跑策略进程
    with platform_db.session() as session:
        state = session.scalar(select(StrategyStateRecord))
    assert state is not None
    assert state.state_key == LAST_BAR_STATE_KEY


def test_target_percent_fits_available_cash(platform_db: StockPlatformDatabase) -> None:
    _actor, strategy = _started_strategy(
        platform_db,
        code=(
            "def initialize(context):\n"
            "    context.set_universe(['USStock:AAPL'])\n"
            "    context.subscribe(frequency='1d')\n"
            "\n"
            "def handle_data(context, data):\n"
            "    if get_position('USStock:AAPL').quantity == 0 and len(data.bars) >= 2:\n"
            "        order_target_percent('USStock:AAPL', 1.0, reason='entry')\n"
        ),
    )
    results = _runtime(platform_db, _FakeMarketData(_bars())).run_tick()

    assert [item.status for item in results] == ["order_created"]
    orders = _orders(platform_db, int(strategy.id))
    assert len(orders) == 1
    assert orders[0].quantity > 0
    # 反解出的数量必须真的买得起：冻结成功后可用资金不为负，且仍有余额
    account = CashService(platform_db).get_account(
        strategy_id=int(strategy.id),
        user_id=int(orders[0].user_id),
    )
    assert account["cash_frozen"] <= 10_000.0
    assert 0.0 <= account["cash_available"] < 5.0


def test_order_is_idempotent_per_bar_even_if_state_is_lost(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code(quantity=10))
    service = _runtime(platform_db, _FakeMarketData(_bars()))
    assert service.run_tick()[0].status == "order_created"

    # 模拟「下单成功但状态未落库」的崩溃点：清掉 bar 状态后重跑
    with platform_db.transaction(immediate=True) as session:
        session.query(StrategyStateRecord).delete()
    assert service.run_tick()[0].status == "order_created"
    assert len(_orders(platform_db, int(strategy.id))) == 1


def test_skips_when_lease_is_held_by_another_worker(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code())

    other = _runtime(platform_db, _FakeMarketData(_bars()), worker_id="worker-b")
    results = other.run_tick()

    assert [item.status for item in results] == ["skipped"]
    assert results[0].reason == "lease_not_owned"
    assert _orders(platform_db, int(strategy.id)) == []


def test_strategy_exception_marks_bar_and_keeps_worker_alive(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(
        platform_db,
        code="def evaluate(ctx):\n    raise ValueError('boom')\n",
    )
    service = _runtime(platform_db, _FakeMarketData(_bars()))

    results = service.run_tick()
    assert [item.status for item in results] == ["failed"]
    assert "boom" in results[0].reason

    # 失败也记账 bar，且留下事件供排查
    with platform_db.session() as session:
        events = list(
            session.scalars(
                select(StrategyEventRecord).where(
                    StrategyEventRecord.strategy_id == int(strategy.id)
                )
            ).all()
        )
    assert "strategy.evaluation_failed" in {row.event_type for row in events}
    assert service.run_tick()[0].reason in {"bar_already_evaluated", "failed"}


def test_market_data_failure_is_reported_without_marking_bar(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code())
    service = _runtime(platform_db, _FailingMarketData())

    results = service.run_tick()
    assert [item.status for item in results] == ["failed"]
    assert results[0].reason.startswith("market_data_error")

    # 取数失败不记账 bar，下一轮数据恢复后仍能正常评估
    assert _runtime(platform_db, _FakeMarketData(_bars())).run_tick()[0].status in {
        "order_created",
        "evaluated",
    }


def test_insufficient_funds_is_reported_as_rejected(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(
        platform_db,
        code=_evaluate_buy_code(quantity=1000),
        initial_capital=1000,
    )
    service = _runtime(platform_db, _FakeMarketData(_bars()))

    results = service.run_tick()
    assert [item.status for item in results] == ["rejected"]
    assert results[0].reason == "insufficient_funds"
    assert _orders(platform_db, int(strategy.id)) == []

    with platform_db.session() as session:
        events = list(
            session.scalars(
                select(StrategyEventRecord).where(
                    StrategyEventRecord.strategy_id == int(strategy.id),
                    StrategyEventRecord.event_type == "strategy.order_rejected",
                )
            ).all()
        )
    assert len(events) == 1
    assert events[0].severity == "warning"


def test_non_running_strategy_is_not_evaluated(platform_db: StockPlatformDatabase) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="Idle strategy",
        market="us",
        symbol="AAPL",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=_evaluate_buy_code(),
    )

    market_data = _FakeMarketData(_bars())
    assert _runtime(platform_db, market_data).run_tick() == []
    assert market_data.calls == 0
    assert _orders(platform_db, int(strategy.id)) == []


def test_worker_run_strategy_ticks_delegates_to_runtime(
    platform_db: StockPlatformDatabase,
) -> None:
    _actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code(quantity=5))
    worker = StockTradingWorker(worker_id="worker-a", database=platform_db)
    worker.runtime = _runtime(platform_db, _FakeMarketData(_bars()))

    assert worker.run_strategy_ticks() == 1
    assert worker.run_strategy_ticks() == 0
    assert len(_orders(platform_db, int(strategy.id))) == 1


def test_filled_strategy_order_settles_cash_and_position(
    platform_db: StockPlatformDatabase,
) -> None:
    """自动下单走的仍是既有撮合链路：worker 处理订单后资金与持仓同步更新。"""
    actor, strategy = _started_strategy(platform_db, code=_evaluate_buy_code(quantity=10))
    worker = StockTradingWorker(worker_id="worker-a", database=platform_db)
    worker.runtime = _runtime(platform_db, _FakeMarketData(_bars()))
    assert worker.run_strategy_ticks() == 1

    assert worker.run_once()["orders"] == 1

    orders = OrderService(platform_db)
    order = orders.get_order(actor=actor, order_id=int(_orders(platform_db, int(strategy.id))[0].id))
    assert order is not None
    assert order.status == "filled"
    assert order.quantity_filled == 10

    account = CashService(platform_db).get_account(
        strategy_id=int(strategy.id),
        user_id=int(actor.id),
    )
    assert account["cash_frozen"] == 0.0
    # 成交价 104、纸面手续费 1bp = 0.104 → 实扣 1040.104
    assert account["cash_available"] == 8959.90
    assert CashService(platform_db).verify_invariant(strategy_id=int(strategy.id))[
        "consistent"
    ] is True
