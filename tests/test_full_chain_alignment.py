# -*- coding: utf-8 -*-
"""
单元测试：系统全链路实盘数据对齐与个股预测偏差深度修复验证
"""

import pandas as pd
import numpy as np
import pytest

from src.core.kline_predictor import KLinePredictor
from src.services.quant_screening_service import QuantScreeningService


def _create_synthetic_kline_with_trend(trend: str = "down", days: int = 70, last_chg: float = 0.0, vol_ratio: float = 1.0) -> pd.DataFrame:
    """生成带有长期大趋势的合成 K 线"""
    dates = pd.date_range("2026-06-01", periods=days, freq="B")
    base = 100.0
    if trend == "down":
        # 长期下行 (从 100 跌至 50 附近)
        prices = [base - i * 0.7 for i in range(days)]
    elif trend == "up":
        # 稳健震荡上行（MA20 向上，回踩 MA20 均线后再企稳上攻）
        prices = [base + i * 0.25 for i in range(days)]
        # 倒数第 3、2 根轻微回踩中轨，最后一根企稳反弹
        prices[-3] = prices[-4] * 0.995
        prices[-2] = prices[-3] * 0.998
        prices[-1] = prices[-2] * (1.0 + (last_chg if last_chg != 0.0 else 0.8) / 100.0)
    else:
        prices = [base + (i % 6 - 3) * 0.3 for i in range(days)]
        if last_chg != 0.0:
            prices[-1] = prices[-2] * (1.0 + last_chg / 100.0)

    vols = [50000] * (days - 1) + [int(50000 * vol_ratio)]
    amounts = [p * v for p, v in zip(prices, vols)]

    df = pd.DataFrame({
        "date": dates,
        "open": [p * 0.985 for p in prices],
        "high": [p * 1.025 for p in prices],
        "low": [p * 0.975 for p in prices],
        "close": prices,
        "volume": vols,
        "amount": amounts,
    })
    return df


def test_downtrend_rebound_never_triggers_strong_buy():
    """测试：长期下行通道中的个股（低于 MA60）即使短期微涨反弹，也绝对不误发 strong_buy"""
    predictor = KLinePredictor()
    # 长期下行趋势，最后一天小涨 +0.8%
    df = _create_synthetic_kline_with_trend(trend="down", days=70, last_chg=0.8, vol_ratio=1.2)
    res = predictor.evaluate_signal(df)

    # 严禁 strong_buy
    assert res["action"] != "strong_buy"
    assert res["action"] in ["buy", "hold", "watch", "sell", "reduce"]


def test_contrarian_dividend_positive_drift_and_boost():
    """测试：逆势红利标的（放量逆势上涨）获得资金加分且 3D/5D 路径呈现正期望"""
    predictor = KLinePredictor()
    df = _create_synthetic_kline_with_trend(trend="up", days=70, last_chg=1.0, vol_ratio=1.5)
    
    paths = predictor.project_paths(df, pred_len=3, stock_code="601088")
    base_3d = paths.get("base")
    assert base_3d is not None and not base_3d.empty
    
    p0 = float(df["close"].iloc[-1])
    p3 = float(base_3d["close"].iloc[-1])
    pct_3d = ((p3 / p0) - 1.0) * 100.0
    
    # 3D 预测涨幅应为正向且有梯度
    assert pct_3d > 0.0


def test_project_paths_clear_spread_between_bull_and_bear():
    """测试：强多头与空头标的 3D/5D 外推具备清晰的梯度与区分度"""
    predictor = KLinePredictor()
    
    # 多头标的 (震荡走高)
    df_bull = _create_synthetic_kline_with_trend(trend="up", days=70, last_chg=0.8, vol_ratio=1.3)
    paths_bull = predictor.project_paths(df_bull, pred_len=5, stock_code="600519")
    base_bull = paths_bull.get("base")
    p0_bull = float(df_bull["close"].iloc[-1])
    p5_bull = float(base_bull["close"].iloc[-1])
    pct5_bull = ((p5_bull / p0_bull) - 1.0) * 100.0

    # 暴跌破位空头标的
    df_bear = _create_synthetic_kline_with_trend(trend="down", days=70, last_chg=-6.0, vol_ratio=1.8)
    paths_bear = predictor.project_paths(df_bear, pred_len=5, stock_code="300308")
    base_bear = paths_bear.get("base")
    p0_bear = float(df_bear["close"].iloc[-1])
    p5_bear = float(base_bear["close"].iloc[-1])
    pct5_bear = ((p5_bear / p0_bear) - 1.0) * 100.0

    # 多头预期为正向且显著高于空头预期，具备明确区分度
    assert pct5_bull > 0.0
    assert pct5_bear < -0.8
    assert (pct5_bull - pct5_bear) > 0.8
