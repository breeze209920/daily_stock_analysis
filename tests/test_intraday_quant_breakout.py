# -*- coding: utf-8 -*-
"""
单元测试：IntradayQuantEngine 分时真假突破识别与分级止盈网格测试
"""

import numpy as np
import pandas as pd
import pytest

from src.services.quant.intraday_quant_engine import IntradayQuantEngine
from src.services.pre_market_playbook_service import PreMarketPlaybookService


def _generate_intraday_df(is_breakout: bool = True, vol_ratio: float = 1.6) -> pd.DataFrame:
    """生成分钟级分时测试数据"""
    n = 35
    dates = pd.date_range("2026-08-19 09:30:00", periods=n, freq="1min")
    base = 100.0
    prices = [base + i * 0.1 for i in range(n)]

    # 倒数第二根位于 VWAP 下方，最新一根放量/缩量上穿
    if is_breakout:
        prices[-2] = 97.0
        prices[-1] = 106.0

    vols = [5000] * (n - 1) + [int(5000 * vol_ratio)]
    amounts = [p * v for p, v in zip(prices, vols)]

    df = pd.DataFrame({
        "date": dates,
        "open": prices,
        "high": [p * 1.002 for p in prices],
        "low": [p * 0.998 for p in prices],
        "close": prices,
        "volume": vols,
        "amount": amounts,
    })
    return df


def test_true_breakout_detection_and_tiered_targets():
    """测试放量真突破 VWAP 与分级止盈目标计算"""
    engine = IntradayQuantEngine()
    df = _generate_intraday_df(is_breakout=True, vol_ratio=1.8)
    res = engine.predict_intraday(df)

    assert res["ok"] is True
    assert res.get("breakout_quality") == "true_breakout"
    assert any("放量真突破VWAP" in f for f in res["features"])

    # 验证分级止盈目标
    assert res["target_tier1"] is not None
    assert res["target_tier2"] is not None
    assert res["target_tier1"] < res["target_tier2"]
    assert res["trailing_stop_trigger"] is not None


def test_bull_trap_detection():
    """测试缩量假突破 VWAP 扣分与诱多识别"""
    engine = IntradayQuantEngine()
    # 突破但量能极小 (量比 0.8)
    df = _generate_intraday_df(is_breakout=True, vol_ratio=0.8)
    res = engine.predict_intraday(df)

    assert res["ok"] is True
    assert res.get("breakout_quality") == "bull_trap"
    assert any("缩量无承接假突破" in f for f in res["features"])


def test_call_auction_fake_bid_warning():
    """测试集合竞价高开撤单跳水被判定为虚高诱多"""
    svc = PreMarketPlaybookService()
    fake_leaders = {
        "tech_leaders": [
            {"code": "688981", "name": "中芯国际", "price": 120.0, "change_pct": 0.5, "volume": 1000, "amount_w": 100, "open_pct": 3.5}
        ],
        "weight_leaders": []
    }
    eval_res = svc.evaluate_call_auction_authenticity(live_leaders=fake_leaders)
    assert eval_res["authenticity_type"] == "bull_trap"
    assert "虚假试盘撤单" in eval_res["assessment"]
