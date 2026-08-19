# -*- coding: utf-8 -*-
"""
单元测试：KLinePredictor 威廉分形支撑/压力位提取与 MA60 锚定
"""

import pandas as pd
import numpy as np
import pytest

from src.core.kline_predictor import KLinePredictor


def test_williams_fractal_pivots_extraction():
    """测试威廉分形顶底与关键结构位提取"""
    predictor = KLinePredictor()
    
    # 构造含明显分形顶（中间高两边低）和分形底（中间低两边高）的 35 根 K 线
    dates = pd.date_range("2026-07-01", periods=35, freq="B")
    closes = np.linspace(15.0, 16.0, 35)
    highs = closes + 0.2
    lows = closes - 0.2
    opens = closes - 0.05
    vols = [20000] * 35

    # 在第 15 根设置明显的分形顶 (High = 18.5)
    highs[15] = 18.5
    closes[15] = 18.2

    # 在第 25 根设置明显的分形底 (Low = 13.5)
    lows[25] = 13.5
    closes[25] = 13.8

    df = pd.DataFrame({
        "date": dates,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": vols,
    })

    sig = predictor.evaluate_signal(df)
    supports = sig.get("support_levels", [])
    resistances = sig.get("resistance_levels", [])

    assert len(supports) > 0
    assert len(resistances) > 0
    # 验证分形顶 18.5 和分形底 13.5 是否被成功捕获并进入支撑阻力集合
    assert any(abs(r - 18.5) < 0.1 for r in resistances)
    assert any(abs(s - 13.5) < 0.1 for s in supports)
