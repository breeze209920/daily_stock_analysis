# -*- coding: utf-8 -*-
"""MACD / RSI 顶底背离检测测试。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd
import pytest

from src.stock_analyzer import StockTrendAnalyzer


def _run(tail: list) -> "object":
    base = [88 + i * 0.2 for i in range(40)]
    close = np.array(base + tail, dtype=float)
    n = len(close)
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    df = pd.DataFrame({
        "date": dates,
        "open": close * 0.999,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": np.full(n, 1e6),
    })
    return StockTrendAnalyzer().analyze(df, "600000")


def test_bullish_divergence_detected() -> None:
    """价格创新低但 MACD/RSI 低点抬高 → 底背离。"""
    tail = list(np.linspace(125, 90, 60).round(2))   # 长阴跌至 L1=90（DIF 深负）
    tail += [92, 94, 96, 98, 100, 102, 104, 106, 108, 110, 112]  # 强反弹
    tail += [108, 100, 89]                            # 快速回落至 L2=89 < 90
    tail += [91, 93, 95]                              # 反弹确认
    result = _run(tail)
    assert result.macd_divergence == "底背离"
    assert result.rsi_divergence == "底背离"
    # 底背离确认分 +3 已注入评分与理由
    assert any("底背离" in reason for reason in result.signal_reasons)


def test_bearish_divergence_detected() -> None:
    """价格创新高但 MACD/RSI 高点走低 → 顶背离。"""
    tail = list(np.linspace(90, 130, 60).round(2))    # 长阳升至 H1=130
    tail += [128, 125, 122, 119, 118]                 # 回落
    tail += [120, 123, 126, 129, 131.5]               # 急冲新高 H2=131.5
    tail += [129, 127, 125]                           # 回落确认
    result = _run(tail)
    assert result.macd_divergence == "顶背离"
    assert result.rsi_divergence == "顶背离"
    assert any("顶背离" in risk for risk in result.risk_factors)


def test_no_divergence_in_trend() -> None:
    """单边上涨无背离：价格与指标同步创新高。"""
    tail = list(np.linspace(90, 170, 70).round(2))
    tail += [171, 172, 173]
    result = _run(tail)
    assert result.macd_divergence == ""
    assert result.rsi_divergence == ""
