# -*- coding: utf-8 -*-
"""Baostock 会话合规化回归：单会话复用 / 请求节流 / 黑名单熔断。

全程离线：用假 baostock 模块断言 login/logout/query 调用次数与 sleep 行为。
"""

from __future__ import annotations

import pytest

from data_provider import baostock_fetcher as bs_mod


class _FakeResult:
    def __init__(self, error_code: str = "0", error_msg: str = "") -> None:
        self.error_code = error_code
        self.error_msg = error_msg


class _FakeRows:
    error_code = "0"
    error_msg = ""
    fields = ["date", "turn"]

    def __init__(self, rows) -> None:
        self._rows = list(rows)
        self._index = -1

    def next(self) -> bool:
        self._index += 1
        return self._index < len(self._rows)

    def get_row_data(self):
        return self._rows[self._index]


class _FakeBaostock:
    """记录 login/logout/query 调用次数的假 baostock 模块。"""

    def __init__(self, login_results=None) -> None:
        self.login_results = list(login_results or [_FakeResult()])
        self.login_calls = 0
        self.logout_calls = 0
        self.query_calls = 0

    def login(self):
        self.login_calls += 1
        if len(self.login_results) > 1:
            return self.login_results.pop(0)
        return self.login_results[0]

    def logout(self):
        self.logout_calls += 1
        return _FakeResult()

    def query_history_k_data_plus(self, *args, **kwargs):
        self.query_calls += 1
        return _FakeRows([["2026-09-18", "1.23"]])


@pytest.fixture(autouse=True)
def _isolate_baostock_state():
    """每个用例前后重置全局会话/熔断状态，避免用例间相互污染。"""
    bs_mod._reset_baostock_state()
    yield
    bs_mod._reset_baostock_state()


def test_multiple_queries_login_only_once(monkeypatch) -> None:
    fake = _FakeBaostock()
    monkeypatch.setattr(bs_mod, "_sleep", lambda _seconds: None)

    for _ in range(5):
        with bs_mod.baostock_session(fake) as bs:
            bs.query_history_k_data_plus("sh.600519", "date,turn")

    assert fake.login_calls == 1  # 只登录一次
    assert fake.logout_calls == 0  # 查询后不登出
    assert fake.query_calls == 5


def test_fetcher_session_reuses_login(monkeypatch) -> None:
    fake = _FakeBaostock()
    monkeypatch.setattr(bs_mod, "_sleep", lambda _seconds: None)
    fetcher = bs_mod.BaostockFetcher()
    monkeypatch.setattr(fetcher, "_get_baostock", lambda: fake)

    for _ in range(3):
        with fetcher._baostock_session() as bs:
            bs.query_history_k_data_plus("sh.600519", "date,turn")

    assert fake.login_calls == 1
    assert fake.logout_calls == 0


def test_query_interval_respects_min_interval(monkeypatch) -> None:
    fake = _FakeBaostock()
    sleeps: list[float] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(bs_mod, "_monotonic", lambda: clock["now"])

    def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock["now"] += seconds

    monkeypatch.setattr(bs_mod, "_sleep", _fake_sleep)
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_MIN_INTERVAL_SECONDS", 0.4)

    stamps: list[float] = []
    for _ in range(3):
        with bs_mod.baostock_session(fake):
            stamps.append(clock["now"])

    assert sleeps, "两次请求之间没有节流 sleep"
    assert stamps[1] - stamps[0] >= 0.4 - 1e-9
    assert stamps[2] - stamps[1] >= 0.4 - 1e-9
    assert fake.login_calls == 1


def test_min_interval_env_fallback(monkeypatch) -> None:
    monkeypatch.setenv("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", "bad")
    assert bs_mod._env_float("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", 0.4) == 0.4
    monkeypatch.setenv("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", "1.5")
    assert bs_mod._env_float("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", 0.4) == 1.5
    monkeypatch.delenv("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", raising=False)
    assert bs_mod._env_float("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", 0.4) == 0.4


def test_blacklist_login_trips_breaker_and_blocks_network(monkeypatch) -> None:
    fake = _FakeBaostock(login_results=[_FakeResult("10001011", "黑名单用户")])
    monkeypatch.setattr(bs_mod, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_COOLDOWN_SECONDS", 3600.0)

    with pytest.raises(bs_mod.DataFetchError):
        with bs_mod.baostock_session(fake):
            pass

    assert fake.login_calls == 1
    assert bs_mod.is_baostock_available() is False
    assert "黑名单" in (bs_mod.baostock_disabled_reason() or "")

    # 冷却期内不再发起任何网络调用
    for _ in range(3):
        with pytest.raises(bs_mod.DataFetchError, match="冷却"):
            with bs_mod.baostock_session(fake):
                fake.query_history_k_data_plus("sh.600519", "date,turn")

    assert fake.login_calls == 1
    assert fake.query_calls == 0


def test_query_blacklist_error_trips_breaker(monkeypatch) -> None:
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_COOLDOWN_SECONDS", 60.0)
    assert bs_mod.note_baostock_error("10001011", "黑名单用户") == "blacklist"
    assert bs_mod.is_baostock_available() is False
    assert "黑名单" in (bs_mod.baostock_disabled_reason() or "")


def test_cooldown_expiry_recovers(monkeypatch) -> None:
    fake = _FakeBaostock(login_results=[_FakeResult("10001011", "黑名单用户")])
    clock = {"now": 5000.0}
    monkeypatch.setattr(bs_mod, "_monotonic", lambda: clock["now"])
    monkeypatch.setattr(bs_mod, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_COOLDOWN_SECONDS", 60.0)

    with pytest.raises(bs_mod.DataFetchError):
        with bs_mod.baostock_session(fake):
            pass
    assert bs_mod.is_baostock_available() is False

    # 冷却到期后恢复：可重新登录并发起查询
    clock["now"] += 61.0
    fake.login_results = [_FakeResult()]
    assert bs_mod.is_baostock_available() is True
    with bs_mod.baostock_session(fake) as bs:
        bs.query_history_k_data_plus("sh.600519", "date,turn")

    assert fake.login_calls == 2
    assert fake.query_calls == 1
    assert bs_mod.baostock_disabled_reason() is None


def test_idle_session_logs_out_and_relogins(monkeypatch) -> None:
    fake = _FakeBaostock()
    clock = {"now": 100.0}
    monkeypatch.setattr(bs_mod, "_monotonic", lambda: clock["now"])
    monkeypatch.setattr(bs_mod, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_IDLE_LOGOUT_SECONDS", 10.0)

    with bs_mod.baostock_session(fake):
        pass
    clock["now"] += 11.0
    with bs_mod.baostock_session(fake):
        pass

    assert fake.login_calls == 2
    assert fake.logout_calls == 1
