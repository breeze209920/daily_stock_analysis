# -*- coding: utf-8 -*-
"""Fast K-line mode must not wait for realtime, chip, or annotation sources."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from api.v1.endpoints import kline as kline_endpoint


def test_kline_fast_mode_skips_network_side_blocks(monkeypatch) -> None:
    frame = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=30, freq="B"),
            "open": [10.0] * 30,
            "high": [10.5] * 30,
            "low": [9.5] * 30,
            "close": [10.2] * 30,
            "volume": [1_000_000.0] * 30,
            "amount": [10_000_000.0] * 30,
            "pct_chg": [0.2] * 30,
        }
    )
    calls = {"realtime": 0, "chip": 0, "annotations": 0, "name": 0}

    monkeypatch.setattr(kline_endpoint, "_fetch_daily_bars", lambda code, days: (frame, "test"))
    monkeypatch.setattr(kline_endpoint, "_load_local_daily_bars", lambda code, limit=240: None)
    monkeypatch.setattr(kline_endpoint, "_enrich_df_with_indicators", lambda df: df)
    monkeypatch.setattr(kline_endpoint, "_df_to_bars", lambda *args, **kwargs: [])
    monkeypatch.setattr(kline_endpoint, "_compute_technical_score", lambda df: None)
    monkeypatch.setattr(kline_endpoint, "_detect_market", lambda code: "cn")
    monkeypatch.setattr(
        kline_endpoint,
        "_load_report_annotations",
        lambda code: calls.__setitem__("annotations", calls["annotations"] + 1) or {},
    )
    monkeypatch.setattr(
        kline_endpoint,
        "_fetch_chip_data",
        lambda code: calls.__setitem__("chip", calls["chip"] + 1),
    )
    monkeypatch.setattr(
        kline_endpoint,
        "_get_stock_name",
        lambda code: calls.__setitem__("name", calls["name"] + 1) or "测试股票",
    )
    monkeypatch.setattr(
        "src.services.kline_service.fetch_realtime_quote",
        lambda code: calls.__setitem__("realtime", calls["realtime"] + 1),
    )

    response = kline_endpoint.get_multi_period_kline(
        stock_code="600519",
        periods="day",
        with_annotations=True,
        fast=True,
    )

    assert response.periods[0].period == "day"
    assert response.stock_name is None
    assert response.chip is None
    assert calls == {"realtime": 0, "chip": 0, "annotations": 0, "name": 0}


def test_kline_fast_mode_uses_local_daily_cache_before_network(monkeypatch) -> None:
    kline_endpoint._kline_cache.clear()
    frame = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=30, freq="B"),
            "open": [10.0] * 30,
            "high": [10.5] * 30,
            "low": [9.5] * 30,
            "close": [10.2] * 30,
            "volume": [1_000_000.0] * 30,
            "amount": [10_000_000.0] * 30,
            "pct_chg": [0.2] * 30,
        }
    )
    scheduled: list[str] = []

    monkeypatch.setattr(kline_endpoint, "_load_local_daily_bars", lambda code, limit=240: frame)
    monkeypatch.setattr(kline_endpoint, "_enrich_df_with_indicators", lambda df: df)
    monkeypatch.setattr(kline_endpoint, "_df_to_bars", lambda *args, **kwargs: [])
    monkeypatch.setattr(kline_endpoint, "_compute_technical_score", lambda df: None)
    monkeypatch.setattr(kline_endpoint, "_detect_market", lambda code: "cn")
    monkeypatch.setattr(
        kline_endpoint,
        "_schedule_fast_daily_refresh",
        lambda code, days: scheduled.append(code),
    )
    monkeypatch.setattr(
        kline_endpoint,
        "_fetch_daily_bars",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network path should be deferred")),
    )

    response = kline_endpoint.get_multi_period_kline(
        stock_code="600519",
        periods="day",
        with_annotations=False,
        fast=True,
    )

    assert response.periods[0].data_source == "local_sqlite"
    assert response.periods[0].is_partial is True
    assert scheduled == ["600519"]


def test_kline_full_history_returns_full_local_daily_without_truncation(monkeypatch) -> None:
    kline_endpoint._kline_cache.clear()
    frame = pd.DataFrame(
        {
            # 以「今天」为终点构造本地历史，避免触发全量历史的近端补拉（该行为另有单测覆盖）
            "date": pd.bdate_range(end=pd.Timestamp(datetime.now().date()), periods=1500),
            "open": [10.0] * 1500,
            "high": [10.5] * 1500,
            "low": [9.5] * 1500,
            "close": [10.2] * 1500,
            "volume": [1_000_000.0] * 1500,
            "amount": [10_000_000.0] * 1500,
            "pct_chg": [0.2] * 1500,
        }
    )
    monkeypatch.setattr(kline_endpoint, "_load_local_daily_bars", lambda code, limit=240: frame)
    monkeypatch.setattr(kline_endpoint, "_enrich_df_with_indicators", lambda df: df)
    monkeypatch.setattr(kline_endpoint, "_compute_technical_score", lambda df: None)
    monkeypatch.setattr(kline_endpoint, "_detect_market", lambda code: "cn")

    response = kline_endpoint.get_multi_period_kline(
        stock_code="600519",
        periods="day",
        with_annotations=False,
        fast=True,
        full_history=True,
    )

    period = response.periods[0]
    assert period.period == "day"
    assert period.data_source == "local_sqlite_full"
    # 全量历史不标记 partial，也不做 180 根截断
    assert period.is_partial is False
    assert len(period.bars) == 1500

