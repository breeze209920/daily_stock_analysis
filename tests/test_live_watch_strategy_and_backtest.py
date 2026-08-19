# -*- coding: utf-8 -*-
"""
实时盯盘买入策略全面评估与下行风控回测验证
测试场景：
1. 单日暴跌破位下杀（-5.21% 恒鑫生活场景）-> 严厉拦截，绝不误推买入；
2. 顶部超买背离与死叉（RSI 80 + KDJ 死叉 先锋电子场景）-> 防高位诱多拦截；
3. 右侧健康放量多头共振（正例买点场景）-> 精准识别优质买点；
4. 五维因子动态盘口合成验证 -> 确保盘中行情即时融入均线系统与评分。
"""

import pandas as pd
import pytest

from src.services.stock_value_service import (
    assess_stock_timing,
    compute_momentum_score,
    compute_position_score,
    compute_trend_score,
    compute_volume_score,
)


def _generate_mock_bars(count: int = 65, base_price: float = 30.0, trend: float = 0.002) -> list[dict]:
    """生成模拟日K序列。"""
    bars = []
    current = base_price
    for i in range(count):
        current = current * (1.0 + trend)
        bars.append({
            "date": f"2026-06-{i+1:02d}",
            "close": round(current, 2),
            "high": round(current * 1.015, 2),
            "low": round(current * 0.985, 2),
            "volume": 1000000.0,
            "pct_chg": round(trend * 100, 2),
        })
    return bars


def test_crash_and_plunge_veto_rule():
    """场景1：单日暴跌 -5.21% 破位（恒鑫生活场景）。

    优化前：残留历史大阳线计算出 趋势100、动量71、评分83、买入86；
    优化后：实时盘口动态合并，趋势分断崖扣减，触发一票否决，提示严禁抄底。
    """
    bars = _generate_mock_bars(60, base_price=30.0, trend=0.003)
    # 当日盘中暴跌 -5.21%，跌破 MA5
    quote = {
        "price": 28.50,
        "change_pct": -5.21,
        "volume_ratio": 1.6,
        "turnover_rate": 4.5,
    }

    result = assess_stock_timing(
        code="301501",
        name="恒鑫生活",
        quote=quote,
        bars=bars,
        market_score=50.0,
    )

    factors = result["factors"]
    # 趋势分因暴跌与破位大幅扣减，绝不能是 100
    assert factors["trend"] < 50.0
    assert factors["momentum"] < 50.0
    assert "单日大幅重挫" in result["hold_signal"]
    assert result["decision"] in ("sell", "avoid", "hold")
    assert result["decision"] != "buy"


def test_overbought_rsi80_and_dead_cross():
    """场景2：高位超买 RSI 80 + 顶部死叉风险（先锋电子场景）。

    优化前：RSI >= 70 竟然被错误当做利好加分；
    优化后：RSI >= 75 正确识别为极度超买诱多风险，位置分大幅扣减，提示见顶回撤。
    """
    # 构造前 40 天平缓、后 20 天加速连阳暴涨的高位超买形态 (RSI > 75)
    bars = []
    price = 10.0
    for i in range(40):
        price *= 1.002
        bars.append({"date": f"2026-05-{i+1:02d}", "close": round(price, 2), "high": round(price*1.01, 2), "low": round(price*0.99, 2), "volume": 1000000.0, "pct_chg": 0.2})
    for i in range(20):
        price *= 1.035
        bars.append({"date": f"2026-06-{i+1:02d}", "close": round(price, 2), "high": round(price*1.02, 2), "low": round(price*0.99, 2), "volume": 3000000.0, "pct_chg": 3.5})

    quote = {
        "price": round(price * 1.015, 2),
        "change_pct": 1.48,
        "volume_ratio": 0.8,
        "turnover_rate": 6.2,
    }

    result = assess_stock_timing(
        code="002767",
        name="先锋电子",
        quote=quote,
        bars=bars,
        market_score=60.0,
    )

    # 验证 RSI 处于超买区
    assert result["rsi"] >= 75.0
    assert "超买" in result["hold_signal"] or "分批" in result["sell_signal"]
    # 位置分由于极度超买诱多，不给满分
    assert result["factors"]["position"] < 75.0


def test_right_side_healthy_entry_positive():
    """场景3：右侧健康放量多头共振（正例买点场景）。

    均线多头排列、价格站上 MA5、RSI 在 55 健康区、温和放量 1.4x 上攻 +2.5%。
    """
    bars = _generate_mock_bars(60, base_price=20.0, trend=0.004)
    quote = {
        "price": 25.50,
        "change_pct": 2.50,
        "volume_ratio": 1.4,
        "turnover_rate": 3.5,
    }

    result = assess_stock_timing(
        code="600519",
        name="优质白马",
        quote=quote,
        bars=bars,
        market_score=65.0,
    )

    factors = result["factors"]
    assert factors["trend"] >= 70.0
    assert factors["volume"] >= 70.0
    assert result["score"] >= 65.0
    assert result["rating"] in ("high", "medium")


def test_dynamic_realtime_bar_synthesis():
    """场景4：验证实时盘口行情是否即时并入均线重算。"""
    bars = _generate_mock_bars(30, base_price=10.0, trend=0.0)
    # 模拟今天突然涨停突破
    quote = {
        "price": 11.00,
        "change_pct": 10.0,
        "volume_ratio": 2.2,
    }

    result = assess_stock_timing(
        code="000001",
        name="突破股",
        quote=quote,
        bars=bars,
        market_score=70.0,
    )

    # 现价必须等于实时盘口 11.00，且 MA5 必须动态抬升
    assert result["price"] == 11.00
    assert result["ma5"] > 10.0
