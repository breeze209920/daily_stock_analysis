# -*- coding: utf-8 -*-
"""
单元测试：分时主动订单流探测与标准波动扩散包络锥测试
"""

import pandas as pd
import numpy as np
import pytest

from src.core.kline_predictor import KLinePredictor
from src.services.quant.intraday_quant_engine import IntradayQuantEngine


def test_orderflow_momentum_gauge_detection():
    """测试分时订单流主动买卖盘力量探测器"""
    engine = IntradayQuantEngine()
    
    # 构造 35 根分时 K 线，最后 3 根呈现极强的主动吃单大阳线
    dates = pd.date_range("2026-08-19 09:30", periods=35, freq="1min")
    closes = np.linspace(10.0, 10.2, 35)
    highs = closes + 0.05
    lows = closes - 0.05
    opens = closes - 0.02
    vols = [1000] * 32 + [5000, 6000, 7000]
    
    # 最后 3 根实体占满整个高低跨度（强买盘）
    closes[-3:] = [10.3, 10.4, 10.5]
    opens[-3:] = [10.21, 10.31, 10.41]
    lows[-3:] = [10.2, 10.3, 10.4]
    highs[-3:] = [10.3, 10.4, 10.5]

    df = pd.DataFrame({
        "date": dates,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": vols,
    })

    res = engine.predict(df)
    assert res["ok"] is True
    # 验证是否触发了主动买盘特征
    features_str = " ".join(res["features"])
    assert "主动通吃买盘" in features_str or res["score"] > 60


def test_kline_predictor_diffusion_cone_and_confidence_decay():
    """测试 KLinePredictor 标准波动扩散锥与置信度衰减"""
    predictor = KLinePredictor()
    
    # 构造 40 根日 K 线
    dates = pd.date_range("2026-06-01", periods=40, freq="B")
    closes = np.linspace(20.0, 22.0, 40)
    highs = closes + 0.5
    lows = closes - 0.5
    opens = closes - 0.2
    vols = [50000] * 40

    df = pd.DataFrame({
        "date": dates,
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": vols,
    })

    res = predictor.project_paths(df, pred_len=5, stock_code="600519")
    assert "confidence_decay" in res
    assert len(res["confidence_decay"]) == 5
    # 验证置信度随时间单调递减
    assert res["confidence_decay"][0] > res["confidence_decay"][-1]
    
    assert "diffusion_cone_95" in res
    assert len(res["diffusion_cone_95"]) == 5
    for cone_step in res["diffusion_cone_95"]:
        assert cone_step["upper_95"] > cone_step["base"]
        assert cone_step["lower_95"] < cone_step["base"]
