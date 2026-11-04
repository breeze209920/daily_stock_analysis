# -*- coding: utf-8 -*-
"""AKShare fetcher 的分钟级 K 线路径（东财 ``klt`` 口径）回归。

背景：能取分钟数据的 Efinance / Pytdx / Baostock 在本机房被结构性禁用
（见 ``data_provider/base.py`` 的 ``DISABLED_FETCHERS`` 说明），分钟级动态预测
因此**没有输入**。这里锁住补上的那条路：请求参数（klt/secid/lmt）、东财字段顺序
（时间,开,收,高,低,量,额——收在高/低之前）、非 A 股与异常的降级语义。
"""

from __future__ import annotations

import pandas as pd
import pytest

from data_provider import akshare_fetcher as af
from data_provider.base import DataFetchError, DataSourceUnavailableError

PAYLOAD = {
    "rc": 0,
    "data": {
        "code": "600519",
        "name": "贵州茅台",
        "klines": [
            "2026-10-16 09:31,1311.57,1303.18,1312.00,1302.57,1552,203000000",
            "2026-10-16 09:32,1303.20,1303.26,1304.60,1301.68,620,80800000",
        ],
    },
}


class _Resp:
    def __init__(self, payload, status: int = 200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def _stub(monkeypatch, payload=PAYLOAD, status: int = 200) -> dict:
    calls: dict = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.update({"url": url, "params": params or {}, "timeout": timeout, "headers": headers})
        return _Resp(payload, status)

    monkeypatch.setattr(af.requests, "get", fake_get)
    # 主源静默期是类级状态，跨用例必须重置，否则后续用例会跳过东财直接打兜底
    monkeypatch.setattr(af.AkshareFetcher, "_minute_primary_blocked_until", 0.0)
    return calls


def test_minute_path_maps_eastmoney_field_order(monkeypatch):
    """字段顺序按东财口径：收在高/低之前，写错会把最高最低对调却看不出来。"""
    calls = _stub(monkeypatch)
    fetcher = af.AkshareFetcher()

    df = fetcher.get_minute_data("600519", days=1, interval="1m")

    for column in ("code", "date", "open", "high", "low", "close", "volume"):
        assert column in df.columns
    first = df.iloc[0]
    assert (float(first["open"]), float(first["close"]), float(first["high"]), float(first["low"])) == (
        1311.57, 1303.18, 1312.00, 1302.57)
    assert calls["url"] == af.EASTMONEY_MINUTE_ENDPOINT
    assert calls["params"]["klt"] == 1
    assert calls["params"]["secid"] == "1.600519"
    assert calls["params"]["fqt"] == 1
    assert calls["params"]["lmt"] >= 240          # 1m：按 days 折算根数
    assert calls["timeout"] == af._MINUTE_HTTP_TIMEOUT


def test_minute_path_supports_coarser_intervals_and_secid_markets(monkeypatch):
    calls = _stub(monkeypatch)
    fetcher = af.AkshareFetcher()

    fetcher.get_minute_data("000001", days=1, interval="5m")
    assert calls["params"]["klt"] == 5
    assert calls["params"]["secid"] == "0.000001"
    assert 20 <= calls["params"]["lmt"] < 240     # 5m 根数远少于 1m

    # 北交所（8 开头）走深市 secid 段
    assert af.AkshareFetcher._eastmoney_minute_secid("830799") == "0.830799"
    assert af.AkshareFetcher._eastmoney_minute_secid("688981") == "1.688981"


def test_minute_path_raises_not_implemented_for_other_markets_and_intervals(monkeypatch):
    _stub(monkeypatch)
    fetcher = af.AkshareFetcher()

    with pytest.raises(NotImplementedError):
        fetcher.get_minute_data("600519", days=1, interval="3m")
    with pytest.raises(NotImplementedError):
        fetcher.get_minute_data("AAPL", days=1, interval="1m")
    with pytest.raises(NotImplementedError):
        fetcher.get_minute_data("00700", days=1, interval="1m")


def test_minute_path_fails_loudly_on_empty_or_error(monkeypatch):
    _stub(monkeypatch, payload={"rc": 0, "data": {"klines": []}})
    fetcher = af.AkshareFetcher()
    with pytest.raises(DataFetchError):
        fetcher.get_minute_data("600519", days=1, interval="1m")

    _stub(monkeypatch, payload=PAYLOAD, status=503)
    with pytest.raises(DataFetchError):
        fetcher.get_minute_data("600519", days=1, interval="1m")


def test_unsupported_minute_source_is_skipped_not_recorded_as_failure(monkeypatch):
    """「该源不支持分钟」必须原样抛 NotImplementedError（manager 据此静默跳过）。

    回归：BaseFetcher.get_minute_data 曾把它包成 DataFetchError，于是 manager 的
    `except NotImplementedError: pass` 是死代码——分钟级盯盘每分钟对每只股票调一次，
    等于持续给**日线源熔断器**喂失败，把好端端的日线源判坏。
    """
    from data_provider.tencent_fetcher import TencentFetcher

    with pytest.raises(NotImplementedError):
        TencentFetcher().get_minute_data("600519", days=1, interval="1m")


def test_minute_path_skips_broken_rows_and_drops_missing_amount(monkeypatch):
    payload = {"rc": 0, "data": {"klines": [
        "2026-10-16 09:31,1311.57,1303.18,1312.00,1302.57,1552",     # 缺成交额
        "2026-10-16 09:32,broken,row",
        "2026-10-16 09:33,1303.20,1303.26,1304.60,1301.68,620",
    ]}}
    _stub(monkeypatch, payload=payload)
    fetcher = af.AkshareFetcher()

    df = fetcher.get_minute_data("600519", days=1, interval="1m")

    assert len(df) == 2                      # 坏行被丢弃，不影响其余
    assert "amount" not in df.columns        # 成交额全缺 → 列不保留
    assert isinstance(df, pd.DataFrame)


SINA_PAYLOAD = [
    {"day": "2026-11-04 11:28:00", "open": "15.150", "high": "15.160",
     "low": "15.120", "close": "15.150", "volume": "117700", "amount": "1781469.0000"},
    {"day": "2026-11-04 11:29:00", "open": "15.150", "high": "15.150",
     "low": "15.130", "close": "15.140", "volume": "98800", "amount": "1496000.0000"},
]


def test_minute_falls_back_to_sina_when_eastmoney_unreachable(monkeypatch):
    """东财被机房拒绝时必须走新浪兜底，否则分钟级预测永远拿不到输入。"""
    calls: list = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params or {}})
        if url == af.EASTMONEY_MINUTE_ENDPOINT:
            raise af.requests.ConnectionError("Connection aborted.")
        return _Resp(SINA_PAYLOAD)

    monkeypatch.setattr(af.requests, "get", fake_get)
    monkeypatch.setattr(af.AkshareFetcher, "_minute_primary_blocked_until", 0.0)
    try:
        df = af.AkshareFetcher().get_minute_data("603278", days=1, interval="1m")

        assert calls[-1]["url"] == af.SINA_MINUTE_ENDPOINT
        assert calls[-1]["params"]["symbol"] == "sh603278"
        assert calls[-1]["params"]["scale"] == 1
        for column in ("code", "date", "open", "high", "low", "close", "volume"):
            assert column in df.columns
        first = df.iloc[0]
        assert (float(first["open"]), float(first["close"])) == (15.15, 15.15)
        assert float(first["high"]) == 15.16
        assert float(first["low"]) == 15.12
        # 东财网络级失败后进入静默期，后续请求别再打不可达端点
        assert af.AkshareFetcher._minute_primary_blocked_until > 0
    finally:
        af.AkshareFetcher._minute_primary_blocked_until = 0.0


