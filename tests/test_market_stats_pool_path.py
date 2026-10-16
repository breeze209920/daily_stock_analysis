# -*- coding: utf-8 -*-
"""``get_market_stats`` 的「共享池优先」分路回归（按 purpose 门控）。

分钟级盯盘（purpose="intraday_exec"）不该触发全市场实时快照抓取——
那是整条链最重的一段；其他 purpose（大盘复盘、开盘前研判等）保持原行为。
"""

from __future__ import annotations

import pytest

from data_provider import base as dp_base


class _SpyFetcher:
    """假数据源：只记录有没有被调用。"""

    name = "SpyFetcher"
    priority = 9

    def __init__(self):
        self.calls = 0

    def get_market_stats(self):
        self.calls += 1
        return {"up_count": 1, "down_count": 1, "flat_count": 0,
                "limit_up_count": 0, "limit_down_count": 0, "stats_source": "spy"}


@pytest.fixture()
def manager(monkeypatch):
    # 构造一个只有 spy 数据源的 manager，并把「是否在交易时段」固定为 True：
    # 交易时段内 align_market_stats 会原样返回（不被仓库覆盖），断言才稳定。
    monkeypatch.setattr(dp_base, "_cn_is_trading_session", lambda: True)
    m = dp_base.DataFetcherManager.__new__(dp_base.DataFetcherManager)
    spy = _SpyFetcher()
    m._fetchers = [spy]
    monkeypatch.setattr(dp_base.DataFetcherManager, "_get_tickflow_fetcher",
                        staticmethod(lambda self=None: None), raising=False)
    return m, spy


def test_intraday_purpose_uses_pool_and_never_touches_fetchers(manager, monkeypatch):
    m, spy = manager
    monkeypatch.setattr(
        "src.services.stock_pool.aggregate_market_snapshot",
        lambda **kwargs: {"up_count": 3000, "down_count": 1800, "flat_count": 200,
                          "limit_up_count": 40, "limit_down_count": 3,
                          "stats_source": "pool", "pool_fresh": 5000},
    )

    stats = m.get_market_stats(purpose="intraday_exec", force_refresh=True)

    assert stats["stats_source"] == "pool"
    assert (stats["up_count"], stats["down_count"]) == (3000, 1800)
    assert spy.calls == 0                    # 关键：一次实时源都没打


def test_intraday_purpose_falls_back_when_pool_insufficient(manager, monkeypatch):
    """池子覆盖不足 → 回落真实时源（行为与优化前一致）。"""
    m, spy = manager
    monkeypatch.setattr(
        "src.services.stock_pool.aggregate_market_snapshot", lambda **kwargs: None)

    stats = m.get_market_stats(purpose="intraday_exec", force_refresh=True)

    assert spy.calls == 1
    assert stats["stats_source"] == "spy"


def test_other_purposes_keep_the_old_path(manager, monkeypatch):
    """非分钟级盯盘的其他口径不受这次优化影响（池子聚合根本不该被调用）。"""
    m, spy = manager
    called = {"pool": 0}

    def _pool(**kwargs):
        called["pool"] += 1
        return {"up_count": 9, "down_count": 9, "stats_source": "pool"}

    monkeypatch.setattr("src.services.stock_pool.aggregate_market_snapshot", _pool)

    stats = m.get_market_stats(purpose="market_review", force_refresh=True)

    assert called["pool"] == 0
    assert spy.calls == 1
    assert stats["stats_source"] == "spy"


def test_intraday_purpose_extends_cache_ttl(manager, monkeypatch):
    """同一份全市场统计对分钟级盯盘多留一会儿：两次调用只打一次实时源。"""
    m, spy = manager
    monkeypatch.setattr(
        "src.services.stock_pool.aggregate_market_snapshot", lambda **kwargs: None)
    monkeypatch.setenv("INTRADAY_MARKET_STATS_TTL_SECONDS", "1800")
    dp_base.DataFetcherManager.clear_market_stats_cache_for_tests()

    first = m.get_market_stats(purpose="intraday_exec", force_refresh=True)
    second = m.get_market_stats(purpose="intraday_exec")

    assert first["stats_source"] == "spy" and second["stats_source"] == "spy"
    assert spy.calls == 1                     # 第二次命中缓存，没有重抓
    key = next(iter(dp_base.DataFetcherManager._market_stats_cache))
    _expires, _stats = dp_base.DataFetcherManager._market_stats_cache[key]
    remaining = _expires - __import__("time").monotonic()
    assert remaining > 1500                   # 盘中默认 60s，这里被拉长到 30 分钟量级


def test_intraday_cache_ttl_is_configurable_and_never_below_a_minute(manager, monkeypatch):
    m, spy = manager
    monkeypatch.setattr(
        "src.services.stock_pool.aggregate_market_snapshot", lambda **kwargs: None)

    monkeypatch.setenv("INTRADAY_MARKET_STATS_TTL_SECONDS", "5")     # 低于下限 → 收敛到 60s
    assert dp_base._intraday_market_stats_ttl_seconds() == 60.0
    monkeypatch.setenv("INTRADAY_MARKET_STATS_TTL_SECONDS", "bad")   # 非法值 → 默认 1800
    assert dp_base._intraday_market_stats_ttl_seconds() == 1800.0
    monkeypatch.setenv("INTRADAY_MARKET_STATS_TTL_SECONDS", "300")
    assert dp_base._intraday_market_stats_ttl_seconds() == 300.0
    assert spy.calls == 0
