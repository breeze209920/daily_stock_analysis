# -*- coding: utf-8 -*-
"""
===================================
Watchlist Sync Service
===================================

This module handles syncing Watchlist stocks to a virtual Portfolio account.
This ensures that Watchlist stocks receive the same real-time monitoring 
and alerts as normal portfolio positions.
"""

import logging
from datetime import date
from typing import Optional

from src.repositories.portfolio_repo import PortfolioRepository
from src.storage import DatabaseManager

logger = logging.getLogger(__name__)

SYSTEM_WATCHLIST_OWNER_ID = "system_watchlist"
SYSTEM_WATCHLIST_ACCOUNT_NAME = "自选股 (Watchlist)"


class WatchlistSyncService:
    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()
        self.portfolio_repo = PortfolioRepository(self.db)
        self._virtual_account_id: Optional[int] = None

    def _ensure_virtual_account(self) -> int:
        if self._virtual_account_id is not None:
            return self._virtual_account_id

        accounts = self.portfolio_repo.list_accounts(include_inactive=False)
        for acc in accounts:
            if acc.owner_id == SYSTEM_WATCHLIST_OWNER_ID:
                self._virtual_account_id = acc.id
                return acc.id

        # Create the virtual account if it doesn't exist
        logger.info("Creating system Watchlist virtual portfolio account...")
        acc = self.portfolio_repo.create_account(
            name=SYSTEM_WATCHLIST_ACCOUNT_NAME,
            broker="system",
            market="all",
            base_currency="CNY",
            owner_id=SYSTEM_WATCHLIST_OWNER_ID,
        )
        self._virtual_account_id = acc.id
        return acc.id

    def sync_upsert(self, symbol: str, buy_price: Optional[float] = None) -> None:
        """
        Sync a watchlist upsert to the virtual portfolio account.
        This adds a nominal 1.0 quantity trade.
        """
        try:
            account_id = self._ensure_virtual_account()
            trade_uid = f"watchlist_{symbol}"

            # Use provided buy price or 0 as nominal cost
            price = float(buy_price) if buy_price is not None else 0.0

            # Check if trade already exists
            if self.portfolio_repo.has_trade_uid(account_id, trade_uid):
                # Update logic if we wanted to change cost, but for now we'll just keep it simple
                pass
            else:
                self.portfolio_repo.add_trade(
                    account_id=account_id,
                    trade_date=date.today(),
                    symbol=symbol.upper(),
                    side="buy",
                    quantity=1.0,
                    price=price,
                    commission=0.0,
                    tax=0.0,
                    currency="CNY", # nominal
                    uid=trade_uid
                )
                logger.info(f"Synced {symbol} to Watchlist virtual account.")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"Failed to sync {symbol} to watchlist virtual account: {e}")

    def sync_delete(self, symbol: str) -> None:
        """
        Sync a watchlist delete to the virtual portfolio account.
        This adds a sell trade to clear the position.
        """
        try:
            account_id = self._ensure_virtual_account()

            # Find the buy trade to figure out if we hold it
            trades = self.portfolio_repo.list_trades(account_id, date.today())
            holdings = 0.0
            for t in trades:
                if t.symbol == symbol.upper():
                    if t.side == "buy":
                        holdings += t.quantity
                    else:
                        holdings -= t.quantity

            if holdings > 0:
                trade_uid = f"watchlist_sell_{symbol}_{date.today().isoformat()}"
                self.portfolio_repo.add_trade(
                    account_id=account_id,
                    trade_date=date.today(),
                    symbol=symbol.upper(),
                    side="sell",
                    quantity=holdings,
                    price=0.0,
                    commission=0.0,
                    tax=0.0,
                    currency="CNY",
                    uid=trade_uid
                )
                logger.info(f"Removed {symbol} from Watchlist virtual account.")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"Failed to sync delete for {symbol}: {e}")
