# -*- coding: utf-8 -*-
"""
PreMarketPlaybookService 单元测试
"""

import tempfile
from datetime import date
from pathlib import Path

import pytest

from src.services.pre_market_playbook_service import PreMarketPlaybookService


@pytest.fixture
def temp_service():
    with tempfile.TemporaryDirectory() as tmpdir:
        service = PreMarketPlaybookService(storage_dir=Path(tmpdir))
        yield service


def test_generate_pre_market_playbook(temp_service):
    target_d = date(2026, 8, 19)
    res = temp_service.generate_pre_market_playbook(target_d)
    
    assert res["date"] == "2026-08-19"
    assert res["phase"] == "pre_market_30m"
    assert "market_tone" in res
    assert res["min_cash_ratio"] == 30
    assert len(res["strategy_timeline"]) == 3
    
    # 验证落盘文件存在
    saved = temp_service.get_playbook_by_date("2026-08-19")
    assert saved is not None
    assert saved["market_tone"] == res["market_tone"]


def test_evaluate_call_auction_authenticity_bullish(temp_service):
    target_d = date(2026, 8, 19)
    temp_service.generate_pre_market_playbook(target_d)
    
    # 模拟强大多头共振数据
    mock_a50 = {"price": 12800.0, "change_pct": 1.8, "source": "test"}
    mock_north = {"net_flow_w": 35000.0, "net_flow_str": "+3.50 亿元", "intensity_label": "大幅净流入"}
    mock_leaders = {
        "tech_leaders": [{"change_pct": 2.5}, {"change_pct": 1.8}],
        "weight_leaders": [{"change_pct": 1.2}, {"change_pct": 0.8}],
    }
    
    res = temp_service.evaluate_call_auction_authenticity(
        target_date=target_d,
        live_a50=mock_a50,
        live_north=mock_north,
        live_leaders=mock_leaders,
    )
    
    assert res["authenticity_score"] >= 75.0
    assert res["authenticity_type"] == "true_breakout"
    assert "多头共振" in res["authenticity_label"]


def test_evaluate_call_auction_authenticity_trap(temp_service):
    target_d = date(2026, 8, 19)
    temp_service.generate_pre_market_playbook(target_d)
    
    # 模拟虚高诱多背离数据
    mock_a50 = {"price": 12200.0, "change_pct": -1.5, "source": "test"}
    mock_north = {"net_flow_w": -25000.0, "net_flow_str": "-2.50 亿元", "intensity_label": "大幅流出"}
    mock_leaders = {
        "tech_leaders": [{"change_pct": -1.2}, {"change_pct": -0.8}],
        "weight_leaders": [{"change_pct": -0.9}, {"change_pct": -1.5}],
    }
    
    res = temp_service.evaluate_call_auction_authenticity(
        target_date=target_d,
        live_a50=mock_a50,
        live_north=mock_north,
        live_leaders=mock_leaders,
    )
    
    assert res["authenticity_score"] <= 45.0
    assert res["authenticity_type"] == "bull_trap"
    assert "虚高诱多" in res["authenticity_label"]


def test_evaluate_opening_momentum_and_chasing_risk(temp_service):
    target_d = date(2026, 8, 19)
    
    mock_quotes = [
        {"code": "600001", "name": "虚高标的A", "sector": "概念股", "open_pct": 4.5, "change_pct": 1.2},
        {"code": "600002", "name": "强势龙头B", "sector": "科技", "open_pct": 2.0, "change_pct": 3.5},
    ]
    
    res = temp_service.evaluate_opening_momentum(target_date=target_d, live_quotes=mock_quotes)
    
    assert res["phase"] == "opening_15m_momentum"
    assert res["chasing_risk_stocks_count"] >= 1
    assert res["chasing_risk_stocks"][0]["code"] == "600001"
    assert res["chasing_risk_stocks"][0]["risk_level"] == "HIGH"


def test_monitor_intraday_defense_trigger(temp_service):
    mock_market = {
        "indices": [
            {"code": "000001", "name": "上证指数", "price": 3080.0, "vwap": 3100.0, "high": 3120.0, "change_pct": -0.8},
            {"code": "399001", "name": "深证成指", "price": 9450.0, "vwap": 9510.0, "high": 9580.0, "change_pct": -1.0},
        ]
    }
    
    res = temp_service.monitor_intraday_defense(market_quotes=mock_market)
    
    assert res["is_defense_triggered"] is True
    assert res["defense_level"] == "CRITICAL_DEFENSE"
    assert res["min_cash_ratio"] == 30
    assert "防守纪律" in res["defense_title"]


def test_get_history(temp_service):
    d1 = date(2026, 8, 18)
    d2 = date(2026, 8, 19)
    temp_service.generate_pre_market_playbook(d1)
    temp_service.generate_pre_market_playbook(d2)
    
    hist = temp_service.get_playbook_history(limit=5)
    assert len(hist) >= 2
    dates = [h["date"] for h in hist]
    assert "2026-08-19" in dates
    assert "2026-08-18" in dates
