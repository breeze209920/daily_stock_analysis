# -*- coding: utf-8 -*-
"""SQLite/SQLAlchemy 单例数据库管理器的公共基类。

背景
----
``SimTradingDatabase`` 与 ``StockPlatformDatabase`` 长期各自复制了同一套引擎创建、
PRAGMA 安装、单例生命周期与事务上下文逻辑（约 67% 行相似、12 个同名方法重合）。
本基类把这些完全同构的部分收敛到一处；子类差异通过类属性注入：

- ``_database_url``：模块级函数，由各子类模块自行定义并传入（测试直接调用它）；
- ``_busy_timeout_env``：busy_timeout 环境变量名；
- ``_metadata``：SQLAlchemy metadata，决定 create_all 建哪些表；
- ``_transaction_label``：写锁退避重试的日志标签；
- ``_already_init_message`` / ``_not_init_message``：异常文案；
- ``COLUMN_UPGRADES``：可选的幂等补列清单（默认空，SimTrading 覆盖）。

本基类不改变任何行为：所有 PRAGMA 值、timeout 下限（1000ms）、sessionmaker 参数、
事务提交/回滚/关闭顺序均与抽取前逐字一致。
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Callable, Iterator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from src.utils.sqlite_retry import begin_immediate_with_retry

if TYPE_CHECKING:
    from sqlalchemy import MetaData

logger = logging.getLogger(__name__)


class SqliteDatabaseBase:
    """共享的单例 SQLAlchemy 引擎管理器；具体库由子类类属性配置。"""

    # 子类必须覆盖：模块级 _database_url 函数
    _database_url: Callable[[], str]
    _busy_timeout_env: str = "SQLITE_BUSY_TIMEOUT_MS"
    _metadata: "MetaData"
    _transaction_label: str = "database"
    _already_init_message: str = "Database is already initialized with a different URL."
    _not_init_message: str = "Database is not initialized"
    _log_label: str = "database"

    # 幂等补列清单：(table, column, ddl)；默认空，需要的子类覆盖
    COLUMN_UPGRADES: tuple[tuple[str, str, str], ...] = ()

    # 子类各自声明 ``_instance = None`` 以隔离单例（与原实现完全一致）。
    _instance: Optional["SqliteDatabaseBase"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *, db_url: Optional[str] = None) -> "SqliteDatabaseBase":
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, *, db_url: Optional[str] = None) -> None:
        resolved = (db_url or self._database_url()).strip()
        if getattr(self, "_initialized", False) and self._db_url == resolved:
            return
        if getattr(self, "_initialized", False):
            raise RuntimeError(self._already_init_message)

        self._db_url = resolved
        self._engine = self._create_engine(resolved)
        self._session_factory = sessionmaker(
            bind=self._engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        self._install_sqlite_pragmas()
        self._metadata.create_all(self._engine)
        self._apply_column_upgrades()
        self._initialized = True
        logger.info("%s initialized: %s", self._log_label, resolved)

    def _apply_column_upgrades(self) -> None:
        """幂等补列（已存在则跳过）；失败只告警，不阻断服务启动。"""
        if not self.COLUMN_UPGRADES:
            return
        try:
            with self._engine.begin() as connection:
                for table, column, ddl in self.COLUMN_UPGRADES:
                    if column in self._existing_columns(connection, table):
                        continue
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"
                    )
                    logger.info(
                        "%s schema upgrade applied: %s.%s",
                        self._log_label,
                        table,
                        column,
                    )
        except Exception as exc:  # noqa: BLE001 - 补列失败时保留旧库可用性
            logger.warning("%s column upgrade skipped: %s", self._log_label, exc)

    def _existing_columns(self, connection, table: str) -> set[str]:
        if self.is_sqlite:
            rows = connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
            return {str(row[1]) for row in rows}
        rows = connection.exec_driver_sql(
            "SELECT column_name FROM information_schema.columns "
            f"WHERE table_name = '{table}'"
        ).fetchall()
        return {str(row[0]) for row in rows}

    def _busy_timeout_ms(self) -> int:
        return int(os.getenv(self._busy_timeout_env, "15000"))

    def _create_engine(self, db_url: str) -> Engine:
        kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
        if db_url.startswith("sqlite:"):
            kwargs["connect_args"] = {
                "timeout": max(self._busy_timeout_ms(), 1000) / 1000.0
            }
        return create_engine(db_url, **kwargs)

    def _install_sqlite_pragmas(self) -> None:
        if self._engine.url.get_backend_name() != "sqlite":
            return
        # 闭包捕获环境变量名字符串（等价于原实现的模块级常量），不捕获实例引用。
        busy_timeout_env = self._busy_timeout_env

        @event.listens_for(self._engine, "connect")
        def _configure_sqlite(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            try:
                # 与原实现一致：在每次 connect 回调内读取，环境变量后续变化同样生效。
                busy_timeout = int(os.getenv(busy_timeout_env, "15000"))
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
    def get_instance(cls) -> "SqliteDatabaseBase":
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
            raise RuntimeError(self._not_init_message)
        return self._session_factory()

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[Session]:
        if immediate and self.is_sqlite:
            session = begin_immediate_with_retry(
                self.session, label=self._transaction_label
            )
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
