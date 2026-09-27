# -*- coding: utf-8 -*-
"""策略资金账本：初始模拟资金入账、下单购买力校验、资金冻结/释放与成交结算。

设计要点：

- **流水即事实**：账户可用余额的不变式为 ``sum(ledger.amount) == account.cash_available``，
  每条流水都记录变动后的可用余额与冻结额，便于逐笔对账。
- **精确到分**：金额一律用 ``Decimal``（``ROUND_HALF_UP``）计算、按 ``Numeric(18, 2)`` 落库，
  不做 float 累加，避免分位漂移。
- **冻结口径与费率同源**：买入按下单时的估算成本冻结资金（名义金额 + 佣金（不足最低佣金按最低）
  + 滑点缓冲，费率取自 ``src/core/trading_costs``），成交时按实际成交额结算并退回多冻结部分。
- **卖出不冻资金**：卖出冻结仍由既有的数量冻结（``sp_order_reservations``）负责，本模块只负责
  成交后的资金入账。
- **优雅降级**：历史策略若还没有账户，首次读写时按 ``sp_strategies.initial_capital`` 懒创建，
  因此无需数据迁移即可启用，也不会因为拿不到账户而拦掉既有下单流程。
"""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from sqlalchemy import select

from src.core.trading_costs import COMMISSION_RATE, DEFAULT_SLIPPAGE, MIN_COMMISSION
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    OrderFillRecord,
    OrderIntentRecord,
    StrategyAccountRecord,
    StrategyCashLedgerRecord,
    StrategyCashReservationRecord,
    StrategyRecord,
)

logger = logging.getLogger(__name__)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
# 买入冻结时在名义金额之外预留的缓冲比例（佣金 + 滑点），保证按估算冻结后
# 实际成交费用不会超过冻结额而需要额外扣款。
FEE_BUFFER_RATE = Decimal(str(COMMISSION_RATE)) + Decimal(str(DEFAULT_SLIPPAGE))


