"""Per-user data store registry and database routing."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    PlatformUser,
    PlatformUserDataStore,
    utcnow_naive,
)
from src.utils.sqlite_retry import begin_immediate_with_retry

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parents[2]

UserDataBase = declarative_base()
logger = logging.getLogger(__name__)
_DEFAULT_BACKUP_INTERVAL_SECONDS = 21_600
_DEFAULT_BACKUP_KEEP = 7


def _env_int(name: str, default: int, *, minimum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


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


def user_media_dir(user_id: int, name: str = "news_capture") -> Path:
    """某个用户的**二进制附件目录**（按用户隔离，与 per-user 数据库同级）。

    与 ``<storage_key>.db`` 一样落在受管用户数据根下，因此天然随用户一起隔离、
    一起备份（``STOCK_PLATFORM_USER_DB_BACKUP_*``）。
    """
    safe_name = "".join(ch for ch in str(name or "media") if ch.isalnum() or ch in "_-") or "media"
    path = _user_data_dir() / safe_name / str(int(user_id))
    path.mkdir(parents=True, exist_ok=True)
    return path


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
        self._retention_checks: dict[int, float] = {}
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
        # 每用户库同样是 SQLite：写路径先拿写锁，且锁冲突时退避重试（与平台域/主库同策略）。
        engine = self._engine_for_user(int(user_id))
        if immediate and engine.url.get_backend_name() == "sqlite":
            session = begin_immediate_with_retry(
                lambda: self.session(int(user_id)), label="platform_user_data"
            )
        else:
            session = self.session(user_id)
        try:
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

    def ensure_retention(self, user_id: int, *, force: bool = False) -> Optional[Path]:
        """Create a low-frequency SQLite snapshot for one personal account.

        SQLite's online backup API is used instead of copying the database file,
        so WAL content is included and an active writer cannot produce a torn
        snapshot. PostgreSQL deployments are skipped because their retention
        belongs to the database platform.
        """
        normalized_user_id = int(user_id)
        with self._lock:
            checked_at = self._retention_checks.get(normalized_user_id, 0.0)
            if not force and time.time() - checked_at < 60.0:
                return None
            self._retention_checks[normalized_user_id] = time.time()

        store = self.ensure_store(normalized_user_id)
        db_url = self.resolve_database_url(normalized_user_id, store.storage_key)
        parsed = make_url(db_url)
        if parsed.get_backend_name() != "sqlite" or not parsed.database:
            return None
        source = Path(parsed.database)
        if not source.is_file():
            return None

        interval = _env_int(
            "STOCK_PLATFORM_USER_DB_BACKUP_INTERVAL_SECONDS",
            _DEFAULT_BACKUP_INTERVAL_SECONDS,
            minimum=300,
        )
        keep = _env_int(
            "STOCK_PLATFORM_USER_DB_BACKUP_KEEP",
            _DEFAULT_BACKUP_KEEP,
            minimum=1,
        )
        backup_dir = self._backup_dir(normalized_user_id)
        backup_dir.mkdir(parents=True, exist_ok=True)
        existing = sorted(
            (path for path in backup_dir.glob("*.db") if path.is_file()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not force and existing and time.time() - existing[0].stat().st_mtime < interval:
            return existing[0]

        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        target = backup_dir / f"user_{normalized_user_id}_{stamp}_{time.time_ns() % 1_000_000:06d}.db"
        temporary = target.with_suffix(".db.tmp")
        try:
            with closing(sqlite3.connect(str(source))) as source_db, closing(
                sqlite3.connect(str(temporary))
            ) as target_db:
                source_db.backup(target_db)
                target_db.commit()
            temporary.chmod(0o600)
            os.replace(temporary, target)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

        retained = [target, *[path for path in existing if path != target]][:keep]
        retained_set = set(retained)
        for stale in existing:
            if stale not in retained_set:
                try:
                    stale.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning(
                        "[PlatformUserData] failed to prune backup %s: %s",
                        stale,
                        exc,
                    )
        return target

    @staticmethod
    def _backup_dir(user_id: int) -> Path:
        configured = (os.getenv("STOCK_PLATFORM_USER_DB_BACKUP_DIR") or "").strip()
        root = Path(configured).expanduser().resolve() if configured else _user_data_dir() / "backups"
        return root / f"user_{int(user_id)}"
