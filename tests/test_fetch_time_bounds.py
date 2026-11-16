# -*- coding: utf-8 -*-
"""C 的回归守卫：取数耗时有明确上界。

三点各对应线上观察到的一段成本（2026-09-17：单只股票取数 50~320 秒）：
1. ``_call_with_deadline`` —— Baostock 的 login/查询没有超时参数，实测一次登录失败
   可以阻塞 246 秒；
2. ``_baostock_session`` —— 用假模块复现「登录卡住」，断言请求在限时内抛错而不是干等；
3. 日线取数预算 —— 逐源串行尝试时，超过预算必须停止尝试剩余数据源。
"""

from __future__ import annotations

import threading
import time

import pandas as pd
import pytest

from data_provider import baostock_fetcher as bs_mod
from data_provider import base as base_mod

# ── 1. 限时调用助手 ────────────────────────────────────────────────────────

def test_call_with_deadline_returns_value() -> None:
    assert bs_mod._call_with_deadline(lambda: 42, 1.0, "测试") == 42


def test_call_with_deadline_reraises_original_error() -> None:
    def _boom() -> None:
        raise ValueError("原始错误")

    with pytest.raises(ValueError, match="原始错误"):
        bs_mod._call_with_deadline(_boom, 1.0, "测试")


def test_call_with_deadline_times_out_within_deadline() -> None:
    started = time.time()
    with pytest.raises(bs_mod.DataFetchError, match="超时"):
        bs_mod._call_with_deadline(lambda: time.sleep(10), 0.4, "登录", "600519")
    elapsed = time.time() - started

    assert elapsed < 2.0, f"限时没有生效，耗时 {elapsed:.1f}s"


# ── 2. Baostock 登录卡住时请求必须快速失败 ─────────────────────────────────

def test_baostock_session_fails_fast_when_login_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    class _HangingLogin:
        error_code = "0"
        error_msg = ""

        @staticmethod
        def login() -> None:
            time.sleep(10)

        @staticmethod
        def logout() -> "_HangingLogin":
            return _HangingLogin()

    fetcher = bs_mod.BaostockFetcher()
    monkeypatch.setattr(bs_mod, "_BAOSTOCK_LOGIN_TIMEOUT", 0.4)
    monkeypatch.setattr(fetcher, "_get_baostock", lambda: _HangingLogin())

    started = time.time()
    with pytest.raises(bs_mod.DataFetchError, match="登录 超时|登录超时|超时"):
        with fetcher._baostock_session():
            pass
    elapsed = time.time() - started

    assert elapsed < 2.0, f"登录卡住时没有限时退出，耗时 {elapsed:.1f}s"


# ── 3. 日线取数预算 ────────────────────────────────────────────────────────

class _FailingFetcher(base_mod.BaseFetcher):
    """构造即失败并把调用记进 calls 的假数据源。"""

    priority = 0

    def __init__(self, name: str, calls: list, sleep_seconds: float) -> None:
        self.name = name  # type: ignore[misc]
        self._calls = calls
        self._sleep_seconds = sleep_seconds

    def _fetch_raw_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
        raise NotImplementedError

    def _normalize_data(self, df, stock_code):  # noqa: ANN001
        raise NotImplementedError

    def get_daily_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
        self._calls.append(self.name)
        time.sleep(self._sleep_seconds)
        raise base_mod.DataFetchError(f"{self.name} 故意失败")


def test_daily_fetch_stops_after_budget_is_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list = []
    slow = _FailingFetcher("Slow", calls, 0.35)
    never = [_FailingFetcher(f"Never{i}", calls, 0.0) for i in range(1, 4)]

    manager = base_mod.DataFetcherManager()
    monkeypatch.setattr(manager, "_get_fetchers_snapshot", lambda: [slow, *never])
    monkeypatch.setattr(
        manager, "_filter_fetchers_by_capability", lambda fetchers, capability=None: fetchers
    )
    monkeypatch.setattr(base_mod, "_DAILY_FETCH_BUDGET_SECONDS", 0.2)

    started = time.time()
    with pytest.raises(base_mod.DataFetchError) as excinfo:
        manager.get_daily_data("600519")
    elapsed = time.time() - started

    assert "预算耗尽" in str(excinfo.value), str(excinfo.value)
    assert calls == ["Slow"], f"预算用尽后仍在尝试其它数据源: {calls}"
    assert elapsed < 2.0, f"预算没有生效，耗时 {elapsed:.1f}s"


