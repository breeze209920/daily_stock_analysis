# -*- coding: utf-8 -*-
"""策略绩效出口：持仓、成交、净值快照与回撤指标。

模拟盘此前只有「资金流水」和「订单」两个出口：持仓表 ``sp_strategy_positions`` 与
成交表 ``sp_strategy_trades`` 都已经被撮合链路写入了，但没有任何读接口；净值快照表
``sp_strategy_equity_snapshots`` 更是从来没有人写过（只有历史迁移脚本会插数据），
因此前端无法画出净值/回撤曲线，也无法核对「策略到底赚了多少」。

本模块补齐三件事：

- ``record_equity_snapshot``：按「可用资金 + 冻结资金 + 持仓市值」落一条净值快照，
  由策略运行循环（每根 bar 一次）和成交结算（每次成交一次）调用，因此曲线既覆盖
  自动操盘也覆盖人工下单；
- 持仓 / 成交列表出口（带标的代码与名称）；
- 净值曲线出口：返回快照序列与总收益、最大回撤、累计盈亏等指标。

金额口径与资金账本一致（``to_money`` 精确到分）；市值按标记价（成交价或持仓最新价）
折算，不做未来函数重估。
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select

from src.stock_platform.cash import ZERO, to_money
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    InstrumentRecord,
    OrderIntentRecord,
    StrategyAccountRecord,
    StrategyEquitySnapshotRecord,
    StrategyPositionRecord,
    StrategyRecord,
    StrategyTradeRecord,
    utcnow_naive,
)

logger = logging.getLogger(__name__)


def record_equity_snapshot(
    session,
    *,
    strategy_id: int,
    user_id: int,
    price: Optional[float] = None,
) -> Optional[StrategyEquitySnapshotRecord]:
    """在当前事务内落一条净值快照；账户不存在（历史策略）时返回 None。"""
    account = session.scalar(
        select(StrategyAccountRecord).where(
            StrategyAccountRecord.strategy_id == int(strategy_id)
        )
    )
    if account is None:
        return None

    positions = list(
        session.scalars(
            select(StrategyPositionRecord).where(
                StrategyPositionRecord.strategy_id == int(strategy_id),
                StrategyPositionRecord.side == "long",
            )
        ).all()
    )
    cash_available = to_money(account.cash_available)
    cash_frozen = to_money(account.cash_frozen)
    market_value = ZERO
    unrealized = ZERO
    realized = ZERO
    detail: list[dict[str, Any]] = []
    for position in positions:
        mark_price = float(
            price
            if price is not None
            else (position.current_price or position.avg_entry_price or 0.0)
        )
        quantity = float(position.quantity or 0.0)
        value = to_money(mark_price * quantity)
        market_value = to_money(market_value + value)
        unrealized = to_money(
            unrealized
            + Decimal(str((mark_price - float(position.avg_entry_price or 0.0)) * quantity))
        )
        realized = to_money(realized + Decimal(str(float(position.realized_pnl or 0.0))))
        detail.append(
            {
                "instrument_id": int(position.instrument_id),
                "quantity": quantity,
                "price": mark_price,
                "market_value": float(value),
            }
        )

    equity = to_money(cash_available + cash_frozen + market_value)
    row = StrategyEquitySnapshotRecord(
        user_id=int(user_id),
        strategy_id=int(strategy_id),
        captured_at=utcnow_naive(),
        equity=float(equity),
        realized_pnl=float(realized),
        unrealized_pnl=float(unrealized),
        initial_capital=float(to_money(account.initial_capital)),
        payload_json=json.dumps(
            {
                "cash_available": float(cash_available),
                "cash_frozen": float(cash_frozen),
                "market_value": float(market_value),
                "positions": detail,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    session.add(row)
    return row


def serialize_position(row: StrategyPositionRecord, instrument) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "strategy_id": int(row.strategy_id),
        "instrument_id": int(row.instrument_id),
        "market": getattr(instrument, "market", ""),
        "symbol": getattr(instrument, "symbol", ""),
        "name": getattr(instrument, "name", ""),
        "broker_id": row.broker_id,
        "side": row.side,
        "quantity": float(row.quantity or 0.0),
        "avg_entry_price": float(row.avg_entry_price or 0.0),
        "current_price": float(row.current_price or 0.0),
        "market_value": float(
            to_money(float(row.current_price or 0.0) * float(row.quantity or 0.0))
        ),
        "unrealized_pnl": float(to_money(row.unrealized_pnl)),
        "realized_pnl": float(to_money(row.realized_pnl)),
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_intervention(
    order: OrderIntentRecord,
    instrument,
    realized_pnl: float,
) -> dict[str, Any]:
    """人工干预条目：人工订单 + 该单已实现的盈亏。"""
    return {
        "order_id": int(order.id),
        "strategy_id": int(order.strategy_id) if order.strategy_id else None,
        "market": getattr(instrument, "market", ""),
        "symbol": getattr(instrument, "symbol", ""),
        "name": getattr(instrument, "name", ""),
        "side": order.side,
        "order_type": order.order_type,
        "quantity": float(order.quantity or 0.0),
        "quantity_filled": float(order.quantity_filled or 0.0),
        "reference_price": float(order.reference_price or 0.0),
        "avg_fill_price": float(order.avg_fill_price or 0.0),
        "status": order.status,
        "realized_pnl": float(realized_pnl),
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "filled_at": order.filled_at.isoformat() if order.filled_at else None,
    }


def serialize_trade(row: StrategyTradeRecord, instrument) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "strategy_id": int(row.strategy_id),
        "instrument_id": int(row.instrument_id),
        "market": getattr(instrument, "market", ""),
        "symbol": getattr(instrument, "symbol", ""),
        "name": getattr(instrument, "name", ""),
        "order_intent_id": int(row.order_intent_id) if row.order_intent_id else None,
        "side": row.side,
        "quantity": float(row.quantity or 0.0),
        "price": float(row.price or 0.0),
        "notional": float(to_money(row.notional)),
        "fee": float(to_money(row.fee)),
        "realized_pnl": float(to_money(row.realized_pnl)),
        "broker_id": row.broker_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def serialize_equity_point(row: StrategyEquitySnapshotRecord) -> dict[str, Any]:
    return {
        "captured_at": row.captured_at.isoformat() if row.captured_at else None,
        "equity": float(to_money(row.equity)),
        "realized_pnl": float(to_money(row.realized_pnl)),
        "unrealized_pnl": float(to_money(row.unrealized_pnl)),
        "initial_capital": float(to_money(row.initial_capital)),
    }


def equity_metrics(points: list[dict[str, Any]]) -> dict[str, Any]:
    """由净值序列算总收益、最大回撤与累计盈亏（无数据时全为 0）。"""
    if not points:
        return {
            "initial_capital": 0.0,
            "current_equity": 0.0,
            "total_return": 0.0,
            "max_drawdown": 0.0,
            "total_pnl": 0.0,
            "point_count": 0,
            "started_at": None,
            "updated_at": None,
        }
    initial_capital = float(points[0]["initial_capital"] or 0.0)
    current_equity = float(points[-1]["equity"] or 0.0)
    peak = initial_capital
    max_drawdown = 0.0
    for point in points:
        equity = float(point["equity"] or 0.0)
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = min(max_drawdown, equity / peak - 1.0)
    return {
        "initial_capital": initial_capital,
        "current_equity": current_equity,
        "total_return": (current_equity / initial_capital - 1.0) if initial_capital else 0.0,
        "max_drawdown": max_drawdown,
        "total_pnl": current_equity - initial_capital if initial_capital else 0.0,
        "point_count": len(points),
        "started_at": points[0]["captured_at"],
        "updated_at": points[-1]["captured_at"],
    }


class StrategyPerformanceService:
    """持仓 / 成交 / 净值曲线的读取入口（写入走模块级 ``record_equity_snapshot``）。"""

    def __init__(self, db: Optional[StockPlatformDatabase] = None) -> None:
        self.db = db or StockPlatformDatabase()

    def _assert_owner(self, session, *, strategy_id: int, user_id: int) -> StrategyRecord:
        from src.stock_platform.orders import OrderPlatformError

        strategy = session.get(StrategyRecord, int(strategy_id))
        if strategy is None or int(strategy.owner_id) != int(user_id):
            raise OrderPlatformError("strategy_not_found", "Strategy not found", status_code=404)
        return strategy

    def list_positions(self, *, strategy_id: int, user_id: int) -> list[dict[str, Any]]:
        with self.db.session() as session:
            self._assert_owner(session, strategy_id=strategy_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(StrategyPositionRecord)
                    .where(
                        StrategyPositionRecord.strategy_id == int(strategy_id),
                        StrategyPositionRecord.quantity > 0,
                    )
                    .order_by(StrategyPositionRecord.id.asc())
                ).all()
            )
            instruments = _instrument_map(session, [int(row.instrument_id) for row in rows])
            return [serialize_position(row, instruments.get(int(row.instrument_id))) for row in rows]

    def list_trades(
        self,
        *,
        strategy_id: int,
        user_id: int,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.db.session() as session:
            self._assert_owner(session, strategy_id=strategy_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(StrategyTradeRecord)
                    .where(StrategyTradeRecord.strategy_id == int(strategy_id))
                    .order_by(StrategyTradeRecord.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
            instruments = _instrument_map(session, [int(row.instrument_id) for row in rows])
            return [serialize_trade(row, instruments.get(int(row.instrument_id))) for row in rows]

    def equity_curve(
        self,
        *,
        strategy_id: int,
        user_id: int,
        limit: int = 500,
    ) -> dict[str, Any]:
        with self.db.session() as session:
            self._assert_owner(session, strategy_id=strategy_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(StrategyEquitySnapshotRecord)
                    .where(StrategyEquitySnapshotRecord.strategy_id == int(strategy_id))
                    .order_by(StrategyEquitySnapshotRecord.id.desc())
                    .limit(max(1, min(int(limit), 2000)))
                ).all()
            )
        points = [serialize_equity_point(row) for row in reversed(rows)]
        return {"items": points, "metrics": equity_metrics(points)}

    def intervention_report(
        self,
        *,
        strategy_id: int,
        user_id: int,
        limit: int = 50,
    ) -> dict[str, Any]:
        """自动（策略）与人工（干预）两个来源的下单/成交/盈亏对比。"""
        with self.db.session() as session:
            self._assert_owner(session, strategy_id=strategy_id, user_id=user_id)
            orders = list(
                session.scalars(
                    select(OrderIntentRecord)
                    .where(OrderIntentRecord.strategy_id == int(strategy_id))
                    .order_by(OrderIntentRecord.id.asc())
                ).all()
            )
            trades = list(
                session.scalars(
                    select(StrategyTradeRecord).where(
                        StrategyTradeRecord.strategy_id == int(strategy_id)
                    )
                ).all()
            )
            manual_orders = [row for row in orders if (row.source or "manual") == "manual"]
            instruments = _instrument_map(
                session, [int(row.instrument_id) for row in manual_orders]
            )

        realized_by_order: dict[int, float] = {}
        traded_orders: set[int] = set()
        notional_by_order: dict[int, float] = {}
        for trade in trades:
            if not trade.order_intent_id:
                continue
            key = int(trade.order_intent_id)
            traded_orders.add(key)
            realized_by_order[key] = realized_by_order.get(key, 0.0) + float(
                trade.realized_pnl or 0.0
            )
            notional_by_order[key] = notional_by_order.get(key, 0.0) + float(
                trade.notional or 0.0
            )

        def _summary(source: str) -> dict[str, Any]:
            subset = [row for row in orders if (row.source or "manual") == source]
            filled = [row for row in subset if int(row.id) in traded_orders]
            return {
                "source": source,
                "order_count": len(subset),
                "filled_count": len(filled),
                "filled_quantity": float(
                    sum(float(row.quantity_filled or 0.0) for row in subset)
                ),
                "notional": float(
                    sum(notional_by_order.get(int(row.id), 0.0) for row in subset)
                ),
                "realized_pnl": float(
                    sum(realized_by_order.get(int(row.id), 0.0) for row in subset)
                ),
                "fee": float(sum(float(row.fee or 0.0) for row in subset)),
            }

        items = [
            serialize_intervention(
                row,
                instruments.get(int(row.instrument_id)),
                realized_by_order.get(int(row.id), 0.0),
            )
            for row in reversed(manual_orders[-max(1, min(int(limit), 200)):])
        ]
        return {
            "auto": _summary("strategy"),
            "manual": _summary("manual"),
            "items": items,
        }


def _instrument_map(session, instrument_ids: list[int]) -> dict[int, InstrumentRecord]:
    unique = sorted({int(item) for item in instrument_ids})
    if not unique:
        return {}
    rows = session.scalars(
        select(InstrumentRecord).where(InstrumentRecord.id.in_(unique))
    ).all()
    return {int(row.id): row for row in rows}
