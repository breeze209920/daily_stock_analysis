# -*- coding: utf-8 -*-
"""Regression tests for live quote injection into stock analysis data."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from src.services.stock_market_data_service import (
    StockMarketDataService,
    merge_realtime_quote_into_frame,
    merge_realtime_quote_into_records,
)


def _quote() -> SimpleNamespace:
    return SimpleNamespace(
        price=49.82,
        pre_close=45.29,
        change_pct=10.0,
        open_price=47.07,
        high=49.82,
        low=46.5,
        volume=10_926_600,
        amount=534_096_946,
        turnover_rate=1.84,
        volume_ratio=0.9,
    )


def test_merge_realtime_quote_appends_live_bar_to_daily_frame() -> None:
    frame = pd.DataFrame([
        {
            "date": pd.Timestamp("2026-09-18"),
            "open": 44.2,
            "high": 45.87,
            "low": 43.36,
            "close": 45.29,
            "volume": 24_791_289,
        }
    ])
    now = datetime(2026, 9, 21, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

    with patch("src.core.trading_calendar.is_market_open", return_value=True):
        merged, injected = merge_realtime_quote_into_frame(
            frame,
            _quote(),
            code="603663.SH",
            now=now,
        )

    assert injected is True
    assert len(merged) == 2
    latest = merged.iloc[-1]
    assert latest["date"] == now.date()
    assert latest["close"] == 49.82
    assert latest["pct_chg"] == 10.0
    assert latest["data_origin"] == "realtime"


def test_merge_realtime_quote_replaces_existing_same_day_record() -> None:
    records = [
        {
            "trade_date": "20260921",
            "open": 47.0,
            "high": 48.0,
            "low": 46.8,
            "close": 48.2,
        }
    ]
    now = datetime(2026, 9, 21, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

    with patch("src.core.trading_calendar.is_market_open", return_value=True):
        merged, injected = merge_realtime_quote_into_records(
            records,
            _quote(),
            code="603663.SH",
            now=now,
        )

    assert injected is True
    assert len(merged) == 1
    assert merged[0]["close"] == 49.82
    assert merged[0]["data_origin"] == "realtime"


def test_realtime_quote_is_not_injected_outside_trading_session() -> None:
    frame = pd.DataFrame([{"date": "2026-09-18", "close": 45.29}])
    before_open = datetime(2026, 9, 21, 8, 5, tzinfo=ZoneInfo("Asia/Shanghai"))

    with patch("src.core.trading_calendar.is_market_open", return_value=True):
        merged, injected = merge_realtime_quote_into_frame(
            frame,
            _quote(),
            code="603663.SH",
            now=before_open,
        )

    assert injected is False
    assert len(merged) == 1


def test_fetch_snapshot_uses_bulk_breaker_retry_after_primary_failure() -> None:
    class FakeManager:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def get_daily_data(self, code: str, **kwargs):
            self.calls.append({"code": code, **kwargs})
            if not kwargs.get("bulk_mode"):
                raise RuntimeError("primary breaker open")
            return pd.DataFrame([
                {"date": "2026-09-18", "close": 45.29, "volume": 1_000_000}
            ]), "AkshareFetcher"

        def get_realtime_quote(self, code: str, **kwargs):
            return None

    manager = FakeManager()
    with patch(
        "data_provider.base.DataFetcherManager",
        return_value=manager,
    ):
        snapshot = StockMarketDataService().fetch_snapshot(
            "603663",
            days=30,
            include_realtime=True,
        )

    assert snapshot.daily_source == "AkshareFetcher"
    assert len(snapshot.daily_frame) == 1
    assert manager.calls[0]["days"] == 30
    assert manager.calls[1]["days"] == 90
    assert manager.calls[1]["bulk_mode"] is True
