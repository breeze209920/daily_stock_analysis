# -*- coding: utf-8 -*-
"""大盘情绪分共享 SWR 缓存回归测试（性能复查 2026-12-19）。

锁定三类行为：
    1. stale-while-revalidate：首读/过期读都不因查库阻塞调用方；
    2. 事件驱动失效：generation 递增，写入后新值即时生效；
    3. 单一实现：KLinePredictor 与 TrendForecastService 都委托到共享缓存，
       不再各自同步查库。
"""

from __future__ import annotations

import time

import pytest

import src.services.market_sentiment_cache as cache


@pytest.fixture(autouse=True)
def _reset_cache_state(monkeypatch):
    """每个用例隔离模块级缓存状态，避免相互污染。"""
    # 前序用例的后台刷新线程可能仍在途（_do_refresh 调用模块全局 _load，
    # 会与当前用例 monkeypatch 的 _load 交错），先等在途刷新收尾再重置状态。
    deadline = time.monotonic() + 1.0
    while cache._refreshing and time.monotonic() < deadline:
        time.sleep(0.005)
    monkeypatch.setattr(cache, "_value", None)
    monkeypatch.setattr(cache, "_loaded_at", 0.0)
    monkeypatch.setattr(cache, "_refreshing", False)
    monkeypatch.setattr(cache, "_generation", 0)
    # 默认快查库，避免用例意外挂住；需要测慢查库的用例自行覆盖
    monkeypatch.setattr(cache, "_load", lambda: 55.0)
    yield


def test_first_read_returns_none_without_blocking(monkeypatch):
    """首次未加载：立即返回 None，后台刷新不占调用方路径。"""
    def slow_load():
        time.sleep(0.05)
        return 62.5

    monkeypatch.setattr(cache, "_load", slow_load)
    start = time.perf_counter()
    value = cache.get_market_sentiment()
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert value is None
    assert elapsed_ms < 20, f"首读不应等待查库，实测 {elapsed_ms:.1f}ms"


def test_background_refresh_fills_cache(monkeypatch):
    """后台刷新完成后缓存被写入新值，后续读取直接命中。"""
    monkeypatch.setattr(cache, "_load", lambda: 62.5)
    assert cache.get_market_sentiment() is None  # 触发后台刷新

    deadline = time.time() + 1.0
    while cache._value is None and time.time() < deadline:
        time.sleep(0.005)

    assert cache._value == 62.5
    # 缓存新鲜时再次读取直接返回，不触发刷新
    assert cache.get_market_sentiment() == 62.5


def test_stale_read_returns_old_value_without_blocking(monkeypatch):
    """缓存过期：返回旧值 + 后台刷新，调用方不阻塞。"""
    def slow_load():
        time.sleep(0.05)
        return 77.0

    cache._value = 55.0
    cache._loaded_at = time.monotonic() - 999  # 强制过期
    monkeypatch.setattr(cache, "_load", slow_load)

    start = time.perf_counter()
    value = cache.get_market_sentiment()
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert value == 55.0, "过期读应返回旧值（SWR）"
    assert elapsed_ms < 20, f"过期读不应等待查库，实测 {elapsed_ms:.1f}ms"


def test_invalidate_bumps_generation_and_forces_refresh(monkeypatch):
    """事件失效：generation 递增、loaded_at 归零，下次读取触发后台刷新。"""
    cache._value = 40.0
    cache._loaded_at = time.monotonic()
    gen_before = cache._generation

    cache.invalidate_market_sentiment_cache()

    assert cache._generation == gen_before + 1
    assert cache._loaded_at == 0.0
    # 失效后旧值仍在（SWR 语义），但已标记需要刷新
    monkeypatch.setattr(cache, "_load", lambda: 68.0)
    assert cache.get_market_sentiment() == 40.0
    deadline = time.time() + 1.0
    while cache._value == 40.0 and time.time() < deadline:
        time.sleep(0.005)
    assert cache._value == 68.0, "失效后新值应即时生效"


def test_warm_cache_loads_synchronously(monkeypatch):
    """预热入口：同步加载并写入缓存，供启动/基准场景显式调用。"""
    monkeypatch.setattr(cache, "_load", lambda: 71.0)
    value = cache.warm_market_sentiment_cache()
    assert value == 71.0
    assert cache._value == 71.0
    assert cache.get_market_sentiment() == 71.0


def test_single_flight_no_duplicate_refresh(monkeypatch):
    """并发过期读只触发一次后台刷新（single-flight）。"""
    import threading

    loads = []
    started = threading.Event()
    release = threading.Event()

    def counting_load():
        started.set()
        release.wait(5.0)
        loads.append(1)
        return 60.0

    cache._value = 50.0
    cache._loaded_at = time.monotonic() - 999
    monkeypatch.setattr(cache, "_load", counting_load)

    # 并发触发多次读取
    for _ in range(5):
        cache.get_market_sentiment()

    # 用事件同步后台线程：先确认刷新已开始，再放行，避免慢机上“线程还没跑到”的假失败
    assert started.wait(5.0), "后台刷新线程未启动"
    release.set()
    deadline = time.monotonic() + 5.0
    while cache._refreshing and time.monotonic() < deadline:
        time.sleep(0.005)

    assert len(loads) == 1, f"并发只应刷新一次，实测 {len(loads)} 次"


def test_both_consumers_delegate_to_shared_cache(monkeypatch):
    """两处消费者都委托到共享缓存，不各自查库。"""
    from src.core.kline_predictor import _cached_market_sentiment
    from src.services.trend_forecast_service import _get_market_sentiment_cached

    monkeypatch.setattr(cache, "_load", lambda: 66.0)
    cache.warm_market_sentiment_cache()

    assert _cached_market_sentiment() == 66.0
    assert _get_market_sentiment_cached() == 66.0


def test_market_sentiment_cache_has_no_api_dependency():
    """共享缓存模块不得反向依赖 api 层（架构护栏）。"""
    import ast
    from pathlib import Path

    path = Path(cache.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("api"):
            pytest.fail(f"缓存模块不得 import api 层: {node.module}")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("api"):
                    pytest.fail(f"缓存模块不得 import api 层: {alias.name}")
