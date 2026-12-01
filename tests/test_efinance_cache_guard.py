# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D4a，#2636）：efinance 空缓存投毒防护回归。

- 空/无效快照不进缓存、不记熔断成功，TTL 内不投毒；
- US/HK 提前拒绝；A 股快照与 5 位港股裸码不碰撞；
- 涨跌统计跳过无法识别行，全无效时返回 None 触发 fallback。
"""
import sys
import types
from unittest.mock import patch

import pandas as pd

import data_provider.efinance_fetcher as efinance_fetcher
from data_provider.efinance_fetcher import EfinanceFetcher
from data_provider.realtime_types import get_realtime_circuit_breaker


def setUpModule():
    efinance_fetcher._realtime_cache.update({"data": None, "timestamp": 0, "ttl": 600})
    efinance_fetcher._etf_realtime_cache.update({"data": None, "timestamp": 0, "ttl": 600})
    get_realtime_circuit_breaker().reset()


def tearDownModule():
    efinance_fetcher._realtime_cache.update({"data": None, "timestamp": 0, "ttl": 600})
    efinance_fetcher._etf_realtime_cache.update({"data": None, "timestamp": 0, "ttl": 600})
    get_realtime_circuit_breaker().reset()


def _make_fetcher() -> EfinanceFetcher:
    try:
        return EfinanceFetcher(sleep_min=0, sleep_max=0)
    except TypeError:
        fetcher = EfinanceFetcher()
        fetcher._enforce_rate_limit = lambda: None
        return fetcher


def _fake_ef_module(frame: pd.DataFrame) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        stock=types.SimpleNamespace(get_realtime_quotes=lambda *args, **kwargs: frame)
    )


def _patch_io(fetcher, frame):
    return (
        patch.dict(sys.modules, {"efinance": _fake_ef_module(frame)}),
        patch.object(fetcher, "_set_random_user_agent", return_value=None),
        patch.object(fetcher, "_enforce_rate_limit", return_value=None),
    )


def test_empty_snapshot_is_not_cached():
    fetcher = _make_fetcher()
    cm1, cm2, cm3 = _patch_io(fetcher, pd.DataFrame())
    with cm1, cm2, cm3:
        assert fetcher.get_realtime_quote("600519") is None
    assert efinance_fetcher._realtime_cache["data"] is None

    cm1, cm2, cm3 = _patch_io(fetcher, pd.DataFrame())
    with cm1, cm2, cm3:
        assert fetcher.get_market_stats() is None
    assert efinance_fetcher._realtime_cache["data"] is None

    cm1, cm2, cm3 = _patch_io(fetcher, pd.DataFrame())
    with cm1, cm2, cm3:
        assert fetcher._get_etf_realtime_quote("510300") is None
    assert efinance_fetcher._etf_realtime_cache["data"] is None


def test_us_hk_rejected_without_ashare_collision():
    fetcher = _make_fetcher()
    calls = []
    ashare_df = pd.DataFrame(
        {
            "股票代码": ["000700", "600519"],
            "股票名称": ["模塑科技", "贵州茅台"],
            "最新价": [7.5, 1500.0],
            "涨跌幅": [1.2, 0.5],
        }
    )

    def fake_get_quotes(*args, **kwargs):
        calls.append((args, kwargs))
        return ashare_df

    fake_ef = types.SimpleNamespace(
        stock=types.SimpleNamespace(get_realtime_quotes=fake_get_quotes)
    )
    with patch.dict(sys.modules, {"efinance": fake_ef}):
        assert fetcher.get_realtime_quote("00700") is None
        assert fetcher.get_realtime_quote("HK00700") is None
        assert fetcher.get_realtime_quote("AAPL") is None
    assert calls == []

    # 5 位港股裸码/前缀码/美股代码不得命中 A 股快照的 000700
    _, empty_hk = fetcher._find_quote_row(ashare_df, "股票代码", "00700")
    _, empty_hk_prefixed = fetcher._find_quote_row(ashare_df, "股票代码", "HK00700")
    _, empty_us = fetcher._find_quote_row(ashare_df, "股票代码", "AAPL")
    assert empty_hk.empty and empty_hk_prefixed.empty and empty_us.empty

    # 正常 6 位 A 股可命中（SH 前缀规范化后匹配）
    target, row = fetcher._find_quote_row(ashare_df, "股票代码", "SH600519")
    assert target == "600519" and not row.empty


def test_market_stats_skips_unidentified_and_none_when_all_invalid():
    fetcher = _make_fetcher()
    mixed = pd.DataFrame(
        {
            "股票代码": ["600519", float("nan")],
            "股票名称": ["贵州茅台", float("nan")],
            "最新价": [1500.0, 11.0],
            "昨收": [1500.0, 10.0],
            "成交额": [100_000_000.0, 50_000_000.0],
        }
    )
    stats = fetcher._calc_market_stats(mixed)
    assert stats is not None
    assert stats["limit_up_count"] == 0
    assert stats["flat_count"] == 1
    assert stats["up_count"] == 0

    # 价格/昨收全部无效 → None（触发上层 fallback）
    all_invalid = pd.DataFrame(
        {
            "股票代码": ["600519", "300750"],
            "股票名称": ["贵州茅台", "宁德时代"],
            "最新价": ["--", 11.0],
            "昨收": [1500.0, "--"],
            "成交额": [100_000_000.0, 100_000_000.0],
        }
    )
    assert fetcher._calc_market_stats(all_invalid) is None


def test_market_stats_only_caches_when_stats_valid():
    fetcher = _make_fetcher()
    # 统计不可算（无价格）→ 缓存不得写入
    bad = pd.DataFrame({"股票代码": ["600519"], "最新价": ["-"], "昨收": [1500.0]})
    cm1, cm2, cm3 = _patch_io(fetcher, bad)
    with cm1, cm2, cm3:
        assert fetcher.get_market_stats() is None
    assert efinance_fetcher._realtime_cache["data"] is None

    # 有效快照 + 可算统计 → 缓存写入
    ok = pd.DataFrame(
        {
            "股票代码": ["600519", "000001"],
            "股票名称": ["贵州茅台", "平安银行"],
            "最新价": [1520.0, 9.9],
            "昨收": [1500.0, 11.0],
            "成交额": [100_000_000.0, None],
        }
    )
    cm1, cm2, cm3 = _patch_io(fetcher, ok)
    with cm1, cm2, cm3:
        stats = fetcher.get_market_stats()
    assert stats is not None
    assert efinance_fetcher._realtime_cache["data"] is not None


def test_sector_rankings_drops_invalid_names_and_preserves_caller_df():
    fetcher = _make_fetcher()
    all_invalid = pd.DataFrame({"股票名称": ["半导体", ""], "涨跌幅": ["-", float("nan")]})
    original = all_invalid.copy()
    cm1, cm2, cm3 = _patch_io(fetcher, all_invalid)
    with cm1, cm2, cm3:
        assert fetcher.get_sector_rankings(n=3) is None
    pd.testing.assert_frame_equal(all_invalid, original)
