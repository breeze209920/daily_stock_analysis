# -*- coding: utf-8 -*-
"""界面文案覆盖值与版本快照存储层。

默认文案仍保存在前端代码中，这里只持久化后台改写的 override 值，
每次写操作（保存 / 重置 / 回滚）都会追加一份全量快照，便于审计与回滚。
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import delete, func, select

from src.storage import DatabaseManager, UITextOverride, UITextVersion

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = ("zh", "en")
DEFAULT_MAX_VERSIONS = 200

# 写操作串行化：SQLite 本身会锁写，但“读取当前 override → 写版本快照”需要在同一临界区内完成。
_WRITE_LOCK = threading.RLock()


class UITextValidationError(ValueError):
    """Raised when a UI text override payload is invalid."""


def _utc_now_iso() -> str:
    """Return a second-precision UTC ISO timestamp for TEXT columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _empty_entries() -> Dict[str, Dict[str, str]]:
    return {language: {} for language in SUPPORTED_LANGUAGES}


class UITextStore:
    """界面文案 override 与版本历史的持久化入口。"""

    def __init__(
        self,
        db_manager: Optional[DatabaseManager] = None,
        *,
        max_versions: int = DEFAULT_MAX_VERSIONS,
    ):
        self.db = db_manager or DatabaseManager.get_instance()
        self.max_versions = max(1, int(max_versions))

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def get_bundle(self) -> Dict[str, Any]:
        """Return current overrides plus the latest version marker."""
        with self.db.get_session() as session:
            entries = self._load_entries(session)
            latest = self._latest_version(session)
        return {
            "version": int(latest.id) if latest is not None else 0,
            "updated_at": latest.created_at if latest is not None else None,
            "entries": entries,
        }

    def list_versions(self, limit: int = 50) -> Dict[str, Any]:
        """List version records without snapshot bodies."""
        safe_limit = max(1, int(limit))
        with self.db.get_session() as session:
            rows = session.execute(
                select(UITextVersion).order_by(UITextVersion.id.desc()).limit(safe_limit)
            ).scalars().all()
            total = session.execute(select(func.count(UITextVersion.id))).scalar() or 0
        return {
            "items": [self._version_item(row) for row in rows],
            "total": int(total),
        }

    def get_version(self, version_id: int) -> Optional[Dict[str, Any]]:
        """Return one version record including its full snapshot."""
        with self.db.get_session() as session:
            row = session.get(UITextVersion, int(version_id))
            if row is None:
                return None
            item = self._version_item(row)
            item["snapshot"] = self._parse_snapshot(row.snapshot)
            return item

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def save_entries(
        self,
        items: Sequence[Dict[str, Any]],
        *,
        operator: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upsert overrides; an empty ``text`` resets that key."""
        normalized = self._normalize_items(items)
        with _WRITE_LOCK:
            with self.db.session_scope() as session:
                now = _utc_now_iso()
                for key, language, text in normalized:
                    if text == "":
                        session.execute(
                            delete(UITextOverride).where(
                                UITextOverride.key == key,
                                UITextOverride.language == language,
                            )
                        )
                        continue
                    row = session.execute(
                        select(UITextOverride).where(
                            UITextOverride.key == key,
                            UITextOverride.language == language,
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        session.add(
                            UITextOverride(
                                key=key,
                                language=language,
                                text=text,
                                updated_at=now,
                                updated_by=operator,
                            )
                        )
                    else:
                        row.text = text
                        row.updated_at = now
                        row.updated_by = operator
                version, created_at = self._record_version(
                    session,
                    operator=operator,
                    summary=summary,
                )
        return {"version": version, "updated_at": created_at}

    def reset_entries(
        self,
        keys: Sequence[str],
        *,
        operator: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Delete overrides for the given keys so defaults apply again."""
        normalized_keys = self._normalize_keys(keys)
        with _WRITE_LOCK:
            with self.db.session_scope() as session:
                if normalized_keys:
                    session.execute(
                        delete(UITextOverride).where(UITextOverride.key.in_(normalized_keys))
                    )
                version, created_at = self._record_version(
                    session,
                    operator=operator,
                    summary=summary,
                )
        return {"version": version, "updated_at": created_at}

    def restore_version(
        self,
        version_id: int,
        *,
        operator: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Replace current overrides with the snapshot of ``version_id``."""
        with _WRITE_LOCK:
            with self.db.session_scope() as session:
                source = session.get(UITextVersion, int(version_id))
                if source is None:
                    return None
                entries = self._parse_snapshot(source.snapshot)
                now = _utc_now_iso()
                session.execute(delete(UITextOverride))
                for language, values in entries.items():
                    for key, text in values.items():
                        session.add(
                            UITextOverride(
                                key=key,
                                language=language,
                                text=text,
                                updated_at=now,
                                updated_by=operator,
                            )
                        )
                version, created_at = self._record_version(
                    session,
                    operator=operator,
                    summary=summary or f"Restore from version {int(version_id)}",
                )
        return {
            "version": version,
            "updated_at": created_at,
            "source_version": int(version_id),
        }

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _load_entries(self, session) -> Dict[str, Dict[str, str]]:
        entries = _empty_entries()
        rows = session.execute(select(UITextOverride)).scalars().all()
        for row in rows:
            entries.setdefault(row.language, {})[row.key] = row.text
        return entries

    def _latest_version(self, session) -> Optional[UITextVersion]:
        return session.execute(
            select(UITextVersion).order_by(UITextVersion.id.desc()).limit(1)
        ).scalar_one_or_none()

    def _record_version(
        self,
        session,
        *,
        operator: Optional[str],
        summary: Optional[str],
    ) -> tuple[int, str]:
        session.flush()
        entries = self._load_entries(session)
        created_at = _utc_now_iso()
        version_row = UITextVersion(
            created_at=created_at,
            operator=operator,
            summary=summary,
            snapshot=json.dumps(entries, ensure_ascii=False, sort_keys=True),
        )
        session.add(version_row)
        session.flush()
        self._prune_versions(session)
        return int(version_row.id), created_at

    def _prune_versions(self, session) -> None:
        keep_ids = session.execute(
            select(UITextVersion.id).order_by(UITextVersion.id.desc()).limit(self.max_versions)
        ).scalars().all()
        if not keep_ids:
            return
        session.execute(
            delete(UITextVersion).where(UITextVersion.id.notin_(list(keep_ids)))
        )

    def _version_item(self, row: UITextVersion) -> Dict[str, Any]:
        entries = self._parse_snapshot(row.snapshot)
        return {
            "id": int(row.id),
            "created_at": row.created_at,
            "operator": row.operator,
            "summary": row.summary,
            "changed_keys_count": sum(len(values) for values in entries.values()),
        }

    @staticmethod
    def _parse_snapshot(raw: Optional[str]) -> Dict[str, Dict[str, str]]:
        try:
            payload = json.loads(raw or "{}")
        except (TypeError, ValueError):
            logger.warning("界面文案版本快照无法解析，按空快照处理")
            payload = {}
        entries = _empty_entries()
        if not isinstance(payload, dict):
            return entries
        for language, values in payload.items():
            if language not in SUPPORTED_LANGUAGES or not isinstance(values, dict):
                continue
            entries[language] = {
                str(key): str(text)
                for key, text in values.items()
                if isinstance(text, str) and text != ""
            }
        return entries

    @staticmethod
    def _normalize_items(items: Iterable[Dict[str, Any]]) -> List[tuple[str, str, str]]:
        # 同一批次里重复的 (key, language) 以最后一条为准，避免同键写入两次。
        normalized: Dict[tuple[str, str], str] = {}
        for item in items:
            key = str(item.get("key") or "").strip()
            language = str(item.get("language") or "").strip().lower()
            text = item.get("text")
            if not key:
                raise UITextValidationError("UI text key is required")
            if language not in SUPPORTED_LANGUAGES:
                raise UITextValidationError(f"Unsupported UI text language: {language}")
            if not isinstance(text, str):
                raise UITextValidationError("UI text value must be a string")
            normalized[(key, language)] = text
        return [(key, language, text) for (key, language), text in normalized.items()]

    @staticmethod
    def _normalize_keys(keys: Iterable[str]) -> List[str]:
        normalized: List[str] = []
        seen = set()
        for key in keys:
            value = str(key or "").strip()
            if not value or value in seen:
                continue
            seen.add(value)
            normalized.append(value)
        return normalized
