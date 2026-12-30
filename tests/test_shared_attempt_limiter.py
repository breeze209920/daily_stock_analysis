# -*- coding: utf-8 -*-
"""回归测试：登录尝试限流共享存储后端（报告 P1-7）。

覆盖：
1. 同一 key 滑动窗口内超过 limit 被拒、窗口过期后恢复；
2. 两个独立实例（模拟多进程/重启）共享同一 SQLite 文件计数；
3. 不同 key 互不干扰；
4. SQLite 不可用时 allow() 返回 None（调用方降级到进程内内存）；
5. opt-in 开关默认关闭，get_shared_attempt_limiter() 返回 None。
"""
import sqlite3

import pytest

import api.v1.endpoints.platform_auth as pa
from src.utils import shared_attempt_limiter as sal


class _FakeRequest:
    def __init__(self, ip: str) -> None:
        self.headers = {}
        self.client = type("Client", (), {"host": ip})()
        self.cookies = {}


def test_sliding_window_limit_and_expiry(tmp_path):
    db = str(tmp_path / "attempts.db")
    limiter = sal.SharedAttemptLimiter(db)
    clock = {"now": 1000.0}

    def get_now():
        return clock["now"]

    for _ in range(3):
        assert limiter.allow("10.0.0.1", limit=3, window_sec=60, clock=get_now) is True
    assert limiter.allow("10.0.0.1", limit=3, window_sec=60, clock=get_now) is False

    # 窗口前进 61s：旧记录过期，重新允许
    clock["now"] += 61.0
    assert limiter.allow("10.0.0.1", limit=3, window_sec=60, clock=get_now) is True


def test_two_instances_share_counts(tmp_path):
    """两个 SharedAttemptLimiter 实例（模拟多进程/重启）共享同一份计数。"""
    db = str(tmp_path / "attempts.db")
    a = sal.SharedAttemptLimiter(db)
    b = sal.SharedAttemptLimiter(db)
    clock = {"now": 2000.0}

    def get_now():
        return clock["now"]

    assert a.allow("1.2.3.4", limit=2, window_sec=60, clock=get_now) is True
    assert b.allow("1.2.3.4", limit=2, window_sec=60, clock=get_now) is True
    assert a.allow("1.2.3.4", limit=2, window_sec=60, clock=get_now) is False
    assert b.allow("1.2.3.4", limit=2, window_sec=60, clock=get_now) is False
    # 不同 IP 不受影响
    assert b.allow("5.6.7.8", limit=2, window_sec=60, clock=get_now) is True


def test_unavailable_backend_degrades_to_none(monkeypatch, tmp_path):
    """SQLite 不可用时返回 None，使调用方降级到进程内内存而不报 500。"""
    limiter = sal.SharedAttemptLimiter(str(tmp_path / "ok.db"))

    def broken_connect():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(limiter, "_connect", broken_connect)
    assert limiter.allow("10.0.0.9", limit=3, window_sec=60) is None


def test_opt_in_disabled_by_default(monkeypatch):
    monkeypatch.delenv("AUTH_RATE_LIMIT_SHARED", raising=False)
    monkeypatch.setattr(sal, "_shared_limiter", None)
    assert sal.get_shared_attempt_limiter() is None
    monkeypatch.setenv("AUTH_RATE_LIMIT_SHARED", "true")
    monkeypatch.setattr(sal, "_shared_limiter", None)
    assert isinstance(sal.get_shared_attempt_limiter(), sal.SharedAttemptLimiter)
    monkeypatch.setattr(sal, "_shared_limiter", None)


def test_enforce_attempt_limit_uses_shared_backend(monkeypatch, tmp_path):
    """_enforce_attempt_limit 在共享后端限流时抛 429，且不污染进程内 _attempts。"""
    limiter = sal.SharedAttemptLimiter(str(tmp_path / "attempts.db"))
    pa._attempts.clear()
    monkeypatch.setattr(pa, "get_shared_attempt_limiter", lambda: limiter)

    req = _FakeRequest("9.8.7.6")
    pa._enforce_attempt_limit(req, limit=2)
    pa._enforce_attempt_limit(req, limit=2)
    with pytest.raises(Exception) as exc:
        pa._enforce_attempt_limit(req, limit=2)
    assert getattr(exc.value, "status_code", None) == 429
    assert pa._attempts == {}
    pa._attempts.clear()
