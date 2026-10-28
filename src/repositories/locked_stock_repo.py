# -*- coding: utf-8 -*-
"""Locked stock repository.

Provides DB access helpers for locked stocks and their reconciliations.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import desc, select

from src.storage import (
    DatabaseManager,
    LockedStock,
    LockedStockLog,
    LockedStockReconciliation,
    LockedStockTransaction,
)

logger = logging.getLogger(__name__)


class LockedStockRepository:
    """DB access layer for Locked Stocks feature."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------
    # Locked Stock CRUD
    # ------------------------------------------------------------------
    def lock_stock(
        self,
        *,
        code: str,
        name: str,
        lock_price: float,
        buy_price: float,
        volume: float,
        priority: str = 'N1',
        value_level: Optional[str] = None,
        is_today: bool = False,
        industry: Optional[str] = None,
    ) -> LockedStock:
        """Lock a new stock."""
        with self.db.get_session() as session:
            row = LockedStock(
                code=code,
                name=name,
                lock_price=lock_price,
                buy_price=buy_price,
                volume=volume,
                status='active',
                priority=priority,
                value_level=value_level,
                is_today=is_today,
                industry=industry,
                locked_at=datetime.now(),
            )
            session.add(row)
            session.flush()

            # Record log
            log = LockedStockLog(
                locked_stock_id=row.id,
                action='lock',
                details=json.dumps({
                    'code': code,
                    'lock_price': lock_price,
                    'buy_price': buy_price,
                    'volume': volume,
                    'priority': priority,
                    'value_level': value_level,
                    'is_today': is_today,
                })
            )
            session.add(log)

            session.commit()
            session.refresh(row)
            return row

    def unlock_stock(self, locked_stock_id: int, settle_price: Optional[float] = None) -> Optional[LockedStock]:
        """平仓解锁：结算剩余持仓并累计已实现盈亏，标记为已解锁。

        结算口径（含费用，不重复扣除）：
        - 剩余持仓按结算价（缺省用锁定价）转为已实现盈亏并入账；
        - 结算总盈亏 = 累计已实现盈亏（每笔卖出已扣该笔卖出费用） - 累计买入费用。
        """
        with self.db.get_session() as session:
            row = session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()
            if not row:
                return None

            if row.status != 'unlocked':
                remaining_volume = max(float(row.volume or 0.0), 0.0)
                settle_price = float(settle_price) if settle_price else float(row.lock_price or row.buy_price or 0.0)
                remaining_pnl = (settle_price - row.buy_price) * remaining_volume

                row.total_realized_pnl += remaining_pnl
                row.volume = 0.0
                row.status = 'unlocked'

                log = LockedStockLog(
                    locked_stock_id=row.id,
                    action='unlock_settle',
                    details=json.dumps({
                        'status': 'unlocked',
                        'settle_price': settle_price,
                        'remaining_volume': remaining_volume,
                        'remaining_pnl': remaining_pnl,
                        'total_realized_pnl': row.total_realized_pnl,
                        'buy_fee': row.buy_fee,
                        'total_fee': row.total_fee,
                        'settled_total': row.total_realized_pnl - row.buy_fee,
                    })
                )
                settlement = {
                    'settle_price': settle_price,
                    'remaining_volume': remaining_volume,
                    'remaining_pnl': remaining_pnl,
                    'settled_total': row.total_realized_pnl - row.buy_fee,
                }
            else:
                settlement = {
                    'settle_price': row.lock_price,
                    'remaining_volume': 0.0,
                    'remaining_pnl': 0.0,
                    'settled_total': row.total_realized_pnl - row.buy_fee,
                }
                log = LockedStockLog(
                    locked_stock_id=row.id,
                    action='unlock',
                    details=json.dumps({'status': 'unlocked'})
                )
            session.add(log)
            session.commit()
            session.refresh(row)
            row.settlement = settlement
            return row

    def get_locked_stock(self, locked_stock_id: int) -> Optional[LockedStock]:
        with self.db.get_session() as session:
            return session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()

    def update_thresholds(self, code: str, custom_stop_pct: Optional[float], custom_take_profit_pct: Optional[float] = None) -> Optional[LockedStock]:
        """更新个股的离场预警比例（用于打通前端T+0面板与后端自动离场）。"""
        with self.db.get_session() as session:
            row = session.execute(
                select(LockedStock).where(LockedStock.code == code, LockedStock.status == 'active')
            ).scalar_one_or_none()
            if not row:
                return None
            if custom_stop_pct is not None:
                row.custom_stop_pct = custom_stop_pct
            if custom_take_profit_pct is not None:
                row.custom_take_profit_pct = custom_take_profit_pct
            session.commit()
            session.refresh(row)
            return row
    def update_priority(self, locked_stock_id: int, priority: str) -> Optional[LockedStock]:
        with self.db.get_session() as session:
            row = session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()
            if not row:
                return None

            row.priority = priority

            log = LockedStockLog(
                locked_stock_id=row.id,
                action='update_priority',
                details=json.dumps({'priority': priority})
            )
            session.add(log)
            session.commit()
            session.refresh(row)
            return row

    def update_stock(
        self,
        locked_stock_id: int,
        buy_price: float,
        volume: float,
        lock_price: float,
        target_price: Optional[float] = None,
        stop_loss_price: Optional[float] = None,
    ) -> Optional[LockedStock]:
        with self.db.get_session() as session:
            row = session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()
            if not row:
                return None

            row.buy_price = buy_price
            row.volume = volume
            row.lock_price = lock_price
            if target_price is not None:
                row.target_price = target_price
            if stop_loss_price is not None:
                row.stop_loss_price = stop_loss_price

            log = LockedStockLog(
                locked_stock_id=row.id,
                action='update',
                details=json.dumps({
                    'buy_price': buy_price,
                    'volume': volume,
                    'lock_price': lock_price,
                    'target_price': target_price,
                    'stop_loss_price': stop_loss_price,
                })
            )
            session.add(log)
            session.commit()
            session.refresh(row)
            return row

    def delete_stock(self, locked_stock_id: int) -> bool:
        with self.db.get_session() as session:
            row = session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()
            if not row:
                return False

            session.delete(row)
            session.commit()
            return True

    def delete_all_active_stocks(self) -> int:
        """删除所有 active 持仓记录，返回删除行数（DOCK「一键清空」用）。

        仅清理未平仓的持仓卡，已 unlocked 的历史持仓不在此列。
        """
        with self.db.get_session() as session:
            rows = session.execute(
                select(LockedStock).where(LockedStock.status == "active")
            ).scalars().all()
            for row in rows:
                session.delete(row)
            session.commit()
            return len(rows)

    def list_locked_stocks(self, status: Optional[str] = None, value_level: Optional[str] = None, is_today: Optional[bool] = None) -> List[LockedStock]:
        with self.db.get_session() as session:
            query = select(LockedStock)
            if status:
                query = query.where(LockedStock.status == status)
            if value_level:
                query = query.where(LockedStock.value_level == value_level)
            if is_today is not None:
                query = query.where(LockedStock.is_today == is_today)
            # 排序：优先按 priority 升序 (N1 -> N2 -> N3)，同级按锁定时间降序
            rows = session.execute(query.order_by(LockedStock.priority.asc(), desc(LockedStock.locked_at))).scalars().all()
            return list(rows)

    # ------------------------------------------------------------------
    # Reconciliation CRUD
    # ------------------------------------------------------------------
    def add_reconciliation(
        self,
        *,
        locked_stock_id: int,
        record_date: date,
        close_price: float,
        daily_pct_chg: float,
        cumulative_pct_chg: float,
        market_value: float,
        pnl_value: float,
    ) -> LockedStockReconciliation:
        with self.db.get_session() as session:
            # Check if exists for date to upsert
            existing = session.execute(
                select(LockedStockReconciliation)
                .where(LockedStockReconciliation.locked_stock_id == locked_stock_id)
                .where(LockedStockReconciliation.record_date == record_date)
            ).scalar_one_or_none()

            if existing:
                existing.close_price = close_price
                existing.daily_pct_chg = daily_pct_chg
                existing.cumulative_pct_chg = cumulative_pct_chg
                existing.market_value = market_value
                existing.pnl_value = pnl_value
                row = existing
                action_str = 'update_reconciliation'
            else:
                row = LockedStockReconciliation(
                    locked_stock_id=locked_stock_id,
                    record_date=record_date,
                    close_price=close_price,
                    daily_pct_chg=daily_pct_chg,
                    cumulative_pct_chg=cumulative_pct_chg,
                    market_value=market_value,
                    pnl_value=pnl_value,
                )
                session.add(row)
                action_str = 'auto_reconcile'

            log = LockedStockLog(
                locked_stock_id=locked_stock_id,
                action=action_str,
                details=json.dumps({'date': record_date.isoformat(), 'close_price': close_price, 'pnl': pnl_value})
            )
            session.add(log)

            session.commit()
            session.refresh(row)
            return row

    def get_reconciliations(self, locked_stock_id: int) -> List[LockedStockReconciliation]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(LockedStockReconciliation)
                .where(LockedStockReconciliation.locked_stock_id == locked_stock_id)
                .order_by(LockedStockReconciliation.record_date.asc())
            ).scalars().all()
            return list(rows)

    def get_logs(self, locked_stock_id: int) -> List[LockedStockLog]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(LockedStockLog)
                .where(LockedStockLog.locked_stock_id == locked_stock_id)
                .order_by(desc(LockedStockLog.created_at))
            ).scalars().all()
            return list(rows)

    # ------------------------------------------------------------------
    # Transaction CRUD (T0 Ledger)
    # ------------------------------------------------------------------
    def add_transaction(
        self,
        *,
        locked_stock_id: int,
        transaction_type: str,
        trade_date: datetime,
        price: float,
        volume: float,
        fee: float = 0.0,
        notes: str = ""
    ) -> LockedStockTransaction:
        with self.db.get_session() as session:
            stock = session.execute(
                select(LockedStock).where(LockedStock.id == locked_stock_id)
            ).scalar_one_or_none()

            if not stock:
                raise ValueError("Locked stock not found")

            realized_pnl = 0.0
            if transaction_type == 'buy':
                total_cost = stock.buy_price * stock.volume + price * volume
                new_volume = stock.volume + volume
                stock.buy_price = total_cost / new_volume if new_volume > 0 else 0
                stock.volume = new_volume
                stock.total_fee += fee

                if stock.status == 'unlocked' and new_volume > 0:
                    stock.status = 'active'
                stock.buy_fee += fee
            elif transaction_type == 'sell':
                if stock.volume < volume:
                    raise ValueError(f"Insufficient volume to sell (have {stock.volume}, want to sell {volume})")

                realized_pnl = (price - stock.buy_price) * volume - fee
                stock.volume -= volume
                stock.total_realized_pnl += realized_pnl
                stock.total_fee += fee

                if stock.volume <= 1e-6: # Float tolerance
                    stock.volume = 0
                    stock.status = 'unlocked'
            else:
                raise ValueError(f"Invalid transaction type: {transaction_type}")

            tx = LockedStockTransaction(
                locked_stock_id=locked_stock_id,
                transaction_type=transaction_type,
                trade_date=trade_date,
                price=price,
                volume=volume,
                fee=fee,
                realized_pnl=realized_pnl,
                notes=notes
            )
            session.add(tx)

            log = LockedStockLog(
                locked_stock_id=locked_stock_id,
                action='add_transaction',
                details=json.dumps({
                    'type': transaction_type,
                    'price': price,
                    'volume': volume,
                    'fee': fee,
                    'pnl': realized_pnl
                })
            )
            session.add(log)
            session.commit()
            session.refresh(tx)
            return tx

    def get_transactions(self, locked_stock_id: int) -> List[LockedStockTransaction]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(LockedStockTransaction)
                .where(LockedStockTransaction.locked_stock_id == locked_stock_id)
                .order_by(desc(LockedStockTransaction.trade_date))
            ).scalars().all()
            return list(rows)
