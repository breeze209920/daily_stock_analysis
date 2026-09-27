"""Per-user data store registry and database routing."""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    PlatformUser,
    PlatformUserDataStore,
    utcnow_naive,
)

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parents[2]

UserDataBase = declarative_base()


class PlatformUserDataError(ValueError):
    """Stable error raised when a user data store cannot be resolved."""


def _user_data_dir() -> Path:
    configured = (os.getenv("STOCK_PLATFORM_USER_DATA_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()

    main_database = StockPlatformDatabase.get_instance()
    if main_database.is_sqlite:
        database_name = main_database.engine.url.database
        if database_name:
            return Path(database_name).expanduser().resolve().parent / "stock_platform_users"
    return ROOT / "data" / "stock_platform_users"


class PlatformUserDatabaseManager:
    """Own lazily-created engines for isolated per-user databases."""

    _instance: Optional["PlatformUserDatabaseManager"] = None
    _instance_lock = threading.Lock()

    def __new__(cls) -> "PlatformUserDatabaseManager":
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        max_cached = int(os.getenv("STOCK_PLATFORM_USER_DB_CACHE_SIZE", "32"))
        self._max_cached = max(1, max_cached)
        self._engines: "OrderedDict[str, Engine]" = OrderedDict()
        self._lock = threading.RLock()
        self._initialized = True

    @classmethod
    def get_instance(cls) -> "PlatformUserDatabaseManager":
        return cls()

    @classmethod
    def reset_instance(cls) -> None:
        with cls._instance_lock:
            instance = cls._instance
            if instance is not None:
                with instance._lock:
                    for engine in instance._engines.values():
                        engine.dispose()
                    instance._engines.clear()
                instance._initialized = False
            cls._instance = None

    def ensure_store(self, user_id: int) -> PlatformUserDataStore:
        """Create or return the registry entry for one platform user."""
        platform_db = StockPlatformDatabase.get_instance()
        with platform_db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None or user.status != "active":
                raise PlatformUserDataError("Platform user is unavailable")

            store = session.scalar(
                select(PlatformUserDataStore).where(
                    PlatformUserDataStore.user_id == int(user_id)
                )
            )
            if store is None:
                storage_key = f"user_{int(user_id)}"
                store = PlatformUserDataStore(
                    user_id=int(user_id),
                    storage_key=storage_key,
                    backend="sqlite" if self._resolve_database_url(storage_key).startswith("sqlite:") else "postgresql",
                    status="active",
                    schema_version=1,
                )
                session.add(store)
                session.flush()
            elif store.status != "active":
                raise PlatformUserDataError("User data store is not active")
            return store

    def get_store(self, user_id: int) -> Optional[PlatformUserDataStore]:
        platform_db = StockPlatformDatabase.get_instance()
        with platform_db.session() as session:
            return session.scalar(
                select(PlatformUserDataStore).where(
                    PlatformUserDataStore.user_id == int(user_id)
                )
            )

    def resolve_database_url(self, user_id: int, storage_key: str) -> str:
        return self._resolve_database_url(storage_key, user_id=int(user_id))

    def _resolve_database_url(self, storage_key: str, *, user_id: Optional[int] = None) -> str:
        template = (
            os.getenv("STOCK_PLATFORM_USER_DATABASE_URL_TEMPLATE") or ""
        ).strip()
        if template:
            try:
                return template.format(
                    storage_key=storage_key,
                    user_id=int(user_id) if user_id is not None else "",
                )
            except KeyError as exc:
                raise PlatformUserDataError(
                    "STOCK_PLATFORM_USER_DATABASE_URL_TEMPLATE contains an unknown placeholder"
                ) from exc

        base_dir = _user_data_dir()
        base_dir.mkdir(parents=True, exist_ok=True)
        database_path = (base_dir / f"{storage_key}.db").resolve()
        return f"sqlite:///{database_path.as_posix()}"

    def _create_engine(self, db_url: str) -> Engine:
        kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
        if db_url.startswith("sqlite:"):
            busy_timeout = int(os.getenv("STOCK_PLATFORM_SQLITE_BUSY_TIMEOUT_MS", "15000"))
            kwargs["connect_args"] = {"timeout": max(busy_timeout, 1000) / 1000.0}
        return create_engine(db_url, **kwargs)

    def _install_sqlite_pragmas(self, engine: Engine) -> None:
        if engine.url.get_backend_name() != "sqlite":
            return

        @event.listens_for(engine, "connect")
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

    def _engine_for_user(self, user_id: int) -> Engine:
        store = self.ensure_store(user_id)
        with self._lock:
            engine = self._engines.get(store.storage_key)
            if engine is not None:
                self._engines.move_to_end(store.storage_key)
                return engine

            db_url = self.resolve_database_url(int(user_id), store.storage_key)
            engine = self._create_engine(db_url)
            self._install_sqlite_pragmas(engine)
            UserDataBase.metadata.create_all(engine)
            self._engines[store.storage_key] = engine
            while len(self._engines) > self._max_cached:
                _key, stale_engine = self._engines.popitem(last=False)
                stale_engine.dispose()
            return engine

    def session(self, user_id: int) -> Session:
        engine = self._engine_for_user(int(user_id))
        factory = sessionmaker(
            bind=engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        return factory()

    @contextmanager
    def transaction(self, user_id: int, *, immediate: bool = False) -> Iterator[Session]:
        session = self.session(user_id)
        try:
            if immediate and session.bind is not None and session.bind.url.get_backend_name() == "sqlite":
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        self.touch(user_id)

    def touch(self, user_id: int) -> None:
        platform_db = StockPlatformDatabase.get_instance()
        with platform_db.transaction(immediate=False) as session:
            store = session.scalar(
                select(PlatformUserDataStore).where(
                    PlatformUserDataStore.user_id == int(user_id)
                )
            )
            if store is not None:
                store.last_accessed_at = utcnow_naive()
