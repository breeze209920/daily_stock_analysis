# -*- coding: utf-8 -*-
"""K线形态识别、ATR 波动率与动量特征测试。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd

from src.stock_analyzer import StockTrendAnalyzer


def _base_df(n: int = 34, level: float = 20.0) -> pd.DataFrame:
    """构造稳定基线（含足够历史供均线/MACD/RSI 计算）。"""
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    close = np.full(n, level)
    return pd.DataFrame({
        "date": dates,
        "open": close * 0.998,
        "high": close * 1.005,
        "low": close * 0.995,
        "close": close,
        "volume": np.full(n, 1e6),
    })


def _run(df: pd.DataFrame) -> StockTrendAnalyzer:
    return StockTrendAnalyzer().analyze(df, "600000")


def test_bullish_engulfing_detected() -> None:
    df = _base_df()
    # 前一根阴线，后一根阳线实体完全吞没
    df.iloc[-2, df.columns.get_loc("open")] = 21.0
    df.iloc[-2, df.columns.get_loc("close")] = 20.0
    df.iloc[-1, df.columns.get_loc("open")] = 19.8
    df.iloc[-1, df.columns.get_loc("close")] = 21.2
    df.iloc[-1, df.columns.get_loc("high")] = 21.4
    df.iloc[-1, df.columns.get_loc("low")] = 19.7
    result = _run(df)
    assert result.candle_pattern == "看涨吞没"
    assert result.candle_bias == "看涨"


def test_bearish_engulfing_detected() -> None:
    df = _base_df()
    df.iloc[-2, df.columns.get_loc("open")] = 20.0
    df.iloc[-2, df.columns.get_loc("close")] = 21.0
    df.iloc[-1, df.columns.get_loc("open")] = 21.2
    df.iloc[-1, df.columns.get_loc("close")] = 19.8
    df.iloc[-1, df.columns.get_loc("high")] = 21.4
    df.iloc[-1, df.columns.get_loc("low")] = 19.7
    result = _run(df)
    assert result.candle_pattern == "看跌吞没"
    assert result.candle_bias == "看跌"


def test_hammer_and_shooting_star() -> None:
    # 锤头线：下影 ≥2×实体，上影 ≤ 实体
    df = _base_df()
    df.iloc[-1, df.columns.get_loc("open")] = 20.0
    df.iloc[-1, df.columns.get_loc("close")] = 20.2
    df.iloc[-1, df.columns.get_loc("low")] = 19.5
    df.iloc[-1, df.columns.get_loc("high")] = 20.3
    result = _run(df)
    assert result.candle_pattern == "锤头线"
    assert result.candle_bias == "看涨"

    # 射击之星：上影 ≥2×实体，下影 ≤ 实体
    df2 = _base_df()
    # 避免前一根小实体被最后一根阴线“吞没”，否则组合形态会优先命中。
    df2.iloc[-2, df2.columns.get_loc("open")] = 19.8
    df2.iloc[-2, df2.columns.get_loc("close")] = 20.1
    df2.iloc[-2, df2.columns.get_loc("high")] = 20.2
    df2.iloc[-2, df2.columns.get_loc("low")] = 19.7
    df2.iloc[-1, df2.columns.get_loc("open")] = 20.0
    df2.iloc[-1, df2.columns.get_loc("close")] = 19.8
    df2.iloc[-1, df2.columns.get_loc("high")] = 20.5
    df2.iloc[-1, df2.columns.get_loc("low")] = 19.7
    result2 = _run(df2)
    assert result2.candle_pattern == "射击之星"
    assert result2.candle_bias == "看跌"


def test_morning_star_detected() -> None:
    df = _base_df()
    # 首根大阴（-3 根）、中间小实体、末根大阳收复中点
    df.iloc[-3, df.columns.get_loc("open")] = 22.0
    df.iloc[-3, df.columns.get_loc("close")] = 20.0
    df.iloc[-2, df.columns.get_loc("open")] = 19.9
    df.iloc[-2, df.columns.get_loc("close")] = 20.1
    df.iloc[-1, df.columns.get_loc("open")] = 20.0
    df.iloc[-1, df.columns.get_loc("close")] = 21.4
    df.iloc[-1, df.columns.get_loc("high")] = 21.5
    df.iloc[-1, df.columns.get_loc("low")] = 19.9
    result = _run(df)
    assert result.candle_pattern == "早晨之星"
    assert result.candle_bias == "看涨"


def test_doji_detected() -> None:
    df = _base_df()
    # 倒数第二根为小阴线，避免触发"三连阳"
    df.iloc[-2, df.columns.get_loc("open")] = 20.05
    df.iloc[-2, df.columns.get_loc("close")] = 20.0
    df.iloc[-1, df.columns.get_loc("open")] = 20.0
    df.iloc[-1, df.columns.get_loc("close")] = 20.01
    df.iloc[-1, df.columns.get_loc("high")] = 20.15
    df.iloc[-1, df.columns.get_loc("low")] = 19.85
    result = _run(df)
    assert result.candle_pattern == "十字星"


def test_three_white_soldiers_detected() -> None:
    df = _base_df()
    for i in (1, 2, 3):
        idx = -i
        df.iloc[idx, df.columns.get_loc("open")] = 20.0 + 0.4 * (3 - i)
        df.iloc[idx, df.columns.get_loc("close")] = 20.5 + 0.4 * (3 - i)
        df.iloc[idx, df.columns.get_loc("high")] = 20.6 + 0.4 * (3 - i)
        df.iloc[idx, df.columns.get_loc("low")] = 19.9 + 0.4 * (3 - i)
    result = _run(df)
    assert result.candle_pattern == "三连阳"
    assert result.candle_bias == "看涨"


def test_atr_and_momentum_features() -> None:
    n = 80
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    rng = np.random.default_rng(3)
    close = np.linspace(10, 16, n) + rng.normal(0, 0.05, n)
    df = pd.DataFrame({
        "date": dates,
        "open": close * 0.999,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": np.linspace(5e5, 9e5, n),
    })
    result = _run(df)
    assert result.atr > 0
    assert result.atr_pct > 0
    assert result.momentum_5 > 0
    assert result.momentum_20 > 0
    assert 0 <= result.price_position_20 <= 1
    assert result.volume_trend_3d > 0
    d = result.to_dict()
    for key in ("atr", "atr_pct", "momentum_5", "momentum_20", "price_position_20",
                "volume_trend_3d", "candle_pattern", "candle_bias",
                "macd_divergence", "rsi_divergence"):
        assert key in d


def test_pattern_confirmation_affects_score() -> None:
    """看涨形态 +3 确认分：同样基线在形态加持下评分更高。"""
    df_neutral = _base_df()
    df_neutral.iloc[-1, df_neutral.columns.get_loc("open")] = 20.0
    df_neutral.iloc[-1, df_neutral.columns.get_loc("close")] = 20.2
    df_neutral.iloc[-1, df_neutral.columns.get_loc("high")] = 20.3
    df_neutral.iloc[-1, df_neutral.columns.get_loc("low")] = 19.9

    df_bullish = df_neutral.copy()
    # 锤头线（看涨确认）
    df_bullish.iloc[-1, df_bullish.columns.get_loc("low")] = 19.5
    df_bullish.iloc[-1, df_bullish.columns.get_loc("open")] = 20.0
    df_bullish.iloc[-1, df_bullish.columns.get_loc("close")] = 20.2
    df_bullish.iloc[-1, df_bullish.columns.get_loc("high")] = 20.3

    r_neutral = _run(df_neutral)
    r_bullish = _run(df_bullish)
    assert r_bullish.candle_bias == "看涨"
    assert r_bullish.signal_score >= r_neutral.signal_score
    assert any("K线形态" in reason for reason in r_bullish.signal_reasons)
