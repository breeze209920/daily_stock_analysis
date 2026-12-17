# -*- coding: utf-8 -*-
"""模拟交易模块的数据库管理（独立 metadata，复用同一 SQLite 文件）。

为什么不直接复用 ``StockPlatformDatabase``
    该管理器的 ``create_all`` 只建 ``sp_`` 表，且带交易进程必须用非 SQLite 的限制；
    本模块需要自己的 ``sim_`` 表集合与更宽松的运行约束，因此自带引擎。
    两者指向同一个 ``Config.database_path`` 文件，SQLite WAL 下并发读写安全。

引擎/PRAGMA/单例/事务等同构逻辑已收敛到 :class:`SqliteDatabaseBase`；
本模块保留模拟盘特有的 URL 解析、补列清单与路径定位。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from sqlalchemy import MetaData

from src.db.sqlite_database_base import SqliteDatabaseBase
from src.sim_trading.models import SimBase


def _database_url() -> str:
    # 先实例化 Config：它内部会 `load_dotenv`，把 .env 里的 ``SIM_TRADING_DATABASE_URL``
    # 注入 ``os.environ``。必须先加载再读环境变量，否则首次调用读不到该值、会退回到
    # 主库 ``Config.database_path``，而后续调用（.env 已加载）读到拆分库地址 →
    # 同一单例被解析出两个不同 URL，触发「already initialized with a different URL」，
    # 或更隐蔽地把单例绑到错误的库（如模拟盘库拆分后）。
    from src.config import Config

    config = Config.get_instance()

    configured = (os.getenv("SIM_TRADING_DATABASE_URL") or "").strip()
    if configured:
        return configured

    database_path = Path(config.database_path).expanduser()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{database_path.resolve()}"


class SimTradingDatabase(SqliteDatabaseBase):
    """Own the simulation-trading engine without touching analysis tables."""

    _database_url = staticmethod(_database_url)
    _busy_timeout_env = "SIM_TRADING_SQLITE_BUSY_TIMEOUT_MS"
    _metadata: MetaData = SimBase.metadata
    _transaction_label = "sim_trading"
    _already_init_message = (
        "SimTradingDatabase is already initialized with a different URL."
    )
    _not_init_message = "SimTradingDatabase is not initialized"
    _log_label = "Sim trading database"

    # 独立单例：与 StockPlatformDatabase 互不共享
    _instance = None

    # 补列清单：``create_all`` 只建新表、不会给已存在的表加列，存量库靠这里补齐。
    COLUMN_UPGRADES: tuple[tuple[str, str, str], ...] = (
        ("sim_accounts", "auto_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("sim_accounts", "auto_started_at", "DATETIME"),
        ("sim_accounts", "auto_last_tick_at", "DATETIME"),
        ("sim_accounts", "auto_last_summary", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("sim_orders", "effective_date", "VARCHAR(10) NOT NULL DEFAULT ''"),
        ("sim_orders", "reference_source", "VARCHAR(16) NOT NULL DEFAULT ''"),
    )


def get_sim_database() -> SimTradingDatabase:
    """FastAPI 依赖友好入口：懒初始化并返回单例。"""
    return SimTradingDatabase.get_instance()


def resolve_sim_database_path() -> Optional[Path]:
    """返回模拟盘当前使用的 SQLite 文件路径；非 SQLite 或无法解析时返回 None。

    拆分独立库后，脚本（如 ``scripts/reset_auto_quant.py``）必须按同一来源定位
    模拟盘库，避免仍去主库清理已迁移的 ``sim_*`` 表。
    """
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(_database_url())
    except Exception:  # noqa: BLE001 - 非标准 URL 时按无法解析处理
        return None
    if parsed.get_backend_name() != "sqlite" or not parsed.database:
        return None
    return Path(parsed.database).expanduser()
