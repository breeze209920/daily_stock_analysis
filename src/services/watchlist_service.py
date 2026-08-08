# -*- coding: utf-8 -*-
"""Watchlist service -- 用户股票关注/特别关注管理。"""

from __future__ import annotations

import logging
from datetime import timezone, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from src.storage import DatabaseManager, StockWatchlist
from src.services.watchlist_sync import WatchlistSyncService

logger = logging.getLogger(__name__)

VALID_LEVELS = {"watch", "special"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _row_to_dict(row: StockWatchlist) -> Dict[str, Any]:
    return {
        "id": row.id,
        "symbol": row.symbol,
        "market": row.market,
        "level": row.level,
        "buy_price": row.buy_price,
        "n1_info": row.n1_info,
        "n2_info": row.n2_info,
        "note": row.note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class WatchlistService:
    """业务逻辑：管理 stock_watchlist 表。"""

    def __init__(self, db_manager=None):
        self.db = db_manager or DatabaseManager.get_instance()
        self.sync_service = WatchlistSyncService(self.db)

    def list_all(self) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            stmt = select(StockWatchlist).order_by(
                StockWatchlist.level.desc(),
                StockWatchlist.symbol.asc(),
            )
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def get(self, symbol: str) -> Optional[Dict[str, Any]]:
        symbol = symbol.strip().upper()
        with self.db.get_session() as session:
            row = session.execute(
                select(StockWatchlist).where(StockWatchlist.symbol == symbol)
            ).scalar_one_or_none()
            return _row_to_dict(row) if row else None

    def upsert(self, *, symbol: str, level: str = "watch", market=None,
               buy_price=None, n1_info=None, n2_info=None, note=None) -> Dict[str, Any]:
        symbol = symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol 不能为空")
        if level not in VALID_LEVELS:
            raise ValueError(f"level 无效：{level}，合法值：{VALID_LEVELS}")

        with self.db.get_session() as session:
            row = session.execute(
                select(StockWatchlist).where(StockWatchlist.symbol == symbol)
            ).scalar_one_or_none()
            now = _utc_now()
            if row is None:
                row = StockWatchlist(
                    symbol=symbol, market=market, level=level,
                    buy_price=buy_price, n1_info=n1_info, n2_info=n2_info,
                    note=note, created_at=now, updated_at=now,
                )
                session.add(row)
            else:
                row.level = level
                row.updated_at = now
                if market is not None:
                    row.market = market
                if buy_price is not None:
                    row.buy_price = buy_price
                if n1_info is not None:
                    row.n1_info = n1_info
                if n2_info is not None:
                    row.n2_info = n2_info
                if note is not None:
                    row.note = note
            session.commit()
            session.refresh(row)

            # Sync to Virtual Portfolio Account
            self.sync_service.sync_upsert(symbol, buy_price=buy_price)

            return _row_to_dict(row)

    def patch(self, symbol: str, *, level=None, market=None, buy_price=None,
              clear_buy_price: bool = False, n1_info=None, n2_info=None,
              note=None) -> Optional[Dict[str, Any]]:
        symbol = symbol.strip().upper()
        if level is not None and level not in VALID_LEVELS:
            raise ValueError(f"level 无效：{level}")
        with self.db.get_session() as session:
            row = session.execute(
                select(StockWatchlist).where(StockWatchlist.symbol == symbol)
            ).scalar_one_or_none()
            if row is None:
                return None
            now = _utc_now()
            row.updated_at = now
            if level is not None:
                row.level = level
            if market is not None:
                row.market = market
            if clear_buy_price:
                row.buy_price = None
            elif buy_price is not None:
                row.buy_price = buy_price
            if n1_info is not None:
                row.n1_info = n1_info
            if n2_info is not None:
                row.n2_info = n2_info
            if note is not None:
                row.note = note
            session.commit()
            session.refresh(row)

            # Sync to Virtual Portfolio Account
            self.sync_service.sync_upsert(symbol, buy_price=row.buy_price)

            return _row_to_dict(row)

    def delete(self, symbol: str) -> bool:
        symbol = symbol.strip().upper()
        with self.db.get_session() as session:
            row = session.execute(
                select(StockWatchlist).where(StockWatchlist.symbol == symbol)
            ).scalar_one_or_none()
            if row is None:
                return False
            session.delete(row)
            session.commit()

            # Sync to Virtual Portfolio Account
            self.sync_service.sync_delete(symbol)

            return True
