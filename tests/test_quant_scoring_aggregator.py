# -*- coding: utf-8 -*-
"""
单元测试：QuantScoringAggregator 高股息估值因子与一票否决协同
"""

import pandas as pd
import numpy as np
import pytest

from src.services.quant.quant_scoring_aggregator import QuantScoringAggregator


def test_quant_scoring_aggregator_dividend_and_valuation():
    """测试高股息与低估值基本面加分"""
    aggregator = QuantScoringAggregator()
    fund_ctx = {
        "pe_ttm": 12.5,
        "roe": 18.0,
        "dividend_yield": 5.2,
    }
    res = aggregator.calculate_score(
        code="601088",
        fundamental_context=fund_ctx,
    )
    assert res.quant_score >= 65
    assert "高股息护城河" in res.rationale


def test_quant_scoring_aggregator_heavy_bear_dump_veto():
    """测试放量杀跌大阴线一票否决封顶 38 分"""
    aggregator = QuantScoringAggregator()
    
    # 构造放量暴跌的日K
    dates = pd.date_range("2026-08-01", periods=10, freq="B")
    closes = [20.0] * 8 + [20.0, 18.8]   # 最后一根跌 -6%
    vols = [10000] * 8 + [10000, 30000]  # 最后一根量比 3.0
    
    df = pd.DataFrame({
        "date": dates,
        "open": closes,
        "high": closes,
        "low": closes,
        "close": closes,
        "volume": vols,
    })

    # 即使技术面传入 80 分
    class DummyTrend:
        signal_score = 80

    res = aggregator.calculate_score(
        code="300308",
        trend_result=DummyTrend(),
        daily_df=df,
    )
    assert res.quant_score <= 38
    assert res.decision_type == "sell"
    assert "放量杀跌大阴线" in res.rationale
