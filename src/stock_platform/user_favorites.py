"""Per-user favorites (收藏) backed by an isolated user database.

与 watchlist 的区别：
- watchlist 是"实时监控"列表（T0 矩阵）
- favorites 是"收藏"列表，用于长期保存感兴趣的个股，可带标签/分组
两者都按用户隔离，支持跨设备同步。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import Column, DateTime, Integer, String, Text, select

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
)


class UserFavoriteRecord(UserDataBase):
    __tablename__ = "user_favorites"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(32), nullable=False, unique=True, index=True)
    name = Column(String(128), default="")
    tags = Column(String(512), default="")
    note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False, index=True
    )


class PlatformUserFavoritesService:
    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    def _publish(self, user_id: int) -> None:
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(domain="favorites", version=self.version(user_id))
        )

    def list_all(self, user_id: int) -> List[Dict[str, Any]]:
        with self.db.session(int(user_id)) as session:
            records = list(
                session.scalars(
                    select(UserFavoriteRecord).order_by(
                        UserFavoriteRecord.updated_at.desc()
                    )
                ).all()
            )
        return [self._serialize(r) for r in records]

    def version(self, user_id: int) -> str:
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserFavoriteRecord).order_by(
                    UserFavoriteRecord.updated_at.desc()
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
        name: Optional[str] = None,
        tags: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        symbol = (symbol or "").strip().upper()
        if not symbol:
            raise ValueError("symbol 不能为空")
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.scalar(
                select(UserFavoriteRecord).where(UserFavoriteRecord.symbol == symbol)
            )
            if record is None:
                record = UserFavoriteRecord(
                    symbol=symbol,
                    name=name or "",
                    tags=tags or "",
                    note=note or "",
                )
                session.add(record)
            else:
                if name is not None:
                    record.name = name
                if tags is not None:
                    record.tags = tags
                if note is not None:
                    record.note = note
                record.updated_at = utcnow_naive()
            session.flush()
            result = self._serialize(record)
        self._publish(user_id)
        return result

    def delete(self, user_id: int, symbol: str) -> bool:
        symbol = (symbol or "").strip().upper()
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.scalar(
                select(UserFavoriteRecord).where(UserFavoriteRecord.symbol == symbol)
            )
            if record is None:
                return False
            session.delete(record)
        self._publish(user_id)
        return True

    def clear(self, user_id: int) -> int:
        with self.db.transaction(int(user_id), immediate=True) as session:
            records = list(session.scalars(select(UserFavoriteRecord)).all())
            for r in records:
                session.delete(r)
            count = len(records)
        self._publish(user_id)
        return count

    def _serialize(self, record: UserFavoriteRecord) -> Dict[str, Any]:
        return {
            "id": int(record.id),
            "symbol": record.symbol,
            "name": record.name or None,
            "tags": record.tags or None,
            "note": record.note or None,
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        }
