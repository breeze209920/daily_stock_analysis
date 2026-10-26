# -*- coding: utf-8 -*-
"""实时行情降级链的熔断与「全量刷新隔离」回归测试。

背景（2026-10-25 线上）：批量 `/api/v1/realtime/quotes` 端到端从正常约 1s 恶化到
17~22s。两个放大器：

1. 默认降级链 em → sina → tencent 里，sina 被风控（HTTP 403，5s 才返回），而这条
   降级链当时**没有过熔断**，每只票都要白等一遍才轮到 tencent。
2. 东财 em 走的是 ``ak.stock_zh_a_spot_em()`` 全市场抓取（2 次尝试 × 上游超时），
   多个批量请求同时冷启动会各自跑一遍，把上游闸门槽位占满。

这里固定两条契约：降级链要过熔断；全量刷新同一时刻只允许一个线程执行，其余立即
放弃该源。
"""

import sys
import types

import data_provider.akshare_fetcher  # noqa: F401  - 先在 patch 之前完成导入，避免固化 mock
import data_provider.akshare_fetcher as ak_module
from data_provider.akshare_fetcher import AkshareFetcher
from data_provider.realtime_types import get_realtime_circuit_breaker

from unittest.mock import patch


def _make_fetcher() -> AkshareFetcher:
    with patch(
        "data_provider.akshare_fetcher.get_config",
        return_value=types.SimpleNamespace(enable_eastmoney_patch=False),
    ):
        return AkshareFetcher(sleep_min=0.0, sleep_max=0.0)


def _open_breaker(source: str) -> None:
    breaker = get_realtime_circuit_breaker()
    for _ in range(3):
        breaker.record_failure(source, "test: forced open")


def test_sina_fallback_is_skipped_when_breaker_open():
    breaker = get_realtime_circuit_breaker()
    breaker.reset()
    _open_breaker("akshare_sina")
    assert breaker.is_available("akshare_sina") is False

    fetcher = _make_fetcher()
    try:
        with patch.object(fetcher, "_get_stock_realtime_quote_em", return_value=None), patch.object(
            fetcher, "_get_stock_realtime_quote_sina", return_value=None
        ) as sina_mock, patch.object(
            fetcher, "_get_stock_realtime_quote_tencent", return_value="tencent-quote"
        ) as tencent_mock:
            quote = fetcher.get_realtime_quote("600519")

        assert quote == "tencent-quote"
        sina_mock.assert_not_called()
        tencent_mock.assert_called_once_with("600519")
    finally:
        breaker.reset()


def test_sina_fallback_runs_when_breaker_closed():
    breaker = get_realtime_circuit_breaker()
    breaker.reset()

    fetcher = _make_fetcher()
    try:
        with patch.object(fetcher, "_get_stock_realtime_quote_em", return_value=None), patch.object(
            fetcher, "_get_stock_realtime_quote_sina", return_value="sina-quote"
        ) as sina_mock, patch.object(
            fetcher, "_get_stock_realtime_quote_tencent", return_value="tencent-quote"
        ) as tencent_mock:
            quote = fetcher.get_realtime_quote("600519")

        assert quote == "sina-quote"
        sina_mock.assert_called_once_with("600519")
        tencent_mock.assert_not_called()
    finally:
        breaker.reset()


def test_em_snapshot_refresh_skips_when_another_thread_is_refreshing():
    """抢不到全量刷新锁时必须立刻返回 None，不能阻塞等分钟级抓取。"""
    breaker = get_realtime_circuit_breaker()
    breaker.reset()
    ak_module._realtime_cache.update(
        {"data": None, "timestamp": 0, "ttl": ak_module._REALTIME_FULL_CACHE_TTL}
    )

    def _must_not_call():
        raise AssertionError("已有线程在刷新时不应再次触发 ak.stock_zh_a_spot_em()")

    stub = types.ModuleType("akshare")
    stub.stock_zh_a_spot_em = _must_not_call

    fetcher = _make_fetcher()
    assert ak_module._realtime_em_refresh_lock.acquire(blocking=False) is True
    try:
        with patch.dict(sys.modules, {"akshare": stub}):
            quote = fetcher._get_stock_realtime_quote_em("600519")
    finally:
        ak_module._realtime_em_refresh_lock.release()
        breaker.reset()

    assert quote is None
    # 缓存不能被这次「跳过」写脏
    assert ak_module._realtime_cache["data"] is None
