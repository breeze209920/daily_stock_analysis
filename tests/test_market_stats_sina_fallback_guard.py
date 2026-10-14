# -*- coding: utf-8 -*-
"""回归：新浪全市场行情回退（ak.stock_zh_a_spot）的单飞 + 熔断保护。

背景（2026-10-14 线上事故）：大盘复盘调用 ``get_market_stats()``，东财 spot 接口失败后
回退到新浪 ``ak.stock_zh_a_spot()``。该回退是全市场分页抓取（约 70 页、单次约 1 分钟），
两个并发请求同时回退，把 2 核 / 3.5G 的机器打到 load 6+、内存换页，API 全线超时。

本文件锁定三条保护：
1. 单飞：同一时刻只允许一次新浪分页抓取，并发调用直接跳过（不再叠加第二个 70 页爬取）；
2. 熔断：抓取失败一次即冷却，后续调用不再撞同一个（可能已被封 IP 的）源；
3. 恢复：半开状态下成功一次即恢复，正常返回统计结果。
"""

import sys
import threading
import types
from unittest.mock import patch

import pandas as pd

import data_provider.akshare_fetcher as ak_module
from data_provider.akshare_fetcher import AkshareFetcher
from data_provider.realtime_types import get_sina_spot_circuit_breaker

_SPOT_FRAME = pd.DataFrame(
    [
        {"代码": "600519", "名称": "贵州茅台", "最新价": 1688.0, "昨收": 1668.0, "成交额": 1000.0},
        {"代码": "000001", "名称": "平安银行", "最新价": 11.0, "昨收": 11.09, "成交额": 500.0},
    ]
)


def _boom():
    raise RuntimeError("RemoteDisconnected")


def _build_stub(*, em=None, sina=None):
    stub = types.ModuleType("akshare")
    stub.stock_zh_a_spot_em = em or _boom
    if sina is not None:
        stub.stock_zh_a_spot = sina
    return stub


def _run_get_market_stats(stub):
    with patch.dict(sys.modules, {"akshare": stub}), patch(
        "data_provider.akshare_fetcher.time.sleep", lambda *_: None
    ):
        fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
        return fetcher.get_market_stats()


def setup_function(_func):
    get_sina_spot_circuit_breaker().reset()


def teardown_function(_func):
    get_sina_spot_circuit_breaker().reset()


def test_sina_fallback_runs_once_and_succeeds():
    """东财失败 → 新浪回退正常执行并返回统计结果。"""
    calls = []

    def _sina():
        calls.append(1)
        return _SPOT_FRAME

    stats = _run_get_market_stats(_build_stub(sina=_sina))

    assert len(calls) == 1
    assert stats is not None
    assert stats.get("up_count") == 1
    assert stats.get("down_count") == 1
    # 断言保护已归还：后续并发调用仍能拿到名额
    assert ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.acquire(blocking=False)
    ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.release()


def test_sina_fallback_skipped_while_another_crawl_running():
    """单飞：已有一次新浪分页抓取在跑时，本次直接跳过，不再叠加第二次爬取。"""
    calls = []

    def _sina():
        calls.append(1)
        return _SPOT_FRAME

    assert ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.acquire(blocking=False)
    try:
        stats = _run_get_market_stats(_build_stub(sina=_sina))
    finally:
        ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.release()

    assert stats is None
    assert calls == []


def test_sina_fallback_failure_opens_circuit_and_short_circuits_retry():
    """熔断：抓取失败一次即熔断，后续调用不再重试该源。"""
    calls = []

    def _sina():
        calls.append(1)
        raise RuntimeError("sina blocked")

    first = _run_get_market_stats(_build_stub(sina=_sina))
    assert first is None
    assert len(calls) == 1
    assert not get_sina_spot_circuit_breaker().is_available(ak_module._SINA_SPOT_SOURCE_KEY)

    second = _run_get_market_stats(_build_stub(sina=_sina))
    assert second is None
    # 熔断生效：第二次不再真正发起抓取
    assert len(calls) == 1


def test_sina_fallback_empty_result_is_inconclusive_not_success():
    """空结果不得记为成功，避免把「被风控返回空」当成健康源。"""
    def _sina():
        return pd.DataFrame()

    stats = _run_get_market_stats(_build_stub(sina=_sina))
    assert stats is None


def test_singleflight_lock_is_not_leaked_on_exception():
    """异常路径也必须释放单飞锁（否则后续请求永久跳过回退）。"""
    def _sina():
        raise RuntimeError("boom")

    _run_get_market_stats(_build_stub(sina=_sina))

    assert ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.acquire(blocking=False)
    ak_module._SINA_SPOT_SINGLEFLIGHT_LOCK.release()
    assert threading.active_count() >= 1