def test_minute_raises_when_both_sources_fail(monkeypatch):
    def fake_get(url, params=None, headers=None, timeout=None):
        if url == af.EASTMONEY_MINUTE_ENDPOINT:
            raise af.requests.ConnectionError("blocked")
        return _Resp({"__ERROR": 3, "__ERRORMSG": "Service not valid"})

    monkeypatch.setattr(af.requests, "get", fake_get)
    monkeypatch.setattr(af.AkshareFetcher, "_minute_primary_blocked_until", 0.0)
    try:
        with pytest.raises(DataFetchError):
            af.AkshareFetcher().get_minute_data("603278", days=1, interval="1m")
    finally:
        af.AkshareFetcher._minute_primary_blocked_until = 0.0


def test_sina_minute_retries_once_on_timeout(monkeypatch):
    """机房高峰期单次 Read timeout 不能让面板整行回退成「数据不足」。"""
    import time

    calls: list = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if url == af.SINA_MINUTE_ENDPOINT:
            if len(calls) == 1:
                raise af.requests.Timeout("Read timed out.")
            return _Resp(SINA_PAYLOAD)
        raise af.requests.ConnectionError("blocked")

    monkeypatch.setattr(af.requests, "get", fake_get)
    # 模拟主源静默期内，直接走新浪
    monkeypatch.setattr(af.AkshareFetcher, "_minute_primary_blocked_until",
                        time.time() + 3600)
    try:
        df = af.AkshareFetcher().get_minute_data("603278", days=1, interval="1m")
        assert len(df) == 2
        assert calls.count(af.SINA_MINUTE_ENDPOINT) == 2
    finally:
        af.AkshareFetcher._minute_primary_blocked_until = 0.0


def test_sina_minute_symbol_maps_markets():
    assert af.AkshareFetcher._sina_minute_symbol("600519") == "sh600519"
    assert af.AkshareFetcher._sina_minute_symbol("688981") == "sh688981"
    assert af.AkshareFetcher._sina_minute_symbol("000001") == "sz000001"
    assert af.AkshareFetcher._sina_minute_symbol("300750") == "sz300750"
    assert af.AkshareFetcher._sina_minute_symbol("920690") == "bj920690"


def test_minute_breaker_is_isolated_from_daily_breaker():
    """分钟取数失败只应熔断分钟链路，不能把日线源一起判死（反之亦然）。"""
    from data_provider.base import DataFetcherManager

    class _BrokenMinuteFetcher:
        name = "AkshareFetcher"
        is_local_source = False

        def get_minute_data(self, *args, **kwargs):
            raise DataSourceUnavailableError("minute endpoint blocked")

    manager = DataFetcherManager.__new__(DataFetcherManager)
    manager._fetchers = [_BrokenMinuteFetcher()]
    DataFetcherManager._minute_source_health.reset()
    DataFetcherManager._daily_source_health.reset()
    try:
        for _ in range(3):
            df, source = manager.get_minute_data("600519", days=1, interval="1m")
            assert df is None and source is None
        fetcher = manager._fetchers[0]
        assert DataFetcherManager._daily_source_health.is_available(
            DataFetcherManager._daily_health_key(fetcher, "cn"))
        assert not DataFetcherManager._minute_source_health.is_available(
            DataFetcherManager._minute_health_key(fetcher, "cn"))
    finally:
        DataFetcherManager._minute_source_health.reset()
        DataFetcherManager._daily_source_health.reset()
