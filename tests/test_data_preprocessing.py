# -*- coding: utf-8 -*-
"""Unit tests for StandardDataCleaner preprocessing pipeline."""

from __future__ import annotations

import pandas as pd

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
