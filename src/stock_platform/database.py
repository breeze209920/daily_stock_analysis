"""Database manager for the multi-user identity and per-user data isolation schema.

引擎/PRAGMA/单例/事务等同构逻辑已收敛到 :class:`SqliteDatabaseBase`；
本模块只保留平台库特有的 URL 解析与 metadata 配置。
"""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import MetaData

from src.db.sqlite_database_base import SqliteDatabaseBase
from src.stock_platform.models import StockPlatformBase


def _database_url() -> str:
    configured = (os.getenv("STOCK_PLATFORM_DATABASE_URL") or "").strip()
    if configured:
        return configured

    from src.config import Config

    # Platform storage is infrastructure and must not resolve the current user's
    # settings: user settings need this database, so routing through get_config()
    # would recurse when a request data scope is active.
    config = Config.get_instance()
    database_path = Path(config.database_path).expanduser()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{database_path.resolve()}"


class StockPlatformDatabase(SqliteDatabaseBase):
    """Own the platform engine without mixing its state into analysis tables."""

    _database_url = staticmethod(_database_url)
    _busy_timeout_env = "STOCK_PLATFORM_SQLITE_BUSY_TIMEOUT_MS"
    _metadata: MetaData = StockPlatformBase.metadata
    _transaction_label = "stock_platform"
    _already_init_message = (
        "StockPlatformDatabase is already initialized with a different URL. "
        "Call reset_instance() before changing databases."
    )
    _not_init_message = "StockPlatformDatabase is not initialized"
    _log_label = "Stock platform database"

    # 独立单例：与 SimTradingDatabase 互不共享
    _instance = None
