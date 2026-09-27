"""Per-user activity log backed by an isolated user database.

记录用户的浏览历史、搜索行为、操作动作等使用记录，存储在用户专属
SQLite 数据库中，支持跨设备登录时自动同步。

活动类型 (activity_type):
- view_stock      查看个股
- search          搜索
- view_page       页面浏览
- action          操作行为（添加自选、修改设置等）
- alert_trigger   预警触发
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import Column, DateTime, Integer, String, Text, select

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
)


class UserActivityRecord(UserDataBase):
    __tablename__ = "user_activity"

    id = Column(Integer, primary_key=True, autoincrement=True)
    activity_type = Column(String(32), nullable=False, index=True)
    target = Column(String(255), default="")
    title = Column(String(255), default="")
    metadata_json = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class PlatformUserActivityService:
    """读写当前登录用户的活动记录。"""

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    def _publish(self, user_id: int) -> None:
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(domain="activity", version=self.version(user_id))
        )

    def list_recent(
        self,
        user_id: int,
        *,
        limit: int = 100,
        activity_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self.db.session(int(user_id)) as session:
            stmt = select(UserActivityRecord)
            if activity_type:
                stmt = stmt.where(UserActivityRecord.activity_type == activity_type)
            stmt = stmt.order_by(UserActivityRecord.created_at.desc()).limit(limit)
            records = list(session.scalars(stmt).all())
        return [self._serialize(r) for r in records]

    def version(self, user_id: int) -> str:
        """返回活动日志的版本戳（最新记录的 created_at ISO 字符串）。"""
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserActivityRecord).order_by(
                    UserActivityRecord.created_at.desc()
                ).limit(1)
            )
            if record is None:
                return ""
            ts = record.created_at
            return ts.isoformat() if ts else ""

    def add(
        self,
        user_id: int,
        *,
        activity_type: str,
        target: str = "",
        title: str = "",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        activity_type = (activity_type or "").strip()[:32]
        if not activity_type:
            raise ValueError("activity_type 不能为空")
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)[:8000]
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = UserActivityRecord(
                activity_type=activity_type,
                target=(target or "")[:255],
                title=(title or "")[:255],
                metadata_json=meta_json,
            )
            session.add(record)
            session.flush()
            result = self._serialize(record)
        self._publish(user_id)
        return result

    def add_batch(
        self,
        user_id: int,
        items: List[Dict[str, Any]],
    ) -> int:
        """批量写入活动记录，返回成功条数。"""
        count = 0
        with self.db.transaction(int(user_id), immediate=True) as session:
            for item in items:
                atype = str(item.get("activity_type") or "").strip()[:32]
                if not atype:
                    continue
                meta = item.get("metadata")
                meta_json = json.dumps(meta if isinstance(meta, dict) else {}, ensure_ascii=False)[:8000]
                record = UserActivityRecord(
                    activity_type=atype,
                    target=str(item.get("target") or "")[:255],
                    title=str(item.get("title") or "")[:255],
                    metadata_json=meta_json,
                )
                session.add(record)
                count += 1
        self._publish(user_id)
        return count

    def clear(self, user_id: int, *, activity_type: Optional[str] = None) -> int:
        with self.db.transaction(int(user_id), immediate=True) as session:
            stmt = select(UserActivityRecord)
            if activity_type:
                stmt = stmt.where(UserActivityRecord.activity_type == activity_type)
            records = list(session.scalars(stmt).all())
            for r in records:
                session.delete(r)
            count = len(records)
        self._publish(user_id)
        return count

    def _serialize(self, record: UserActivityRecord) -> Dict[str, Any]:
        metadata: Dict[str, Any] = {}
        if record.metadata_json:
            try:
                metadata = json.loads(record.metadata_json)
            except (ValueError, TypeError):
                metadata = {}
        return {
            "id": int(record.id),
            "activity_type": record.activity_type,
            "target": record.target or None,
            "title": record.title or None,
            "metadata": metadata,
            "created_at": record.created_at.isoformat() if record.created_at else None,
        }
