# -*- coding: utf-8 -*-
"""zzshare 复盘适配的离线单测：涨停池映射、连板天梯、热股映射与开关降级。"""

from __future__ import annotations

import pandas as pd
import pytest

from data_provider import zzshare_review_fetcher as zzr


class _FakeApi:
    def __init__(self, limit_up=None, hot=None):
        self._limit_up = limit_up or []
        self._hot = hot or []

    def uplimit_stocks(self, date1=None):
        return self._limit_up

    def ths_hot_top(self, date1=None, top_n=100):
        return self._hot


_LIMIT_UP = [
    {
        "stock_code": "002268", "stock_name": "电科网安", "up_limit_keep_times": "3",
        "up_limit_desc": "5天3板", "up_limit_time": "09:30",
        "fd_close": 2.52, "fd_max": 10.66, "amount": 2.7,
        "market_c": 143.0, "market_c_c": 142.91,
    },
    {
        "stock_code": "600519", "stock_name": "贵州茅台", "up_limit_keep_times": "1",
        "up_limit_desc": "3天1板", "up_limit_time": "10:15",
        "fd_close": None, "fd_max": 1.2, "amount": 5.0,
        "market_c": 18000.0, "market_c_c": 17900.0,
    },
]

_HOT = [
    {"symbol_code": "000158", "symbol_name": "常山北明", "rank": 1, "last_pct": 9.98, "last_price": 22.36},
    {"symbol_code": "002242", "symbol_name": "九阳股份", "rank": 2, "last_pct": -10.0, "last_price": 36.99},
]


def test_limit_up_pool_maps_to_eastmoney_columns(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(_LIMIT_UP))

    frame = zzr.fetch_limit_up_pool("20261204")

    assert isinstance(frame, pd.DataFrame)
    assert set(frame["代码"]) == {"002268", "600519"}
    first = frame[frame["代码"] == "002268"].iloc[0]
    assert first["连板数"] == 3
    assert first["涨停统计"] == "5天3板"
    assert first["封板资金"] == pytest.approx(2.52e8)
    assert first["流通市值"] == pytest.approx(142.91e8)
    assert first["成交额"] == pytest.approx(2.7e8)
    assert first["首次封板时间"] == "09:30"
    # 上游无行业/炸板数据时不虚构列，下游按列存在性保护
    assert "所属行业" not in frame.columns
    assert "炸板次数" not in frame.columns


def test_limit_up_pool_uses_fd_max_when_fd_close_missing(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(_LIMIT_UP))

    frame = zzr.fetch_limit_up_pool("20261204")
    row = frame[frame["代码"] == "600519"].iloc[0]
    assert row["封板资金"] == pytest.approx(1.2e8)


def test_limit_up_pool_dedupes_intraday_snapshots(monkeypatch):
    """上游按盘中快照逐条返回，同一代码应只保留最新一条（成交额最大）。"""
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    snapshots = [
        {"stock_code": "002298", "stock_name": "中电兴发", "id": 1, "amount": 1.0, "fd_close": 0.5},
        {"stock_code": "002298", "stock_name": "中电兴发", "id": 3, "amount": 3.0, "fd_close": 1.5},
        {"stock_code": "002298", "stock_name": "中电兴发", "id": 2, "amount": 2.0, "fd_close": 1.0},
    ]
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(snapshots))

    frame = zzr.fetch_limit_up_pool("20261204")

    assert len(frame) == 1
    assert frame.iloc[0]["成交额"] == pytest.approx(3.0e8)
    assert frame.iloc[0]["封板资金"] == pytest.approx(1.5e8)


def test_limit_step_sorted_and_parsed(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(_LIMIT_UP))

    steps = zzr.fetch_limit_step("20261204")

    assert [item["ts_code"] for item in steps] == ["002268.SZ", "600519.SH"]
    assert steps[0]["step"] == 3
    assert steps[0]["m_days_total"] == 5
    assert steps[0]["m_days"] == 3
    assert steps[0]["rank"] == 1


