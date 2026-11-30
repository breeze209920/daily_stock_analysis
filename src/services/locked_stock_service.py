# -*- coding: utf-8 -*-
"""Locked stock service.

Provides business logic for locked stocks, including daily reconciliation.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import TYPE_CHECKING

from src.repositories.locked_stock_repo import LockedStockRepository
from src.repositories.stock_repo import StockRepository

if TYPE_CHECKING:
    from src.agent_core.managers.data_source_manager import DataSourceManager

logger = logging.getLogger(__name__)


class LockedStockService:
    def __init__(
        self,
        locked_stock_repo: LockedStockRepository,
        stock_repo: StockRepository,
        data_manager: "DataSourceManager" = None,
    ):
        self.locked_stock_repo = locked_stock_repo
        self.stock_repo = stock_repo
        if data_manager is None:
            # 延迟导入：DataSourceManager 会连带拉起整条 src.agent_core 链（约 2s），
            # 而本服务只在真正处理锁定个股时才需要它。
            from src.agent_core.managers.data_source_manager import DataSourceManager

            data_manager = DataSourceManager()
        self.data_manager = data_manager

    async def run_daily_reconciliation(self, record_date: date = None) -> int:
        """
        Run daily reconciliation for all active locked stocks.
        Returns the number of reconciled records.
        """
        if not record_date:
            record_date = date.today()

        active_stocks = self.locked_stock_repo.list_locked_stocks(status='active')
        if not active_stocks:
            logger.info("No active locked stocks found for reconciliation.")
            return 0

        # Try to fetch real-time quotes for intraday tracking
        ts_codes = [ls.code for ls in active_stocks]
        realtime_data, _ = await self.data_manager.get_realtime_quotes(ts_codes=ts_codes)

        reconciled_count = 0
        for ls in active_stocks:
            try:
                close_price = 0.0
                daily_pct_chg = 0.0

                # 1. Fallback to realtime data first if available (latest intraday price)
                if realtime_data and ls.code in realtime_data:
                    close_price = float(realtime_data[ls.code].get('price', 0.0))
                    daily_pct_chg = float(realtime_data[ls.code].get('change_percent', 0.0))

                # 2. If realtime fails, try daily snapshot
                if close_price <= 0:
                    daily_data = self.stock_repo.get_daily_data(ls.code)
                    if daily_data is not None and not daily_data.empty:
                        latest_row = daily_data.iloc[-1]
                        close_price = float(latest_row.get('close', 0.0))
                        daily_pct_chg = float(latest_row.get('pct_chg', 0.0))

                if close_price <= 0:
                    logger.warning(f"No valid price found for {ls.code}")
                    continue

                cumulative_pct_chg = (close_price - ls.buy_price) / ls.buy_price * 100 if ls.buy_price > 0 else 0.0
                market_value = close_price * ls.volume
                pnl_value = (close_price - ls.buy_price) * ls.volume

                self.locked_stock_repo.add_reconciliation(
                    locked_stock_id=ls.id,
                    record_date=record_date,
                    close_price=close_price,
                    daily_pct_chg=daily_pct_chg,
                    cumulative_pct_chg=cumulative_pct_chg,
                    market_value=market_value,
                    pnl_value=pnl_value,
                )
                reconciled_count += 1
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.error(f"Failed to reconcile locked stock {ls.code} on {record_date}: {e}")

        logger.info(f"Successfully reconciled {reconciled_count} active locked stocks.")
        return reconciled_count

    def add_transaction(self, locked_stock_id: int, transaction_type: str, trade_date: datetime, price: float, volume: float, fee: float = 0.0, notes: str = ""):
        return self.locked_stock_repo.add_transaction(
            locked_stock_id=locked_stock_id,
            transaction_type=transaction_type,
            trade_date=trade_date,
            price=price,
            volume=volume,
            fee=fee,
            notes=notes
        )

    def get_transactions(self, locked_stock_id: int):
        return self.locked_stock_repo.get_transactions(locked_stock_id)
