# -*- coding: utf-8 -*-
"""Regression tests for live quote injection into stock analysis data."""

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

from src.services.stock_market_data_service import (
    StockMarketDataService,
    merge_realtime_bar,
    merge_realtime_quote_into_frame,
    merge_realtime_quote_into_records,
    realtime_bar_from_quote,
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


def test_realtime_bar_from_quote_ignores_session_gate_and_uses_quote_trade_date() -> None:
    quote = SimpleNamespace(
        price=49.82,
        prev_close=45.29,
        change_pct=None,
        open=47.07,
        high=49.82,
        low=46.5,
        volume=0,
        amount=0,
        trade_date="2026-09-18",
    )

    bar = realtime_bar_from_quote(quote)

    assert bar is not None
    assert bar["date"] == date(2026, 9, 18)
    assert bar["trade_date"] == "20260918"
    assert bar["open"] == 47.07
    assert round(bar["pct_chg"], 2) == 10.0


def test_merge_realtime_bar_patches_same_day_and_appends_newer_day() -> None:
    bars = [{
        "date": "2026-09-18",
        "open": 47.0,
        "high": 47.5,
        "low": 46.0,
        "close": 48.2,
        "volume": 100,
        "amount": 1000.0,
        "pct_chg": 1.0,
    }]
    same_day = {
        "date": date(2026, 9, 18),
        "open": 40.0,
        "high": 49.0,
        "low": 45.0,
        "close": 48.8,
        "volume": 200,
        "amount": 2000.0,
        "pct_chg": 2.0,
    }

    assert merge_realtime_bar(bars, same_day) is True
    intraday = bars[-1]
    assert intraday["open"] == 47.0  # 开盘价不被盘中行情改写
    assert intraday["high"] == 49.0  # 高点取当日极值
    assert intraday["low"] == 45.0
    assert intraday["close"] == 48.8
    assert intraday["volume"] == 200

    next_day = {
        "date": date(2026, 9, 21),
        "open": 49.0,
        "high": 50.0,
        "low": 48.5,
        "close": 49.9,
        "volume": 300,
        "amount": 3000.0,
        "pct_chg": 2.25,
    }
    assert merge_realtime_bar(bars, next_day) is True
    assert bars[-1]["date"] == "2026-09-21"
    assert len(bars) == 2

    older = {
        "date": date(2026, 9, 17),
        "open": 1.0,
        "high": 1.0,
        "low": 1.0,
        "close": 1.0,
        "volume": 1,
        "amount": 1.0,
        "pct_chg": 0.0,
    }
    assert merge_realtime_bar(bars, older) is False
    newer = {**next_day, "date": date(2026, 9, 22)}
    assert merge_realtime_bar(bars, newer, append_missing=False) is False
    assert len(bars) == 2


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