def test_ths_hot_maps_to_tushare_fields(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(hot=_HOT))

    hot = zzr.fetch_ths_hot("20261203")

    assert hot[0] == {
        "trade_date": "20261203",
        "ts_code": "000158.SZ",
        "name": "常山北明",
        "rank": 1,
        "hot": None,
        "pct_change": 9.98,
        "close": 22.36,
    }
    assert hot[1]["ts_code"] == "002242.SZ"


def test_disabled_switch_skips_api(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "0")
    called = {"count": 0}

    def _should_not_call(token):
        called["count"] += 1
        return _FakeApi(_LIMIT_UP)

    monkeypatch.setattr(zzr, "_get_api", _should_not_call)

    assert zzr.fetch_limit_up_pool("20261204").empty
    assert zzr.fetch_ths_hot("20261203") == []
    assert called["count"] == 0


def test_api_error_returns_empty(monkeypatch):
    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")

    class _Boom:
        def uplimit_stocks(self, date1=None):
            raise RuntimeError("upstream 500")

        def ths_hot_top(self, date1=None, top_n=100):
            raise RuntimeError("upstream 500")

    monkeypatch.setattr(zzr, "_api", lambda: _Boom())

    assert zzr.fetch_limit_up_pool("20261204").empty
    assert zzr.fetch_ths_hot("20261203") == []


def test_both_sources_unavailable_returns_empty(monkeypatch):
    """akshare 与 zzshare 同时不可用时，复盘链路应稳定返回空、不抛异常。"""
    import akshare as ak

    from data_provider import short_term_sentiment_fetcher as stf

    def _ak_boom(date=None):
        raise RuntimeError("akshare 不可用")

    class _ZzBoom:
        def uplimit_stocks(self, date1=None):
            raise RuntimeError("zzshare 不可用")

        def ths_hot_top(self, date1=None, top_n=100):
            raise RuntimeError("zzshare 不可用")

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    # 让 _safe_fetch 的重试不 sleep，保持用例快速
    monkeypatch.setattr(stf, "_RETRY_SLEEP", 0)
    monkeypatch.setattr(ak, "stock_zt_pool_em", _ak_boom)
    monkeypatch.setattr(zzr, "_api", lambda: _ZzBoom())

    frame = stf.ShortTermSentimentFetcher().fetch_limit_up_pool("20261204")
    assert frame.empty
    assert zzr.fetch_limit_step("20261204") == []
    assert zzr.fetch_ths_hot("20261204") == []


def test_short_term_fetcher_falls_back_to_zzshare(monkeypatch):
    """akshare 涨停池为空时，ShortTermSentimentFetcher 应回落 zzshare 映射结果。"""
    import akshare as ak

    from data_provider import short_term_sentiment_fetcher as stf

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(ak, "stock_zt_pool_em", lambda date=None: pd.DataFrame())
    monkeypatch.setattr(zzr, "_api", lambda: _FakeApi(_LIMIT_UP))

    frame = stf.ShortTermSentimentFetcher().fetch_limit_up_pool("20261204")

    assert len(frame) == 2
    assert set(frame.columns) >= {"代码", "名称", "连板数", "封板资金"}


def test_data_source_manager_full_empty_chain(monkeypatch):
    """适配器全部返回空且 zzshare 兜底也为空时，管理器应返回 (None, None) 且不抛异常。"""
    import asyncio

    from src.agent_core.managers.data_source_manager import DataSourceManager

    calls = {"limit_step": 0, "ths_hot": 0}

    class _EmptyAdapter:
        name = "fake_empty"
        priority = 100

        async def is_available(self) -> bool:
            return True

        async def get_limit_step(self, **kwargs):
            return []

        async def get_ths_hot(self, **kwargs):
            return []

    def _empty_limit_step(*args, **kwargs):
        calls["limit_step"] += 1
        return []

    def _empty_ths_hot(*args, **kwargs):
        calls["ths_hot"] += 1
        return []

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "fetch_limit_step", _empty_limit_step)
    monkeypatch.setattr(zzr, "fetch_ths_hot", _empty_ths_hot)

    manager = DataSourceManager()
    manager._adapters = [_EmptyAdapter()]
    manager._adapter_map = {"fake_empty": manager._adapters[0]}

    limit_step = asyncio.run(manager.get_limit_step("20261204"))
    ths_hot = asyncio.run(manager.get_ths_hot("20261204"))

    assert limit_step == (None, None)
    assert ths_hot == (None, None)
    # 主链路为空后确实尝试过 zzshare 兜底
    assert calls == {"limit_step": 1, "ths_hot": 1}


