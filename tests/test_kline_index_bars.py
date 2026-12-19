# -*- coding: utf-8 -*-
"""A 股指数 K 线：带交易所标识的指数代码必须走指数通道，不能被当成个股。"""

from __future__ import annotations

import sys

import pandas as pd

from api.v1.endpoints import kline as kline_endpoint


def test_cn_index_symbol_resolution() -> None:
    # 显式带前缀/后缀的指数代码
    assert kline_endpoint._cn_index_symbol("SH000001") == "sh000001"
    assert kline_endpoint._cn_index_symbol("sh000001") == "sh000001"
    assert kline_endpoint._cn_index_symbol("000001.SH") == "sh000001"
    assert kline_endpoint._cn_index_symbol("SS000001") == "sh000001"
    assert kline_endpoint._cn_index_symbol("SZ399006") == "sz399006"
    assert kline_endpoint._cn_index_symbol("399006.SZ") == "sz399006"

    # 裸 6 位一律按个股处理：000001 是平安银行，不是上证指数
    assert kline_endpoint._cn_index_symbol("000001") is None
    assert kline_endpoint._cn_index_symbol("600519") is None
    assert kline_endpoint._cn_index_symbol("SH600519") is None
    assert kline_endpoint._cn_index_symbol("") is None


def test_fetch_index_daily_bars_normalizes_columns(monkeypatch) -> None:
    """akshare 指数通道只返回 OHLCV，需补 amount 列并保证日期可被 resample 消费。"""
    today = pd.Timestamp.now().normalize()
    payload = pd.DataFrame(
        {
            "date": [today - pd.Timedelta(days=2), today - pd.Timedelta(days=1)],
            "open": [3600.0, 3610.0],
            "high": [3620.0, 3660.0],
            "low": [3590.0, 3600.0],
            "close": [3610.0, 3650.0],
            "volume": [1.0e8, 1.2e8],
        }
    )

    class FakeAkshare:
        @staticmethod
        def stock_zh_index_daily(symbol: str) -> pd.DataFrame:
            assert symbol == "sh000001"
            return payload

    monkeypatch.setitem(sys.modules, "akshare", FakeAkshare)

    frame, source = kline_endpoint._fetch_index_daily_bars("sh000001", 30)

    assert source == "akshare_index"
    assert frame is not None and len(frame) == 2
    assert pd.api.types.is_datetime64_any_dtype(frame["date"])
    assert list(frame["amount"]) == [0.0, 0.0]


def test_kline_fast_mode_index_bypasses_local_sqlite(monkeypatch) -> None:
    """指数没有个股日线落库表，fast 模式不能先查 stock_daily。"""
    kline_endpoint._kline_cache.clear()
    frame = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=30, freq="B"),
            "open": [3600.0] * 30,
            "high": [3650.0] * 30,
            "low": [3590.0] * 30,
            "close": [3620.0] * 30,
            "volume": [1.0e8] * 30,
            "amount": [0.0] * 30,
        }
    )
    local_calls: list[str] = []
    index_calls: list[str] = []

    monkeypatch.setattr(
        kline_endpoint,
        "_load_local_daily_bars",
        lambda code, limit=240: local_calls.append(code) or None,
    )
    # 架构重构 2026-12-19：指数取数下沉到 services 唯一实现，拦截点随之迁移。
    from src.services import daily_bar_fetch

    monkeypatch.setattr(
        daily_bar_fetch,
        "_fetch_index_daily_bars",
        lambda symbol, days: index_calls.append(symbol) or (frame, "akshare_index"),
    )

    response = kline_endpoint.get_multi_period_kline(
        stock_code="SH000001",
        periods="day",
        with_annotations=False,
        fast=True,
    )

    assert local_calls == []
    assert index_calls == ["sh000001"]
    assert response.periods[0].data_source == "akshare_index"
    assert response.periods[0].error is None


def test_kline_full_mode_index_skips_stock_specific_paths(monkeypatch) -> None:
    """指数没有实时行情/筹码/历史 AI 注释语义，full 模式也不能走这些个股链路。"""
    kline_endpoint._kline_cache.clear()
    frame = pd.DataFrame(
        {
            "date": pd.date_range("2026-07-01", periods=90, freq="B"),
            "open": [3600.0] * 90,
            "high": [3650.0] * 90,
            "low": [3590.0] * 90,
            "close": [3620.0] * 90,
            "volume": [1.0e8] * 90,
            "amount": [0.0] * 90,
        }
    )
    calls = {"realtime": 0, "chip": 0, "annotations": 0, "name": 0}

    monkeypatch.setattr(kline_endpoint, "_fetch_daily_bars", lambda code, days: (frame, "akshare_index"))
    monkeypatch.setattr(
        kline_endpoint,
        "_fetch_chip_data",
        lambda code: calls.__setitem__("chip", calls["chip"] + 1),
    )
    monkeypatch.setattr(
        kline_endpoint,
        "_load_report_annotations",
        lambda code: calls.__setitem__("annotations", calls["annotations"] + 1) or {},
    )
    monkeypatch.setattr(
        kline_endpoint,
        "_get_stock_name",
        lambda code: calls.__setitem__("name", calls["name"] + 1) or "平安银行",
    )
    monkeypatch.setattr(
        "src.services.kline_service.fetch_realtime_quote",
        lambda code: calls.__setitem__("realtime", calls["realtime"] + 1),
    )

    response = kline_endpoint.get_multi_period_kline(
        stock_code="SH000300",
        periods="day",
        with_annotations=True,
        fast=False,
    )

    assert calls == {"realtime": 0, "chip": 0, "annotations": 0, "name": 0}
    assert response.stock_name == "沪深300"
    assert response.chip is None
    assert response.periods[0].data_source == "akshare_index"