def test_single_attempt_is_capped_and_fails_over(monkeypatch: pytest.MonkeyPatch) -> None:
    """单个数据源卡住时必须被硬超时切走，而不是拖住整个请求。

    这一条与上一条的区别：预算只保证「不再尝试后续源」，管不住**当前这个源自己
    耗的时间**（线上 akshare 单源 30s+ 时整请求到 78 秒）；本用例断言的是它被限时
    截断并且**确实切到了下一个源**。
    """

    class _HangingFetcher(_FailingFetcher):
        def get_daily_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self._calls.append(self.name)
            time.sleep(10.0)
            raise base_mod.DataFetchError("不该走到这里：本应已被限时截断")

    calls: list = []
    hanging = _HangingFetcher("Hanging", calls, 0.0)
    fast_fail = _FailingFetcher("FastFail", calls, 0.0)

    manager = base_mod.DataFetcherManager()
    monkeypatch.setattr(manager, "_get_fetchers_snapshot", lambda: [hanging, fast_fail])
    monkeypatch.setattr(
        manager, "_filter_fetchers_by_capability", lambda fetchers, capability=None: fetchers
    )
    monkeypatch.setattr(base_mod, "_DAILY_SOURCE_TIMEOUT_SECONDS", 0.4)
    monkeypatch.setattr(base_mod, "_DAILY_FETCH_BUDGET_SECONDS", 30.0)

    started = time.time()
    with pytest.raises(base_mod.DataFetchError) as excinfo:
        manager.get_daily_data("600519")
    elapsed = time.time() - started

    assert calls == ["Hanging", "FastFail"], f"没有切到下一个数据源: {calls}"
    assert "超时" in str(excinfo.value), str(excinfo.value)
    assert elapsed < 3.0, f"单次尝试没有被限时截断，耗时 {elapsed:.1f}s"


def test_us_route_single_attempt_is_capped_and_fails_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """美股专用路由同样必须有单源硬超时。

    此前美股分支直接调 ``_call_fetcher_method``（没有 ``_call_daily_with_deadline``），
    一个慢源可以长期占住并发槽位、把整请求上界顶破；本用例与上一条的区别只在于
    走的是 ``market == "us"`` 的专用路由，断言口径必须一致。
    """

    class _HangingUsFetcher(_FailingFetcher):
        def get_daily_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self._calls.append(self.name)
            time.sleep(10.0)
            raise base_mod.DataFetchError("不该走到这里：本应已被限时截断")

    calls: list = []
    hanging = _HangingUsFetcher("FinnhubFetcher", calls, 0.0)
    fast_fail = _FailingFetcher("YfinanceFetcher", calls, 0.0)

    manager = base_mod.DataFetcherManager()
    base_mod.DataFetcherManager.reset_daily_source_health()
    seen_markets: list = []

    def _keep_all_fetchers(fetchers, market):
        # ``_filter_daily_fetchers_for_market`` 只在 market != "cn" 时被调用，
        # 因此记录到的市场值可直接证明本次走的是美股专用路由而不是 CN 通用循环。
        seen_markets.append(market)
        return fetchers

    monkeypatch.setattr(manager, "_get_fetchers_snapshot", lambda: [hanging, fast_fail])
    monkeypatch.setattr(
        manager, "_filter_fetchers_by_capability", lambda fetchers, capability=None: fetchers
    )
    monkeypatch.setattr(manager, "_filter_daily_fetchers_for_market", _keep_all_fetchers)
    monkeypatch.setattr(manager, "_longbridge_preferred", lambda capability=None: False)
    monkeypatch.setattr(base_mod, "_DAILY_SOURCE_TIMEOUT_SECONDS", 0.4)
    monkeypatch.setattr(base_mod, "_DAILY_FETCH_BUDGET_SECONDS", 30.0)

    try:
        started = time.time()
        with pytest.raises(base_mod.DataFetchError) as excinfo:
            manager.get_daily_data("AAPL")
        elapsed = time.time() - started
    finally:
        base_mod.DataFetcherManager.reset_daily_source_health()

    assert seen_markets == ["us"], f"没有走美股专用路由，实际 market={seen_markets}"
    assert calls == ["FinnhubFetcher", "YfinanceFetcher"], f"没有切到下一个数据源: {calls}"
    assert "超时" in str(excinfo.value), str(excinfo.value)
    assert elapsed < 3.0, f"美股路由的单次尝试没有被限时截断，耗时 {elapsed:.1f}s"


