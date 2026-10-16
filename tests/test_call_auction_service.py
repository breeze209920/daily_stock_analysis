# -*- coding: utf-8 -*-
"""
单元测试：早盘集合竞价量能规则与五大形态智能识别服务
"""

import pytest

from src.services.call_auction_service import CallAuctionService


@pytest.fixture
def service():
    return CallAuctionService()


def test_limit_up_auction_pattern(service):
    """测试形态 1：涨停板抢筹竞价形态"""
    auction_data = {
        "matched_volume": 20000,
        "unmatched_buy_volume": 200000,  # 极长红柱
        "unmatched_sell_volume": 5000,
        "phase2_volume": 18000,
        "open_pct": 9.98,
        "turnover_rate": 0.5,
    }
    res = service.evaluate_auction("600519", auction_data=auction_data)
    assert res["pattern_code"] == "limit_up_auction"
    assert res["pattern_type"] == "bullish"
    assert res["auction_score"] == 25.0
    assert res["entry_recommendation"] == "strong_entry"
    assert "🔥 涨停抢筹竞价" in res["pattern_label"]


def test_steady_growth_auction_pattern(service):
    """测试形态 2：量能稳步增长形态"""
    auction_data = {
        "matched_volume": 100000,
        "unmatched_buy_volume": 80000,
        "unmatched_sell_volume": 30000,
        "phase2_volume": 85000,  # 9:20~9:25 占比 85%
        "open_pct": 2.5,
        "turnover_rate": 1.2,
    }
    res = service.evaluate_auction("000001", auction_data=auction_data)
    assert res["pattern_code"] == "steady_growth_auction"
    assert res["pattern_type"] == "bullish"
    assert res["auction_score"] == 18.0
    assert res["entry_recommendation"] == "moderate_entry"
    assert "🚀 量能稳增形态" in res["pattern_label"]


def test_sell_dump_auction_pattern(service):
    """测试形态 3：绿色卖单暴增形态（一票否决防守）"""
    auction_data = {
        "matched_volume": 100000,
        "unmatched_buy_volume": 10000,
        "unmatched_sell_volume": 180000,  # 密集绿柱
        "phase2_volume": 75000,
        "open_pct": -3.2,
        "turnover_rate": 1.5,
    }
    res = service.evaluate_auction("300750", auction_data=auction_data)
    assert res["pattern_code"] == "sell_dump_auction"
    assert res["pattern_type"] == "bearish"
    assert res["auction_score"] == -30.0
    assert res["entry_recommendation"] == "avoid_strictly"
    assert "⛔ 卖单暴增防守" in res["pattern_label"]


def test_washout_shakeout_pattern(service):
    """测试形态 4：缩量洗盘诱空形态"""
    auction_data = {
        "matched_volume": 50000,
        "unmatched_buy_volume": 12000,
        "unmatched_sell_volume": 10000,  # 极度缩量
        "phase2_volume": 20000,  # 40%
        "open_pct": -1.2,
        "turnover_rate": 0.15,
    }
    res = service.evaluate_auction("688981", auction_data=auction_data)
    assert res["pattern_code"] == "washout_shakeout"
    assert res["pattern_type"] == "bullish"
    assert res["auction_score"] == 12.0
    assert res["entry_recommendation"] == "low_dip_entry"
    assert "🛡️ 缩量洗盘诱空" in res["pattern_label"]


def test_bull_trap_auction_pattern(service):
    """测试形态 5：高位诱多出货形态"""
    auction_data = {
        "matched_volume": 80000,
        "unmatched_buy_volume": 20000,
        "unmatched_sell_volume": 100000,  # 上排充斥卖单
        "phase2_volume": 45000,
        "open_pct": 3.5,  # 虚高开盘
        "turnover_rate": 0.8,
    }
    res = service.evaluate_auction("002475", auction_data=auction_data)
    assert res["pattern_code"] == "bull_trap_auction"
    assert res["pattern_type"] == "bearish"
    assert res["auction_score"] == -25.0
    assert res["entry_recommendation"] == "avoid_strictly"
    assert "⚠️ 高位诱多陷阱" in res["pattern_label"]


def test_batch_evaluate_and_fallback(service):
    """测试批量评估与实时行情回退推断"""
    quotes = {
        "600519": {
            "price": 1800.0,
            "open_price": 1850.0,
            "pre_close": 1780.0,
            "volume": 2000000,
            "volume_ratio": 2.0,
            "turnover_rate": 0.8,
        },
        "000001": {
            "price": 12.0,
            "open_price": 11.5,
            "pre_close": 12.2,
            "volume": 500000,
            "volume_ratio": 0.5,
            "turnover_rate": 0.2,
        },
    }
    results = service.batch_evaluate_auction(["600519", "000001", "UNKNOWN"], quotes_map=quotes)
    assert len(results) == 3
    assert "600519" in results
    assert "000001" in results
    assert "UNKNOWN" in results
    assert results["600519"]["auction_score"] != 0.0