def test_data_source_manager_adapter_exception_still_falls_back(monkeypatch):
    """适配器抛异常时应被吞掉并继续走 zzshare 兜底，不中断降级链。"""
    import asyncio

    from src.agent_core.managers.data_source_manager import DataSourceManager

    class _BoomAdapter:
        name = "fake_boom"
        priority = 100

        async def is_available(self) -> bool:
            return True

        async def get_limit_step(self, **kwargs):
            raise RuntimeError("limit_step boom")

        async def get_ths_hot(self, **kwargs):
            raise RuntimeError("ths_hot boom")

    limit_payload = [{"ts_code": "002268.SZ", "rank": 1}]
    hot_payload = [{"ts_code": "000158.SZ", "rank": 1}]

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "fetch_limit_step", lambda *a, **k: limit_payload)
    monkeypatch.setattr(zzr, "fetch_ths_hot", lambda *a, **k: hot_payload)

    manager = DataSourceManager()
    manager._adapters = [_BoomAdapter()]
    manager._adapter_map = {"fake_boom": manager._adapters[0]}

    assert asyncio.run(manager.get_limit_step("20261204")) == (limit_payload, "zzshare")
    assert asyncio.run(manager.get_ths_hot("20261204")) == (hot_payload, "zzshare")


def test_data_source_manager_adapter_exception_and_empty_zzshare(monkeypatch):
    """适配器抛异常且 zzshare 兜底为空时，管理器应返回 (None, None)。"""
    import asyncio

    from src.agent_core.managers.data_source_manager import DataSourceManager

    class _BoomAdapter:
        name = "fake_boom"
        priority = 100

        async def is_available(self) -> bool:
            return True

        async def get_limit_step(self, **kwargs):
            raise RuntimeError("limit_step boom")

        async def get_ths_hot(self, **kwargs):
            raise RuntimeError("ths_hot boom")

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "fetch_limit_step", lambda *a, **k: [])
    monkeypatch.setattr(zzr, "fetch_ths_hot", lambda *a, **k: [])

    manager = DataSourceManager()
    manager._adapters = [_BoomAdapter()]
    manager._adapter_map = {"fake_boom": manager._adapters[0]}

    assert asyncio.run(manager.get_limit_step("20261204")) == (None, None)
    assert asyncio.run(manager.get_ths_hot("20261204")) == (None, None)


def test_data_source_manager_availability_exception_still_falls_back(monkeypatch):
    """适配器可用性检查抛异常时也应跳过该适配器，继续 zzshare 兜底。"""
    import asyncio

    from src.agent_core.managers.data_source_manager import DataSourceManager

    class _AvailabilityBoomAdapter:
        name = "fake_availability_boom"
        priority = 100

        async def is_available(self) -> bool:
            raise RuntimeError("availability boom")

    limit_payload = [{"ts_code": "002268.SZ", "rank": 1}]
    hot_payload = [{"ts_code": "000158.SZ", "rank": 1}]

    monkeypatch.setenv("ZZSHARE_REVIEW_ENABLED", "1")
    monkeypatch.setattr(zzr, "fetch_limit_step", lambda *a, **k: limit_payload)
    monkeypatch.setattr(zzr, "fetch_ths_hot", lambda *a, **k: hot_payload)

    manager = DataSourceManager()
    manager._adapters = [_AvailabilityBoomAdapter()]
    manager._adapter_map = {"fake_availability_boom": manager._adapters[0]}

    assert asyncio.run(manager.get_limit_step("20261204")) == (limit_payload, "zzshare")
    assert asyncio.run(manager.get_ths_hot("20261204")) == (hot_payload, "zzshare")
