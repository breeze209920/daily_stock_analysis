"""Database manager for the multi-user identity and per-user data isolation schema."""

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

from src.stock_platform.models import StockPlatformBase
from src.utils.sqlite_retry import begin_immediate_with_retry

logger = logging.getLogger(__name__)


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


class StockPlatformDatabase:
    """Own the platform engine without mixing its state into analysis tables."""

    _instance: Optional["StockPlatformDatabase"] = None
    _instance_lock = threading.Lock()

    def __new__(cls, *, db_url: Optional[str] = None) -> "StockPlatformDatabase":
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
                "StockPlatformDatabase is already initialized with a different URL. "
                "Call reset_instance() before changing databases."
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
        StockPlatformBase.metadata.create_all(self._engine)
        self._initialized = True
        logger.info("Stock platform database initialized: %s", resolved)

    @staticmethod
    def _create_engine(db_url: str) -> Engine:
        kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
        if db_url.startswith("sqlite:"):
            busy_timeout = int(os.getenv("STOCK_PLATFORM_SQLITE_BUSY_TIMEOUT_MS", "15000"))
            kwargs["connect_args"] = {"timeout": max(busy_timeout, 1000) / 1000.0}
        return create_engine(db_url, **kwargs)

    def _install_sqlite_pragmas(self) -> None:
        if self._engine.url.get_backend_name() != "sqlite":
            return

        @event.listens_for(self._engine, "connect")
        def _configure_sqlite(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            try:
                busy_timeout = int(os.getenv("STOCK_PLATFORM_SQLITE_BUSY_TIMEOUT_MS", "15000"))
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
    def get_instance(cls) -> "StockPlatformDatabase":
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
            raise RuntimeError("StockPlatformDatabase is not initialized")
        return self._session_factory()

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[Session]:
        # 写路径先拿写锁，且锁冲突时退避重试：与分析主库（同一 SQLite 文件）
        # 的批量写入相撞时，不再直接抛 database is locked。
        if immediate and self.is_sqlite:
            session = begin_immediate_with_retry(self.session, label="stock_platform")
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
