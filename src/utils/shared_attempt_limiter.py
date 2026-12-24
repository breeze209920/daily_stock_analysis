# -*- coding: utf-8 -*-
"""跨进程共享的登录尝试滑动窗口限流器（SQLite 后端）。

背景（报告 P1-7）：``api/v1/endpoints/platform_auth.py`` 的 ``_attempts``
是进程内字典，多进程部署（如 ``server.py`` 与 ``main.py --serve-only`` 并存）
或进程重启后失效，攻击者可绕过 429 限流。本模块把滑动窗口计数落到 SQLite
文件，通过 ``BEGIN IMMEDIATE`` 原子事务保证并发安全，多个进程共享同一份计数。

设计取舍：
- 默认关闭（``AUTH_RATE_LIMIT_SHARED=true`` 显式开启），保持单进程部署与
  既有进程内限流单测的行为完全不变；
- SQLite 不可用时 ``allow()`` 返回 ``None``，调用方降级到进程内内存限流，
  绝不因限流组件故障导致登录接口 500；
- 惰性全局清扫过期行，避免 bucket key（IP 外部可控）无限增长。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from typing import Callable, Optional

from src.db.sqlite_connect import connect_sqlite

logger = logging.getLogger(__name__)

_SWEEP_INTERVAL = 300.0
_BUSY_TIMEOUT_MS = 3000
_MAX_RETRIES = 3


class SharedAttemptLimiter:
    """基于 SQLite 的跨进程滑动窗口计数器。"""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or os.getenv("AUTH_RATE_LIMIT_DB") or "data/auth_attempts.db"
        self._lock = threading.Lock()
        self._last_sweep = 0.0
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = connect_sqlite(
            self.db_path,
            timeout=_BUSY_TIMEOUT_MS / 1000.0,
            pragmas=(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}",),
            ensure_parent=True,
        )
        # 关闭隐式事务管理，由 allow() 显式 BEGIN IMMEDIATE / COMMIT 保证原子性。
        conn.isolation_level = None
        return conn

    def _ensure_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS auth_attempts ("
                "  bucket TEXT NOT NULL, ts REAL NOT NULL)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_auth_attempts_bucket_ts "
                "ON auth_attempts (bucket, ts)"
            )

    def allow(
        self,
        key: str,
        *,
        limit: int = 10,
        window_sec: float = 60.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> Optional[bool]:
        """记录一次尝试并返回是否允许；后端不可用时返回 ``None``（降级）。"""
        now = (clock or time.time)()
        cutoff = now - window_sec
        for attempt in range(_MAX_RETRIES + 1):
            try:
                with closing(self._connect()) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        "DELETE FROM auth_attempts WHERE bucket=? AND ts<=?",
                        (key, cutoff),
                    )
                    (count,) = conn.execute(
                        "SELECT COUNT(*) FROM auth_attempts WHERE bucket=?", (key,)
                    ).fetchone()
                    allowed = count < limit
                    if allowed:
                        conn.execute(
                            "INSERT INTO auth_attempts (bucket, ts) VALUES (?, ?)",
                            (key, now),
                        )
                    self._maybe_sweep(conn, now, cutoff)
                    conn.execute("COMMIT")
                    return allowed
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt >= _MAX_RETRIES:
                    logger.debug("共享登录限流不可用，降级到进程内内存: %s", exc)
                    return None
                time.sleep(0.02 * (2 ** attempt))
            except (sqlite3.Error, OSError) as exc:
                logger.debug("共享登录限流不可用，降级到进程内内存: %s", exc)
                return None
        return None

    def _maybe_sweep(self, conn: sqlite3.Connection, now: float, cutoff: float) -> None:
        if now - self._last_sweep < _SWEEP_INTERVAL:
            return
        with self._lock:
            if now - self._last_sweep < _SWEEP_INTERVAL:
                return
            self._last_sweep = now
            conn.execute("DELETE FROM auth_attempts WHERE ts<=?", (cutoff,))


_shared_limiter: Optional[SharedAttemptLimiter] = None
_shared_limiter_lock = threading.Lock()


def get_shared_attempt_limiter() -> Optional[SharedAttemptLimiter]:
    """按 ``AUTH_RATE_LIMIT_SHARED=true`` 惰性返回共享限流器。"""
    if os.getenv("AUTH_RATE_LIMIT_SHARED", "false").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        return None
    global _shared_limiter
    if _shared_limiter is None:
        with _shared_limiter_lock:
            if _shared_limiter is None:
                try:
                    _shared_limiter = SharedAttemptLimiter()
                except (sqlite3.Error, OSError) as exc:
                    logger.debug("共享登录限流初始化失败，降级到进程内内存: %s", exc)
                    return None
    return _shared_limiter
