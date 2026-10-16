# -*- coding: utf-8 -*-
"""``src.utils.duckdb_read`` 的只读打开重试与降级语义。"""

import duckdb
import pytest

from src.utils import duckdb_read


def test_lock_conflict_is_retried_until_success(monkeypatch: pytest.MonkeyPatch):
    """锁争用应重试；重试窗口内成功则正常返回连接。"""
    real_connect = duckdb.connect
    calls = {"n": 0}

    def _flaky(path, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("Could not set lock on file warehouse.duckdb")
        return real_connect(":memory:")

    monkeypatch.setattr(duckdb, "connect", _flaky)
    monkeypatch.setattr(duckdb_read, "LOCK_RETRY_BASE_DELAY", 0.0)

    conn = duckdb_read.open_duckdb_readonly("/tmp/warehouse.duckdb")

    assert calls["n"] == 3
    conn.close()


def test_non_lock_error_raises_immediately(monkeypatch: pytest.MonkeyPatch):
    """非锁类错误不得重试，也不得被包装——原样抛出。"""
    calls = {"n": 0}

    def _boom(path, *args, **kwargs):
        calls["n"] += 1
        raise RuntimeError("permission denied")

    monkeypatch.setattr(duckdb, "connect", _boom)
    monkeypatch.setattr(duckdb_read, "LOCK_RETRY_BASE_DELAY", 0.0)

    with pytest.raises(RuntimeError, match="permission denied"):
        duckdb_read.open_duckdb_readonly("/tmp/warehouse.duckdb")

    assert calls["n"] == 1


def test_lock_conflict_exhausts_retries_then_raises_with_degraded_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """重试耗尽后必须留一条可 grep 的降级告警，并抛出原始异常。"""
    calls = {"n": 0}

    def _always_locked(path, *args, **kwargs):
        calls["n"] += 1
        raise RuntimeError("Conflicting lock is held in warehouse.duckdb")

    monkeypatch.setattr(duckdb, "connect", _always_locked)
    monkeypatch.setattr(duckdb_read, "LOCK_RETRY_BASE_DELAY", 0.0)

    with caplog.at_level("WARNING"):
        with pytest.raises(RuntimeError, match="Conflicting lock"):
            duckdb_read.open_duckdb_readonly("/tmp/warehouse.duckdb")

    assert calls["n"] == max(1, duckdb_read.LOCK_RETRY_ATTEMPTS)
    assert any("[仓库读取降级]" in record.getMessage() for record in caplog.records)


def test_lock_conflict_predicate_matches_duckdb_phrasings():
    assert duckdb_read.is_duck_lock_conflict(RuntimeError("Could not set lock on file x"))
    assert duckdb_read.is_duck_lock_conflict(RuntimeError("Conflicting lock is held in x"))
    assert not duckdb_read.is_duck_lock_conflict(RuntimeError("no such table: daily_bars"))
