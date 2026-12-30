# -*- coding: utf-8 -*-
"""SQLite 文件库连接池回归测试。

背景：`DatabaseManager` 文件库原先固定 `NullPool`，每个 session 都新建连接；
SQLite 新建连接首次查询需要初始化 pager（本机实测 ~3~15ms，复用连接 ~0.004ms）。
现改为 `QueuePool`（默认开，`SQLITE_POOL_ENABLED=false` 回退 NullPool）。

守卫内容：
1. 默认配置下文件库使用 QueuePool 且连接可跨线程复用；
2. 多线程并发读写不出现 `database is locked` / 连接错配；
3. `SQLITE_POOL_ENABLED=false` 时回退 NullPool（应急回滚开关有效）；
4. 内存库仍为 StaticPool（语义不变）。
"""

from __future__ import annotations

import threading

from sqlalchemy import text
from sqlalchemy.pool import NullPool, QueuePool, StaticPool

from src.config import Config
from src.storage import DatabaseManager


def _reset() -> None:
    DatabaseManager.reset_instance()
    Config.reset_instance()


def test_file_sqlite_uses_queue_pool_by_default(tmp_path) -> None:
    _reset()
    try:
        db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'pool.db'}")
        assert isinstance(db._engine.pool, QueuePool)
        assert db._engine.pool.size() == 8
    finally:
        _reset()


def test_memory_sqlite_keeps_static_pool(tmp_path) -> None:
    _reset()
    try:
        db = DatabaseManager(db_url="sqlite:///:memory:")
        assert isinstance(db._engine.pool, StaticPool)
    finally:
        _reset()


def test_pool_can_be_disabled_for_rollback(tmp_path, monkeypatch) -> None:
    _reset()
    monkeypatch.setenv("SQLITE_POOL_ENABLED", "false")
    try:
        db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'legacy.db'}")
        assert isinstance(db._engine.pool, NullPool)
    finally:
        _reset()


def test_pool_size_env_is_honored(tmp_path, monkeypatch) -> None:
    _reset()
    monkeypatch.setenv("SQLITE_POOL_SIZE", "3")
    try:
        db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'size.db'}")
        assert isinstance(db._engine.pool, QueuePool)
        assert db._engine.pool.size() == 3
    finally:
        _reset()


def test_pooled_connections_survive_concurrent_read_write(tmp_path) -> None:
    _reset()
    try:
        db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'concurrent.db'}")
        errors: list[str] = []

        def worker(index: int) -> None:
            try:
                for round_no in range(15):
                    with db.get_session() as session:
                        session.execute(
                            text(
                                "INSERT INTO stock_daily (code, date, open, high, low, close, volume) "
                                "VALUES (:code, :date, 1, 1, 1, 1, 1)"
                            ),
                            {"code": f"T{index}", "date": f"2026-01-{round_no % 28 + 1:02d}"},
                        )
                        session.commit()
                    with db.get_session() as session:
                        count = session.execute(text("SELECT COUNT(*) FROM stock_daily")).scalar()
                        assert count is not None
            except Exception as exc:  # noqa: BLE001 - 测试收集并发异常
                errors.append(f"worker {index}: {exc!r}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert not errors, errors[:3]
        with db.get_session() as session:
            total = session.execute(text("SELECT COUNT(*) FROM stock_daily")).scalar()
        assert total == 6 * 15
    finally:
        _reset()