def to_money(value: Any) -> Decimal:
    """把任意数值转为精确到分的 Decimal（四舍五入，消除 float 尾差）。"""
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    return Decimal(str(value if value is not None else 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def estimate_buy_cost(price: Any, quantity: Any) -> Decimal:
    """买入所需资金上限 = 名义金额 + 佣金（不足最低佣金按最低）+ 滑点缓冲。"""
    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    commission = max(notional * Decimal(str(COMMISSION_RATE)), Decimal(str(MIN_COMMISSION)))
    return to_money(notional + commission + to_money(notional * FEE_BUFFER_RATE))


def _raise_insufficient_funds(needed: Decimal, available: Decimal) -> None:
    # 延迟导入避免 orders ↔ cash 的模块级循环
    from src.stock_platform.orders import OrderPlatformError

    raise OrderPlatformError(
        "insufficient_funds",
        f"可用资金不足：本次下单需冻结 {needed}，当前可用 {available}",
        status_code=409,
    )


def _write_ledger(
    session,
    *,
    account: StrategyAccountRecord,
    event_type: str,
    amount: Decimal,
    order_intent_id: Optional[int] = None,
    note: str = "",
) -> StrategyCashLedgerRecord:
    row = StrategyCashLedgerRecord(
        strategy_id=int(account.strategy_id),
        user_id=int(account.user_id),
        event_type=event_type,
        amount=to_money(amount),
        cash_after=to_money(account.cash_available),
        frozen_after=to_money(account.cash_frozen),
        order_intent_id=int(order_intent_id) if order_intent_id else None,
        note=(note or "")[:255],
    )
    session.add(row)
    return row


def _find_account(session, strategy_id: int) -> Optional[StrategyAccountRecord]:
    return session.scalar(
        select(StrategyAccountRecord).where(
            StrategyAccountRecord.strategy_id == int(strategy_id)
        )
    )


def ensure_account(
    session,
    *,
    strategy_id: int,
    user_id: Optional[int] = None,
    initial_capital: Any = None,
) -> Optional[StrategyAccountRecord]:
    """幂等创建资金账户并记一笔 initial 流水；已存在则直接返回（不会重复入账）。"""
    account = _find_account(session, strategy_id)
    if account is not None:
        return account

    capital = initial_capital
    if capital is None:
        strategy = session.get(StrategyRecord, int(strategy_id))
        if strategy is None:
            return None
        capital = strategy.initial_capital
        if user_id is None:
            user_id = int(strategy.owner_id)
    if user_id is None:
        return None

    amount = to_money(capital)
    account = StrategyAccountRecord(
        strategy_id=int(strategy_id),
        user_id=int(user_id),
        initial_capital=amount,
        cash_available=amount,
        cash_frozen=ZERO,
    )
    session.add(account)
    session.flush()
    _write_ledger(
        session,
        account=account,
        event_type="initial",
        amount=amount,
        note="初始模拟资金",
    )
    session.flush()
    return account


def _ensure_account_for_order(session, order: OrderIntentRecord) -> Optional[StrategyAccountRecord]:
    if not order.strategy_id:
        return None
    return ensure_account(
        session,
        strategy_id=int(order.strategy_id),
        user_id=int(order.user_id),
    )


def reserve_order_cash(
    session,
    *,
    order: OrderIntentRecord,
    price: Any,
) -> Optional[StrategyCashReservationRecord]:
    """买入下单：校验可用资金并冻结；不足抛 ``insufficient_funds``（409）。"""
    account = _ensure_account_for_order(session, order)
    if account is None:
        return None

    needed = estimate_buy_cost(price, order.quantity)
    available = to_money(account.cash_available)
    if needed > available:
        _raise_insufficient_funds(needed, available)

    account.cash_available = to_money(available - needed)
    account.cash_frozen = to_money(to_money(account.cash_frozen) + needed)
    reservation = StrategyCashReservationRecord(
        order_intent_id=int(order.id),
        strategy_id=int(order.strategy_id),
        user_id=int(order.user_id),
        amount=needed,
        status="active",
    )
    session.add(reservation)
    _write_ledger(
        session,
        account=account,
        event_type="freeze",
        amount=-needed,
        order_intent_id=int(order.id),
        note="买入冻结资金",
    )
    session.flush()
    return reservation


def _active_reservation(session, order_id: int) -> Optional[StrategyCashReservationRecord]:
    return session.scalar(
        select(StrategyCashReservationRecord).where(
            StrategyCashReservationRecord.order_intent_id == int(order_id),
            StrategyCashReservationRecord.status == "active",
        )
    )


def settle_order_fill(session, *, order: OrderIntentRecord, fill: OrderFillRecord) -> None:
    """成交结算：买入按实际成交额扣款并退回多冻结部分；卖出入账（成交额 - 费用）。"""
    account = _ensure_account_for_order(session, order)
    if account is None:
        return

    if order.side == "buy":
        released = ZERO
        reservation = _active_reservation(session, int(order.id))
        order_quantity = Decimal(str(order.quantity or 0))
        if reservation is not None and order_quantity > 0:
            reserved = to_money(reservation.amount)
            released = to_money(
                reserved * Decimal(str(fill.quantity or 0)) / order_quantity
            )
            released = min(released, reserved)
            reservation.amount = to_money(reserved - released)
            if to_money(reservation.amount) <= ZERO:
                reservation.amount = ZERO
                reservation.status = "released"
        actual = to_money(
            Decimal(str(fill.notional or 0)) + Decimal(str(fill.fee or 0))
        )
        account.cash_frozen = max(ZERO, to_money(to_money(account.cash_frozen) - released))
        delta = to_money(released - actual)
        account.cash_available = to_money(to_money(account.cash_available) + delta)
        _write_ledger(
            session,
            account=account,
            event_type="buy",
            amount=delta,
            order_intent_id=int(order.id),
            note=(
                f"买入成交 {float(fill.quantity):g} 股 @ {float(fill.price):g}"
                f"（成交额 {to_money(fill.notional)} + 费用 {to_money(fill.fee)}）"
            ),
        )
    else:
        proceeds = to_money(
            Decimal(str(fill.notional or 0)) - Decimal(str(fill.fee or 0))
        )
        account.cash_available = to_money(to_money(account.cash_available) + proceeds)
        _write_ledger(
            session,
            account=account,
            event_type="sell",
            amount=proceeds,
            order_intent_id=int(order.id),
            note=(
                f"卖出成交 {float(fill.quantity):g} 股 @ {float(fill.price):g}"
                f"（成交额 {to_money(fill.notional)} - 费用 {to_money(fill.fee)}）"
            ),
        )
    session.flush()


def release_order_cash(session, *, order: OrderIntentRecord) -> Optional[Decimal]:
    """撤单 / 失败 / 终态：释放该单剩余冻结资金（重复调用安全）。

    只在订单**终态**（filled/failed/cancelled/expired）时释放：部分成交但订单仍挂着时
    必须保留剩余冻结，否则后续成交会失去资金来源、相当于提前解冻了在途资金。
    """
    if order.status not in {"filled", "failed", "cancelled", "expired"}:
        return None
    reservation = _active_reservation(session, int(order.id))
    if reservation is None:
        return None
    account = _find_account(session, int(reservation.strategy_id))
    if account is None:
        reservation.status = "released"
        return None

    amount = to_money(reservation.amount)
    reservation.amount = ZERO
    reservation.status = "released"
    if amount > ZERO:
        account.cash_frozen = max(ZERO, to_money(to_money(account.cash_frozen) - amount))
        account.cash_available = to_money(to_money(account.cash_available) + amount)
        _write_ledger(
            session,
            account=account,
            event_type="unfreeze",
            amount=amount,
            order_intent_id=int(order.id),
            note="冻结资金释放",
        )
    session.flush()
    return amount


def order_frozen_amount(session, order_id: int) -> Decimal:
    """该单当前仍冻结的金额（供订单列表展示与对账）。"""
    reservation = _active_reservation(session, int(order_id))
    return to_money(reservation.amount) if reservation is not None else ZERO


def _serialize_account(account: StrategyAccountRecord) -> dict[str, Any]:
    available = to_money(account.cash_available)
    frozen = to_money(account.cash_frozen)
    return {
        "strategy_id": int(account.strategy_id),
        "initial_capital": float(to_money(account.initial_capital)),
        "cash_available": float(available),
        "cash_frozen": float(frozen),
        "total_cash": float(to_money(available + frozen)),
        "updated_at": account.updated_at.isoformat() if account.updated_at else None,
    }


def _serialize_ledger(row: StrategyCashLedgerRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "event_type": row.event_type,
        "amount": float(to_money(row.amount)),
        "cash_after": float(to_money(row.cash_after)),
        "frozen_after": float(to_money(row.frozen_after)),
        "order_intent_id": int(row.order_intent_id) if row.order_intent_id else None,
        "note": row.note or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class CashService:
    """资金账户与流水的读取入口（写入统一走模块级函数，保证同一事务内结算）。"""

    def __init__(self, db: Optional[StockPlatformDatabase] = None) -> None:
        self.db = db or StockPlatformDatabase()

    def get_account(self, *, strategy_id: int, user_id: int) -> dict[str, Any]:
        from src.stock_platform.orders import OrderPlatformError

        with self.db.transaction(immediate=True) as session:
            strategy = session.get(StrategyRecord, int(strategy_id))
            if strategy is None or int(strategy.owner_id) != int(user_id):
                raise OrderPlatformError("strategy_not_found", "Strategy not found", status_code=404)
            account = ensure_account(
                session,
                strategy_id=int(strategy_id),
                user_id=int(user_id),
            )
            if account is None:
                raise OrderPlatformError(
                    "account_not_found", "Strategy account is unavailable", status_code=404
                )
            return _serialize_account(account)

    def list_ledger(
        self,
        *,
        strategy_id: int,
        user_id: int,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        from src.stock_platform.orders import OrderPlatformError

        with self.db.session() as session:
            strategy = session.get(StrategyRecord, int(strategy_id))
            if strategy is None or int(strategy.owner_id) != int(user_id):
                raise OrderPlatformError("strategy_not_found", "Strategy not found", status_code=404)
            rows = session.scalars(
                select(StrategyCashLedgerRecord)
                .where(StrategyCashLedgerRecord.strategy_id == int(strategy_id))
                .order_by(StrategyCashLedgerRecord.id.desc())
                .limit(max(1, min(int(limit), 500)))
            ).all()
            return [_serialize_ledger(row) for row in rows]

    def verify_invariant(self, *, strategy_id: int) -> dict[str, Any]:
        """对账：流水合计应等于账户可用余额（供自检脚本/运维使用）。"""
        from sqlalchemy import func

        with self.db.session() as session:
            account = _find_account(session, int(strategy_id))
            total = to_money(
                session.scalar(
                    select(func.coalesce(func.sum(StrategyCashLedgerRecord.amount), 0)).where(
                        StrategyCashLedgerRecord.strategy_id == int(strategy_id)
                    )
                )
            )
            available = to_money(account.cash_available) if account is not None else ZERO
            frozen = to_money(account.cash_frozen) if account is not None else ZERO
            return {
                "strategy_id": int(strategy_id),
                "ledger_total": float(total),
                "cash_available": float(available),
                "cash_frozen": float(frozen),
                "consistent": total == available,
            }
