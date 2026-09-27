"""Per-user watchlist backed by an isolated user database.

每个平台用户拥有独立的监控列表（自选股 / 特别关注），存储在该用户
专属的 SQLite 数据库中，实现跨设备登录时的自动同步。

与全局 /api/v1/watchlist（管理员级）的区别：
- 本服务面向普通登录用户，按 user_id 隔离
- 每条记录带 updated_at，供跨端版本比对
- 支持按 level 分组（watch / special）
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, select

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
)


class UserWatchlistRecord(UserDataBase):
    __tablename__ = "user_watchlist"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(32), nullable=False, unique=True, index=True)
    market = Column(String(16), default="")
    level = Column(String(16), nullable=False, default="watch", index=True)
    buy_price = Column(Float, nullable=True)
    n1_info = Column(String(255), default="")
    n2_info = Column(String(255), default="")
    note = Column(Text, default="")
    pinned = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
        index=True,
    )


class PlatformUserWatchlistService:
    """读写当前登录用户的监控列表，数据存储在用户专属数据库中。"""

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    def _publish(self, user_id: int, version: str) -> None:
        """通知该用户的其他设备：watchlist 已变更。"""
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(domain="watchlist", version=version)
        )

    def list_all(self, user_id: int) -> List[Dict[str, Any]]:
        with self.db.session(int(user_id)) as session:
            records = list(
                session.scalars(
                    select(UserWatchlistRecord).order_by(
                        UserWatchlistRecord.pinned.desc(),
                        UserWatchlistRecord.updated_at.desc(),
                    )
                ).all()
            )
        return [self._serialize(r) for r in records]

    def version(self, user_id: int) -> str:
        """返回该用户监控列表的版本戳（最大 updated_at 的 ISO 字符串）。"""
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserWatchlistRecord).order_by(
                    UserWatchlistRecord.updated_at.desc()
                ).limit(1)
            )
            if record is None:
                return ""
            ts = record.updated_at
            return ts.isoformat() if ts else ""

    def upsert(
        self,
        user_id: int,
        *,
        symbol: str,
        level: str = "watch",
        market: Optional[str] = None,
        buy_price: Optional[float] = None,
        n1_info: Optional[str] = None,
        n2_info: Optional[str] = None,
        note: Optional[str] = None,
        pinned: Optional[bool] = None,
    ) -> Dict[str, Any]:
        symbol = (symbol or "").strip().upper()
        if not symbol:
            raise ValueError("symbol 不能为空")
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.scalar(
                select(UserWatchlistRecord).where(UserWatchlistRecord.symbol == symbol)
            )
            if record is None:
                record = UserWatchlistRecord(
                    symbol=symbol,
                    level=level or "watch",
                    market=market or "",
                    buy_price=buy_price,
                    n1_info=n1_info or "",
                    n2_info=n2_info or "",
                    note=note or "",
                    pinned=bool(pinned) if pinned is not None else False,
                )
                session.add(record)
            else:
                if level:
                    record.level = level
                if market is not None:
                    record.market = market
                if buy_price is not None:
                    record.buy_price = buy_price
                if n1_info is not None:
                    record.n1_info = n1_info
                if n2_info is not None:
                    record.n2_info = n2_info
                if note is not None:
                    record.note = note
                if pinned is not None:
                    record.pinned = pinned
                record.updated_at = utcnow_naive()
            session.flush()
            result = self._serialize(record)
        self._publish(user_id, self.version(user_id))
        return result

    def patch(
        self,
        user_id: int,
        symbol: str,
        *,
        level: Optional[str] = None,
        market: Optional[str] = None,
        buy_price: Optional[float] = None,
        clear_buy_price: bool = False,
        n1_info: Optional[str] = None,
        n2_info: Optional[str] = None,
        note: Optional[str] = None,
        pinned: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        symbol = (symbol or "").strip().upper()
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.scalar(
                select(UserWatchlistRecord).where(UserWatchlistRecord.symbol == symbol)
            )
            if record is None:
                return None
            if level is not None:
                record.level = level
            if market is not None:
                record.market = market
            if buy_price is not None:
                record.buy_price = buy_price
            elif clear_buy_price:
                record.buy_price = None
            if n1_info is not None:
                record.n1_info = n1_info
            if n2_info is not None:
                record.n2_info = n2_info
            if note is not None:
                record.note = note
            if pinned is not None:
                record.pinned = pinned
            record.updated_at = utcnow_naive()
            session.flush()
            result = self._serialize(record)
        self._publish(user_id, self.version(user_id))
        return result

    def delete(self, user_id: int, symbol: str) -> bool:
        symbol = (symbol or "").strip().upper()
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.scalar(
                select(UserWatchlistRecord).where(UserWatchlistRecord.symbol == symbol)
            )
            if record is None:
                return False
            session.delete(record)
        self._publish(user_id, self.version(user_id))
        return True

    def clear(self, user_id: int) -> int:
        with self.db.transaction(int(user_id), immediate=True) as session:
            records = list(session.scalars(select(UserWatchlistRecord)).all())
            for r in records:
                session.delete(r)
            count = len(records)
        self._publish(user_id, self.version(user_id))
        return count

    def _serialize(self, record: UserWatchlistRecord) -> Dict[str, Any]:
        return {
            "id": int(record.id),
            "symbol": record.symbol,
            "market": record.market or None,
            "level": record.level,
            "buy_price": record.buy_price,
            "n1_info": record.n1_info or None,
            "n2_info": record.n2_info or None,
            "note": record.note or None,
            "pinned": bool(record.pinned),
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        }
