# -*- coding: utf-8 -*-
"""Unit tests for StandardDataCleaner preprocessing pipeline."""

from __future__ import annotations

import logging

import pandas as pd
import pytest

from src.services import data_preprocessing
from src.services.data_preprocessing import StandardDataCleaner


def _make_df(closes, dates=None):
    n = len(closes)
    if dates is None:
        dates = pd.bdate_range("2026-06-01", periods=n)
    return pd.DataFrame(
        {
            "timestamps": dates,
            "open": [c * 0.99 for c in closes],
            "high": [c * 1.02 for c in closes],
            "low": [c * 0.97 for c in closes],
            "close": list(closes),
            "volume": [1000.0] * n,
        }
    )


class TestFillMissing:
    def test_ffill_prices(self) -> None:
        df = _make_df([100.0, 101.0, 102.0])
        df.loc[1, "close"] = float("nan")
        df.loc[1, "open"] = float("nan")
        df.loc[1, "high"] = float("nan")
        df.loc[1, "low"] = float("nan")
        out = StandardDataCleaner.process(df)
        assert out["close"].isna().sum() == 0
        assert out["close"].iloc[1] == 100.0  # ffill


class TestEnforceConstraints:
    def test_high_low_physical_constraints(self) -> None:
        df = _make_df([100.0, 101.0])
        df.loc[0, "high"] = 99.0  # invalid: high < close
        df.loc[0, "low"] = 102.0  # invalid: low > close
        out = StandardDataCleaner.process(df)
        assert out["high"].iloc[0] >= out["close"].iloc[0]
        assert out["low"].iloc[0] <= out["close"].iloc[0]


class TestRemoveOutliers:
    def test_spike_is_smoothed_within_bounds(self) -> None:
        closes = [100.0] * 20 + [150.0] + [101.0] * 10
        df = _make_df(closes)
        out = StandardDataCleaner.process(df)
        # 异常毛刺被压缩，但不会整根替换为前值
        assert out["close"].iloc[20] < 150.0
        assert out["close"].iloc[20] > 100.0


class TestCheckContinuity:
    def test_large_gap_does_not_raise(self) -> None:
        dates = list(pd.bdate_range("2026-06-01", periods=5)) + [
            pd.Timestamp("2026-08-01")  # 大断层
        ]
        df = _make_df([100.0] * 6, dates=dates)
        # 不应抛异常，流程继续
        out = StandardDataCleaner.process(df, max_allowed_missing_days=3)
        assert len(out) == 6

    @pytest.fixture(autouse=True)
    def _reset_warning_dedup(self):
        data_preprocessing._warned_gap_keys.clear()
        yield
        data_preprocessing._warned_gap_keys.clear()

    def test_weekend_gap_is_not_flagged(self, caplog) -> None:
        # 周五 + 下周一：自然日跨度 3 天，但缺失交易日为 0
        dates = [pd.Timestamp("2026-06-05"), pd.Timestamp("2026-06-08")]
        df = _make_df([100.0, 101.0], dates=dates)
        with caplog.at_level(logging.DEBUG, logger="src.services.data_preprocessing"):
            StandardDataCleaner.process(df, market="cn", symbol="600519")
        assert "时间断层" not in caplog.text

    def test_cn_holiday_gap_is_not_flagged(self, caplog) -> None:
        pytest.importorskip("exchange_calendars")
        # 2026 国庆休市：9/30 之后最近交易日为 10/9，缺失交易日为 0
        dates = [pd.Timestamp("2026-09-29"), pd.Timestamp("2026-09-30"), pd.Timestamp("2026-10-09")]
        df = _make_df([100.0, 101.0, 102.0], dates=dates)
        with caplog.at_level(logging.DEBUG, logger="src.services.data_preprocessing"):
            StandardDataCleaner.process(df, market="cn", symbol="600519")
        assert "时间断层" not in caplog.text

    def test_real_gap_is_reported_once(self, caplog) -> None:
        pytest.importorskip("exchange_calendars")
        # 6/1 → 6/30 之间缺失约 19 个交易日，属于真实断层
        dates = [pd.Timestamp("2026-06-01"), pd.Timestamp("2026-06-30")]
        for symbol in ("600519", "000001"):
            df = _make_df([100.0, 101.0], dates=dates)
            with caplog.at_level(logging.WARNING, logger="src.services.data_preprocessing"):
                StandardDataCleaner.process(df, market="cn", symbol=symbol)
        warnings = [r for r in caplog.records if "时间断层" in r.getMessage() and r.levelno == logging.WARNING]
        # 同一种断层组合只告警一次，第二只股票降级为 debug
        assert len(warnings) == 1
        assert "600519" in warnings[0].getMessage()
