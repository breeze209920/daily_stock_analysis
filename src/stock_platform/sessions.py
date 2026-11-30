"""Database-backed concurrent platform sessions with per-account limits."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Optional

from sqlalchemy import func, select, update

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    PlatformSession,
    PlatformUserSessionLimit,
    utcnow_naive,
)
from src.stock_platform.security import SESSION_TTL_SECONDS

MIN_SESSIONS = 1
MAX_SESSIONS = 20
DEFAULT_SESSIONS = 1

# 会话被判定为“在线”所需的最近心跳窗口（秒）。
# 浏览器端约每 5s、桌面端约每 30s 上报一次心跳，窗口需容忍少量丢包。
SESSION_ONLINE_WINDOW_SECONDS = 120


def normalize_session_limit(value: object) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = DEFAULT_SESSIONS
    return max(MIN_SESSIONS, min(MAX_SESSIONS, count))


class PlatformSessionService:
    """Create and validate independent sessions for one platform account."""

    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()

    def start_session(
        self,
        *,
        user_id: int,
        token_version: int,
        machine_code: str = "",
        max_sessions: object = DEFAULT_SESSIONS,
        ttl_seconds: int = SESSION_TTL_SECONDS,
    ) -> str:
        """Create a session and revoke the oldest sessions beyond the limit."""
        allowed = normalize_session_limit(max_sessions)
        now = utcnow_naive()
        expires_at = now + timedelta(seconds=max(60, int(ttl_seconds)))
        session_id = secrets.token_urlsafe(24)

        with self.db.transaction(immediate=True) as session:
            active = list(
                session.scalars(
                    select(PlatformSession)
                    .where(
                        PlatformSession.user_id == int(user_id),
                        PlatformSession.revoked_at.is_(None),
                        PlatformSession.expires_at > now,
                    )
                    .order_by(
                        PlatformSession.created_at.asc(),
                        PlatformSession.session_id.asc(),
                    )
                )
            )
            keep = max(0, allowed - 1)
            if len(active) > keep:
                for existing in active[: len(active) - keep]:
                    existing.revoked_at = now
                    existing.revoked_reason = "session_limit"
            session.add(
                PlatformSession(
                    session_id=session_id,
                    user_id=int(user_id),
                    token_version=int(token_version),
                    machine_code=str(machine_code or "").strip()[:255],
                    created_at=now,
                    last_seen_at=now,
                    expires_at=expires_at,
                )
            )
        return session_id

    def validate(
        self,
        *,
        session_id: str,
        user_id: int,
        token_version: int,
    ) -> bool:
        clean_session_id = str(session_id or "").strip()
        if not clean_session_id:
            return False
        now = utcnow_naive()
        with self.db.session() as session:
            row = session.get(PlatformSession, clean_session_id)
            return bool(
                row
                and int(row.user_id) == int(user_id)
                and int(row.token_version) == int(token_version)
                and row.revoked_at is None
                and row.expires_at > now
            )

    def has_active_sessions(
        self,
        *,
        user_id: int,
        token_version: int | None = None,
    ) -> bool:
        return self.active_session_count(
            user_id=user_id,
            token_version=token_version,
        ) > 0

    def active_session_count(
        self,
        *,
        user_id: int,
        token_version: int | None = None,
    ) -> int:
        now = utcnow_naive()
        with self.db.session() as session:
            statement = select(func.count(PlatformSession.session_id)).where(
                PlatformSession.user_id == int(user_id),
                PlatformSession.revoked_at.is_(None),
                PlatformSession.expires_at > now,
            )
            if token_version is not None:
                statement = statement.where(
                    PlatformSession.token_version == int(token_version)
                )
            return int(session.scalar(statement) or 0)

    def session_limit_override(self, *, user_id: int) -> int | None:
        """Return the locally stored session limit, or None when not overridden."""
        with self.db.session() as session:
            row = session.get(PlatformUserSessionLimit, int(user_id))
            if row is None:
                return None
            return normalize_session_limit(row.max_sessions)

    def set_session_limit_override(self, *, user_id: int, max_sessions: object) -> int:
        """Upsert and return the normalized local session limit for one account."""
        limit = normalize_session_limit(max_sessions)
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            row = session.get(PlatformUserSessionLimit, int(user_id))
            if row is None:
                session.add(
                    PlatformUserSessionLimit(
                        user_id=int(user_id),
                        max_sessions=limit,
                        updated_at=now,
                    )
                )
            else:
                row.max_sessions = limit
                row.updated_at = now
        return limit

    def online_session_count(
        self,
        *,
        user_id: int,
        token_version: int | None = None,
    ) -> int:
        """统计仍在心跳（真正在线）的会话数。

        会话有效期（expires_at）长达 7 天，会员关闭客户端后会话不会立即失效；
        仅凭 expires_at 判断会导致离线会员长期显示“在线”。因此只统计最近
        SESSION_ONLINE_WINDOW_SECONDS 秒内仍有心跳的会话。
        """
        now = utcnow_naive()
        online_since = now - timedelta(seconds=SESSION_ONLINE_WINDOW_SECONDS)
        with self.db.session() as session:
            statement = select(func.count(PlatformSession.session_id)).where(
                PlatformSession.user_id == int(user_id),
                PlatformSession.revoked_at.is_(None),
                PlatformSession.expires_at > now,
                PlatformSession.last_seen_at >= online_since,
            )
            if token_version is not None:
                statement = statement.where(
                    PlatformSession.token_version == int(token_version)
                )
            return int(session.scalar(statement) or 0)

    def touch(
        self,
        *,
        session_id: str,
        user_id: int,
        token_version: int,
    ) -> bool:
        clean_session_id = str(session_id or "").strip()
        if not clean_session_id:
            return False
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            result = session.execute(
                update(PlatformSession)
                .where(
                    PlatformSession.session_id == clean_session_id,
                    PlatformSession.user_id == int(user_id),
                    PlatformSession.token_version == int(token_version),
                    PlatformSession.revoked_at.is_(None),
                    PlatformSession.expires_at > now,
                )
                .values(last_seen_at=now)
                .execution_options(synchronize_session=False)
            )
            return bool(result.rowcount)

    def revoke(
        self,
        *,
        session_id: str,
        reason: str = "logout",
    ) -> bool:
        clean_session_id = str(session_id or "").strip()
        if not clean_session_id:
            return False
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            row = session.get(PlatformSession, clean_session_id)
            if row is None or row.revoked_at is not None:
                return False
            row.revoked_at = now
            row.revoked_reason = str(reason or "logout")[:64]
            return True

    def revoke_all(
        self,
        *,
        user_id: int,
        reason: str = "revoked",
    ) -> int:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            rows = list(
                session.scalars(
                    select(PlatformSession).where(
                        PlatformSession.user_id == int(user_id),
                        PlatformSession.revoked_at.is_(None),
                    )
                )
            )
            for row in rows:
                row.revoked_at = now
                row.revoked_reason = str(reason or "revoked")[:64]
            return len(rows)
