# -*- coding: utf-8 -*-

from __future__ import annotations

import numpy as np
import pandas as pd

from src.services.kronos.horizon_validation import backtest_horizon_history


def _history(bars: int = 180) -> pd.DataFrame:
    close = 100.0 * np.cumprod(1.0 + np.sin(np.arange(bars) / 11.0) * 0.002 + 0.0008)
    return pd.DataFrame(
        {
            "timestamps": pd.bdate_range("2025-01-01", periods=bars),
            "open": close * 0.998,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.linspace(1_000_000, 2_000_000, bars),
        }
    )


def test_horizon_backtest_returns_standard_cycle_metrics() -> None:
    result = backtest_horizon_history(
        _history(),
        horizons=(3, 5, 7),
        min_history=60,
        stride=5,
        max_windows=20,
        stock_code="600519",
        stock_name="贵州茅台",
    )
    assert result["success"] is True
    assert result["windows"] > 0
    assert set(result["horizons"]) == {"3d", "5d", "7d"}
    assert result["contexts"]["3d"]
    for metrics in result["horizons"].values():
        assert metrics["samples"] > 0
        assert metrics["mape_pct"] is not None
        assert metrics["coverage_86"] is not None


def test_horizon_backtest_fails_open_on_short_history() -> None:
    result = backtest_horizon_history(_history(30))
    assert result["success"] is False
    assert result["horizons"] == {}
