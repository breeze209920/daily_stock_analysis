# -*- coding: utf-8 -*-
"""SQLite 共享写锁重试工具。

``src/storage.py`` 的分析主库写入路径早已实现「锁等待 + 指数退避重试」，但
``StockPlatformDatabase`` / ``SimTradingDatabase`` 这类自带引擎的 ``BEGIN IMMEDIATE``
没有重试：一旦与分析主库的长事务写锁相撞，就直接抛 ``database is locked``，
导致交易 worker 线程退出、相关接口 500。

本模块把同一套策略抽出来复用，避免各引擎重复实现；重试次数与退避复用既有配置
``SQLITE_WRITE_RETRY_MAX`` / ``SQLITE_WRITE_RETRY_BASE_DELAY``，与
``SQLITE_BUSY_TIMEOUT_MS`` 配合使用（先靠 busy_timeout 短等，超限后再退避重试）。
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, Optional

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_LOCK_TOKENS = (
    "database is locked",
    "database schema is locked",
    "database table is locked",
    # Windows + WAL reports writer-lock contention at BEGIN IMMEDIATE as a
    # readonly-database error instead of "database is locked".
    "readonly database",
)


def is_sqlite_locked_error(exc: BaseException) -> bool:
    """判断异常是否为 SQLite 写锁冲突。"""
    err_text = str(getattr(exc, "orig", exc)).lower()
    return any(token in err_text for token in _LOCK_TOKENS)


def _env_int(name: str, default: int) -> int:
    try:
        return max(int(float(os.getenv(name, str(default)))), 0)
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(float(os.getenv(name, str(default))), 0.0)
    except (TypeError, ValueError):
        return default


def begin_immediate_with_retry(
    make_session: Callable[[], Session],
    *,
    label: str = "sqlite",
) -> Session:
    """获取 SQLite 写锁；锁冲突时按指数退避重试，返回已持写锁的 Session。

    只重试「获取写锁」这一步：调用方 ``with`` 语句体仅在拿到锁之后执行一次，
    因此不会重复执行带外部副作用的业务逻辑（下单、状态流转等）。
    """
    max_retries = _env_int("SQLITE_WRITE_RETRY_MAX", 3)
    base_delay = _env_float("SQLITE_WRITE_RETRY_BASE_DELAY", 0.1)
    last_exc: Optional[OperationalError] = None

    for attempt in range(max_retries + 1):
        session = make_session()
        try:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            return session
        except OperationalError as exc:
            last_exc = exc
            try:
                session.close()
            except Exception:  # noqa: BLE001 - 关闭失败不应掩盖原始锁异常
                pass
            if not is_sqlite_locked_error(exc) or attempt >= max_retries:
                raise
            delay = base_delay * (2 ** attempt)
            logger.warning(
                "SQLite 写锁冲突，退避重试: %s (%s/%s, %.2fs)",
                label,
                attempt + 1,
                max_retries,
                delay,
            )
            if delay > 0:
                time.sleep(delay)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("SQLite write lock retry failed without exception")
