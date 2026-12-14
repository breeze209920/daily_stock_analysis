# -*- coding: utf-8 -*-
"""``src/utils/sqlite_retry`` 的回归测试。

锁定契约：
- 只有 SQLite 写锁冲突才会退避重试；
- 非锁错误立即抛出，不重试；
- 重试次数耗尽后抛出原始锁异常；
- 仅重试「获取写锁」，调用方业务体不受影响（由调用方保证只执行一次）。
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

from src.utils import sqlite_retry


def _lock_error() -> OperationalError:
    return OperationalError("BEGIN IMMEDIATE", {}, Exception("database is locked"))


def _wal_contention_error() -> OperationalError:
    # Windows + WAL surfaces BEGIN IMMEDIATE writer-lock contention this way.
    return OperationalError("BEGIN IMMEDIATE", {}, Exception("attempt to write a readonly database"))


def _other_error() -> OperationalError:
    return OperationalError("BEGIN IMMEDIATE", {}, Exception("no such table: sp_x"))


class _FakeConnection:
    def __init__(self, state: dict, exc: Exception) -> None:
        self._state = state
        self._exc = exc

    def exec_driver_sql(self, _sql: str) -> None:
        if self._state["remaining"] > 0:
            self._state["remaining"] -= 1
            raise self._exc


class _FakeSession:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection
        self.closed = False

    def connection(self) -> _FakeConnection:
        return self._connection

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(sqlite_retry.time, "sleep", lambda _s: None)
    monkeypatch.setenv("SQLITE_WRITE_RETRY_MAX", "3")
    monkeypatch.setenv("SQLITE_WRITE_RETRY_BASE_DELAY", "0.1")


def _factory(failures: int, exc: Exception):
    state = {"remaining": failures}
    sessions: list[_FakeSession] = []

    def make_session() -> _FakeSession:
        session = _FakeSession(_FakeConnection(state, exc))
        sessions.append(session)
        return session

    return make_session, sessions


def test_retries_on_lock_and_returns_locked_session():
    make_session, sessions = _factory(failures=2, exc=_lock_error())

    session = sqlite_retry.begin_immediate_with_retry(make_session, label="t")

    assert isinstance(session, _FakeSession)
    assert session.closed is False
    # 前两次失败的会话被关闭，第三次成功
    assert len(sessions) == 3
    assert sessions[0].closed and sessions[1].closed


def test_does_not_retry_non_lock_errors():
    make_session, sessions = _factory(failures=99, exc=_other_error())

    with pytest.raises(OperationalError):
        sqlite_retry.begin_immediate_with_retry(make_session, label="t")

    assert len(sessions) == 1


def test_raises_original_lock_error_after_exhausting_retries(monkeypatch):
    monkeypatch.setenv("SQLITE_WRITE_RETRY_MAX", "2")
    make_session, sessions = _factory(failures=99, exc=_lock_error())

    with pytest.raises(OperationalError, match="database is locked"):
        sqlite_retry.begin_immediate_with_retry(make_session, label="t")

    assert len(sessions) == 3  # 首次 + 2 次重试


def test_is_sqlite_locked_error_detection():
    assert sqlite_retry.is_sqlite_locked_error(_lock_error())
    assert sqlite_retry.is_sqlite_locked_error(_wal_contention_error())
    assert not sqlite_retry.is_sqlite_locked_error(_other_error())
