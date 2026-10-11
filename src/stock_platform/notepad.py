"""独立记事本：纯文字笔记，按登录用户隔离，随账号跨设备同步。

与「资讯速记」（截图 / 网页抓取 / OCR）分开：记事本只存标题 + 正文 + 置顶，
不带附件，交互也更轻——随手记、随手改、随手删。

落库口径与其它 per-user 数据一致：
  - 数据行落在该用户的独立 SQLite（``UserDataBase`` / ``<storage_key>.db``）；
  - 变更通过既有 ``SyncEventHub``（``domain="notepad"``）推给同账号其它设备，
    没有另起一套同步；
  - ``UserDataBase.metadata.create_all`` 建引擎时自动补齐新表，老库不需要手工迁移。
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

#: 单条笔记的字段上限（标题截断、正文按 TEXT 存，不设限）。
TITLE_MAX = 200
#: 列表一次最多返回多少条。
LIST_LIMIT_MAX = 500


class UserNotepadNote(UserDataBase):
    __tablename__ = "user_notepad_notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(TITLE_MAX), default="")
    content = Column(Text, default="")
    #: 置顶：0/1，列表排序时排在最前。
    pinned = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False, index=True
    )


class PlatformUserNotepadService:
    """记事本服务：所有读写都带 user_id，天然按账号隔离。"""

    domain = "notepad"

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    # ── 同步 ────────────────────────────────────────────────────────────────
    def _publish(self, user_id: int) -> None:
        SyncEventHub.get_instance().publish(
            int(user_id), SyncEvent(self.domain, self.version(user_id))
        )

    def version(self, user_id: int) -> str:
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserNotepadNote).order_by(UserNotepadNote.updated_at.desc()).limit(1)
            )
        if record is None or record.updated_at is None:
            return ""
        return record.updated_at.isoformat()

    # ── 增删查改 ────────────────────────────────────────────────────────────
    def create(
        self,
        user_id: int,
        *,
        title: Optional[str] = None,
        content: Optional[str] = None,
        pinned: bool = False,
    ) -> Dict[str, Any]:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = UserNotepadNote(
                title=(title or "")[:TITLE_MAX],
                content=content or "",
                pinned=1 if pinned else 0,
            )
            session.add(record)
            session.flush()
            payload = self._serialize(record)
        self._publish(user_id)
        return payload

    def list_all(self, user_id: int, *, keyword: str = "", limit: int = LIST_LIMIT_MAX) -> List[Dict[str, Any]]:
        keyword = (keyword or "").strip().lower()
        with self.db.session(int(user_id)) as session:
            records = list(
                session.scalars(
                    select(UserNotepadNote)
                    .order_by(
                        UserNotepadNote.pinned.desc(),
                        UserNotepadNote.updated_at.desc(),
                    )
                    .limit(max(1, min(int(limit), LIST_LIMIT_MAX)))
                ).all()
            )
        out = [self._serialize(r) for r in records]
        if keyword:
            out = [
                note
                for note in out
                if keyword in (note.get("title") or "").lower()
                or keyword in (note.get("content") or "").lower()
            ]
        return out

    def get(self, user_id: int, note_id: int) -> Optional[Dict[str, Any]]:
        with self.db.session(int(user_id)) as session:
            record = session.get(UserNotepadNote, int(note_id))
            return self._serialize(record) if record else None

    def update(
        self,
        user_id: int,
        note_id: int,
        *,
        title: Optional[str] = None,
        content: Optional[str] = None,
        pinned: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNotepadNote, int(note_id))
            if record is None:
                return None
            if title is not None:
                record.title = title[:TITLE_MAX]
            if content is not None:
                record.content = content
            if pinned is not None:
                record.pinned = 1 if pinned else 0
            record.updated_at = utcnow_naive()
            session.flush()
            payload = self._serialize(record)
        self._publish(user_id)
        return payload

    def delete(self, user_id: int, note_id: int) -> bool:
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserNotepadNote, int(note_id))
            if record is None:
                return False
            session.delete(record)
        self._publish(user_id)
        return True

    def clear(self, user_id: int) -> int:
        with self.db.transaction(int(user_id), immediate=True) as session:
            records = list(session.scalars(select(UserNotepadNote)).all())
            for record in records:
                session.delete(record)
            count = len(records)
        self._publish(user_id)
        return count

    @staticmethod
    def _serialize(record: UserNotepadNote) -> Dict[str, Any]:
        return {
            "id": int(record.id),
            "title": record.title or "",
            "content": record.content or "",
            "pinned": bool(record.pinned),
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        }