def test_realtime_alignment_is_capped_without_losing_the_series(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取数成功后的「实时行情对齐」卡住时，必须限时跳过，而不是把整请求拖长。

    这一步在取数循环之外，既不受单源超时也不受整请求预算管辖（线上实测单次 4.81s），
    正是「整请求上界 = 预算 + 一次后处理」的来源。
    """

    class _OkFetcher(_FailingFetcher):
        def get_daily_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self._calls.append(self.name)
            return pd.DataFrame({"date": ["2026-09-16"], "close": [1.0]})

    calls: list = []
    ok_fetcher = _OkFetcher("Ok", calls, 0.0)

    manager = base_mod.DataFetcherManager()
    monkeypatch.setattr(manager, "_get_fetchers_snapshot", lambda: [ok_fetcher])
    monkeypatch.setattr(
        manager, "_filter_fetchers_by_capability", lambda fetchers, capability=None: fetchers
    )
    monkeypatch.setattr(base_mod, "_REALTIME_ALIGN_TIMEOUT_SECONDS", 0.4)
    monkeypatch.setattr(manager, "get_realtime_quote", lambda *a, **kw: time.sleep(10.0))

    started = time.time()
    df, source = manager.get_daily_data("600519")
    elapsed = time.time() - started

    assert source == "Ok", f"序列本身不该丢，实际 source={source}"
    assert df is not None and len(df) == 1, "对齐超时不应影响返回的序列"
    assert elapsed < 3.0, f"实时行情对齐没有被限时，耗时 {elapsed:.1f}s"


def test_explicit_historical_end_date_skips_realtime_alignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式历史截止日不能用当前实时报价追加不存在的交易日。"""

    class _OkFetcher(_FailingFetcher):
        def get_daily_data(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self._calls.append(self.name)
            return pd.DataFrame({"date": ["2026-09-18"], "close": [1.0]})

    calls: list = []
    ok_fetcher = _OkFetcher("Ok", calls, 0.0)

    manager = base_mod.DataFetcherManager()
    monkeypatch.setattr(manager, "_get_fetchers_snapshot", lambda: [ok_fetcher])
    monkeypatch.setattr(
        manager,
        "_filter_fetchers_by_capability",
        lambda fetchers, capability=None: fetchers,
    )
    monkeypatch.setattr(
        manager,
        "get_realtime_quote",
        lambda *args, **kwargs: pytest.fail("历史截止日不应请求实时行情"),
    )

    df, source = manager.get_daily_data("600519", end_date="2026-09-18")

    assert source == "Ok"
    assert list(df["date"]) == ["2026-09-18"]


# ── 4. 实例锁被遗弃线程占用时必须快速失败 ───────────────────────────────────

class _LockProbeFetcher:
    """只暴露 ``_call_fetcher_method`` 需要的 name / 目标方法。"""

    name = "LockProbeFetcher"

    def get_daily_data(self, stock_code: str) -> str:
        return stock_code


def test_call_fetcher_method_fails_fast_when_instance_lock_is_abandoned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """看守线程超时被遗弃后仍可能握着实例锁，调用方不能无限等。

    2026-11-16 线上：dsa-ledger-market 的主线程停在对 per-fetcher 锁的 futex 等待上，
    持锁线程阻塞在无响应的 socket 读里，整轮台账零 CPU 卡死 30+ 分钟。
    """
    manager = object.__new__(base_mod.DataFetcherManager)
    fetcher = _LockProbeFetcher()
    lock = manager._get_fetcher_call_lock(fetcher)

    holder_ready = threading.Event()
    release = threading.Event()

    def _hold_lock() -> None:
        with lock:
            holder_ready.set()
            release.wait(5.0)

    holder = threading.Thread(target=_hold_lock, daemon=True)
    holder.start()
    try:
        assert holder_ready.wait(2.0), "持锁线程未能就绪"
        monkeypatch.setattr(base_mod, "_FETCHER_CALL_LOCK_TIMEOUT_SECONDS", 0.3)

        started = time.time()
        with pytest.raises(base_mod.DataFetchError, match="等待实例锁超时"):
            manager._call_fetcher_method(fetcher, "get_daily_data", "600519")
        elapsed = time.time() - started
    finally:
        release.set()
        holder.join(2.0)

    assert elapsed < 2.0, f"锁等待没有封顶，耗时 {elapsed:.1f}s"


def test_call_fetcher_method_passes_through_when_lock_is_free() -> None:
    manager = object.__new__(base_mod.DataFetcherManager)

    assert manager._call_fetcher_method(_LockProbeFetcher(), "get_daily_data", "600519") == "600519"


# ── 5. yfinance 调用显式带超时 ──────────────────────────────────────────────

def test_yf_calls_pass_explicit_timeout() -> None:
    from data_provider import yfinance_fetcher as yf_mod

    seen: dict = {}

    def _fake(*args, **kwargs):  # noqa: ANN002, ANN003
        seen.update(kwargs)
        return "ok"

    assert yf_mod._call_yf_with_timeout(_fake, period="10d") == "ok"
    assert seen["timeout"] == yf_mod._YF_HTTP_TIMEOUT_SECONDS


def test_yf_calls_fall_back_when_timeout_kwarg_unsupported() -> None:
    """老版本没有 timeout 形参时应回退，但真实 TypeError 不能被吞掉。"""
    from data_provider import yfinance_fetcher as yf_mod

    seen: dict = {}

    def _legacy(*args, **kwargs):  # noqa: ANN002, ANN003
        if "timeout" in kwargs:
            raise TypeError("history() got an unexpected keyword argument 'timeout'")
        seen.update(kwargs)
        return "ok"

    assert yf_mod._call_yf_with_timeout(_legacy, period="10d") == "ok"
    assert "timeout" not in seen


def test_yf_calls_do_not_swallow_unrelated_type_error() -> None:
    from data_provider import yfinance_fetcher as yf_mod

    def _broken(*args, **kwargs):  # noqa: ANN002, ANN003
        raise TypeError("bad operand type")

    with pytest.raises(TypeError, match="bad operand type"):
        yf_mod._call_yf_with_timeout(_broken, period="10d")
