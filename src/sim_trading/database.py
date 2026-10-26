# -*- coding: utf-8 -*-
"""模拟交易模块的数据库管理（独立 metadata，复用同一 SQLite 文件）。

为什么不直接复用 ``StockPlatformDatabase``
    该管理器的 ``create_all`` 只建 ``sp_`` 表，且带交易进程必须用非 SQLite 的限制；
    本模块需要自己的 ``sim_`` 表集合与更宽松的运行约束，因此自带引擎。
    两者指向同一个 ``Config.database_path`` 文件，SQLite WAL 下并发读写安全。
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from src.sim_trading.models import SimBase
from src.utils.sqlite_retry import begin_immediate_with_retry

logger = logging.getLogger(__name__)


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


class SimTradingDatabase:
    """Own the simulation-trading engine without touching analysis tables."""

    _instance: Optional["SimTradingDatabase"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *, db_url: Optional[str] = None) -> "SimTradingDatabase":
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, *, db_url: Optional[str] = None) -> None:
        resolved = (db_url or _database_url()).strip()
        if getattr(self, "_initialized", False) and self._db_url == resolved:
            return
        if getattr(self, "_initialized", False):
            raise RuntimeError(
                "SimTradingDatabase is already initialized with a different URL."
            )

        self._db_url = resolved
        self._engine = self._create_engine(resolved)
        self._session_factory = sessionmaker(
            bind=self._engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        self._install_sqlite_pragmas()
        SimBase.metadata.create_all(self._engine)
        self._apply_column_upgrades()
        self._initialized = True
        logger.info("Sim trading database initialized: %s", resolved)

    # 补列清单：``create_all`` 只建新表、不会给已存在的表加列，存量库靠这里补齐。
    COLUMN_UPGRADES: tuple[tuple[str, str, str], ...] = (
        ("sim_accounts", "auto_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("sim_accounts", "auto_started_at", "DATETIME"),
        ("sim_accounts", "auto_last_tick_at", "DATETIME"),
        ("sim_accounts", "auto_last_summary", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("sim_orders", "effective_date", "VARCHAR(10) NOT NULL DEFAULT ''"),
        ("sim_orders", "reference_source", "VARCHAR(16) NOT NULL DEFAULT ''"),
    )

    def _apply_column_upgrades(self) -> None:
        """幂等补列（已存在则跳过）；失败只告警，不阻断服务启动。"""
        try:
            with self._engine.begin() as connection:
                for table, column, ddl in self.COLUMN_UPGRADES:
                    if column in self._existing_columns(connection, table):
                        continue
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"
                    )
                    logger.info("Sim trading schema upgrade applied: %s.%s", table, column)
        except Exception as exc:  # noqa: BLE001 - 补列失败时保留旧库可用性
            logger.warning("Sim trading column upgrade skipped: %s", exc)

    def _existing_columns(self, connection, table: str) -> set[str]:
        if self.is_sqlite:
            rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            return {str(row[1]) for row in rows}
        rows = connection.exec_driver_sql(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_name = '{table}'"
        ).fetchall()
        return {str(row[0]) for row in rows}

    @staticmethod
    def _create_engine(db_url: str) -> Engine:
        kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
        if db_url.startswith("sqlite:"):
            busy_timeout = int(os.getenv("SIM_TRADING_SQLITE_BUSY_TIMEOUT_MS", "15000"))
            kwargs["connect_args"] = {"timeout": max(busy_timeout, 1000) / 1000.0}
        return create_engine(db_url, **kwargs)

    def _install_sqlite_pragmas(self) -> None:
        if self._engine.url.get_backend_name() != "sqlite":
            return

        @event.listens_for(self._engine, "connect")
        def _configure_sqlite(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            try:
                busy_timeout = int(os.getenv("SIM_TRADING_SQLITE_BUSY_TIMEOUT_MS", "15000"))
                cursor.execute(f"PRAGMA busy_timeout={max(busy_timeout, 1000)}")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            finally:
                cursor.close()

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def is_sqlite(self) -> bool:
        return self._engine.url.get_backend_name() == "sqlite"

    @classmethod
    def get_instance(cls) -> "SimTradingDatabase":
        return cls()

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            if cls._instance is not None:
                engine = getattr(cls._instance, "_engine", None)
                if engine is not None:
                    engine.dispose()
                if hasattr(cls._instance, "_initialized"):
                    cls._instance._initialized = False
                cls._instance = None

    def session(self) -> Session:
        if not getattr(self, "_initialized", False):
            raise RuntimeError("SimTradingDatabase is not initialized")
        return self._session_factory()

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[Session]:
        # 与分析主库共用一个 SQLite 文件：写路径同样要先拿写锁并支持锁冲突退避重试。
        if immediate and self.is_sqlite:
            session = begin_immediate_with_retry(self.session, label="sim_trading")
        else:
            session = self.session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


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
