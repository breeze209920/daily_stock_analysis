# -*- coding: utf-8 -*-
"""
单元测试：首板定龙头 · 绝密三招擒龙选股与次日集合竞价接力系统
"""

import pytest

from src.services.dragon_catch_service import DragonCatchService


@pytest.fixture
def service(monkeypatch):
    # 「预测收阳」闸门依赖实时预测数据（无行情/无模型时恒为 False）。
    # 本文件只测五步筛选与三招打分，把闸门固定为放行，避免数据环境决定断言；
    # 闸门本身由 tests/test_stock_pool.py 覆盖。
    monkeypatch.setattr("src.services.stock_pool.is_predicted_up_day", lambda code: True)
    return DragonCatchService()


def test_five_step_filters(service):
    """测试阶段 1：基础五步筛选剔除法"""
    # 1. 价格超 35 元
    res1 = service.evaluate_candidate(
        stock_code="000001", stock_name="高价标的", price=38.5, circ_mv=80.0,
        limit_up_count_6m=4, max_continuous_limit_1y=2, sector_name="科技",
        sector_limit_count=3, first_limit_time="09:35:00", is_one_word_limit=False,
        break_limit_count=0, seal_amount=5000.0, day_amount=30000.0,
    )
    assert not res1.passed_five_steps
    assert any("超过35元" in r for r in res1.eliminated_reasons)

    # 2. 流通市值超 200 亿
    res2 = service.evaluate_candidate(
        stock_code="000002", stock_name="大盘标的", price=15.0, circ_mv=250.0,
        limit_up_count_6m=4, max_continuous_limit_1y=2, sector_name="消费",
        sector_limit_count=3, first_limit_time="09:35:00", is_one_word_limit=False,
        break_limit_count=0, seal_amount=5000.0, day_amount=30000.0,
    )
    assert not res2.passed_five_steps
    assert any("超过200亿" in r for r in res2.eliminated_reasons)

    # 3. 近半年涨停不足 3 次
    res3 = service.evaluate_candidate(
        stock_code="000003", stock_name="钝化标的", price=12.0, circ_mv=50.0,
        limit_up_count_6m=1, max_continuous_limit_1y=1, sector_name="能源",
        sector_limit_count=3, first_limit_time="09:35:00", is_one_word_limit=False,
        break_limit_count=0, seal_amount=5000.0, day_amount=30000.0,
    )
    assert not res3.passed_five_steps
    assert any("不足3次" in r for r in res3.eliminated_reasons)

    # 4. 近一年出现过 4 连板
    res4 = service.evaluate_candidate(
        stock_code="000004", stock_name="透支标的", price=18.0, circ_mv=60.0,
        limit_up_count_6m=5, max_continuous_limit_1y=4, sector_name="制造",
        sector_limit_count=3, first_limit_time="09:35:00", is_one_word_limit=False,
        break_limit_count=0, seal_amount=5000.0, day_amount=30000.0,
    )
    assert not res4.passed_five_steps
    assert any("4连板" in r for r in res4.eliminated_reasons)

    # 5. 无板块支撑独立板
    res5 = service.evaluate_candidate(
        stock_code="000005", stock_name="独立标的", price=10.0, circ_mv=40.0,
        limit_up_count_6m=4, max_continuous_limit_1y=2, sector_name="小众",
        sector_limit_count=1, first_limit_time="09:35:00", is_one_word_limit=False,
        break_limit_count=0, seal_amount=5000.0, day_amount=30000.0,
    )
    assert not res5.passed_five_steps
    assert any("梯队效应" in r for r in res5.eliminated_reasons)


def test_three_tricks_scoring_and_top3(service):
    """测试阶段 2：绝密三招擒龙打分与 Top 3 精选"""
    pool = [
        # 候选 1：完美龙头（早盘 9:32 首封，零炸板，封单比 25%，五步全过）
        {
            "code": "002001", "name": "龙头A", "price": 18.5, "circ_mv": 65.0,
            "limit_up_count_6m": 5, "max_continuous_limit_1y": 2, "sector_name": "人工智能",
            "sector_limit_count": 4, "first_limit_time": "09:32:00", "is_one_word_limit": False,
            "break_limit_count": 0, "seal_amount": 12000.0, "day_amount": 48000.0,
        },
        # 候选 2：强力龙头（9:45 首封，零炸板，封单比 18%）
        {
            "code": "002002", "name": "龙头B", "price": 22.0, "circ_mv": 90.0,
            "limit_up_count_6m": 4, "max_continuous_limit_1y": 3, "sector_name": "半导体",
            "sector_limit_count": 3, "first_limit_time": "09:45:00", "is_one_word_limit": False,
            "break_limit_count": 0, "seal_amount": 9000.0, "day_amount": 50000.0,
        },
        # 候选 3：优质龙头（10:15 首封，炸板 1 次回封，封单比 12%）
        {
            "code": "002003", "name": "龙头C", "price": 11.2, "circ_mv": 45.0,
            "limit_up_count_6m": 3, "max_continuous_limit_1y": 2, "sector_name": "机器人",
            "sector_limit_count": 3, "first_limit_time": "10:15:00", "is_one_word_limit": False,
            "break_limit_count": 1, "seal_amount": 6000.0, "day_amount": 45000.0,
        },
        # 候选 4：一字板（被三招排除）
        {
            "code": "002004", "name": "一字板D", "price": 14.0, "circ_mv": 50.0,
            "limit_up_count_6m": 4, "max_continuous_limit_1y": 2, "sector_name": "低空经济",
            "sector_limit_count": 3, "first_limit_time": "09:25:00", "is_one_word_limit": True,
            "break_limit_count": 0, "seal_amount": 20000.0, "day_amount": 5000.0,
        },
        # 候选 5：反复炸板 3 次（被三招排除）
        {
            "code": "002005", "name": "烂板E", "price": 9.5, "circ_mv": 35.0,
            "limit_up_count_6m": 4, "max_continuous_limit_1y": 2, "sector_name": "低空经济",
            "sector_limit_count": 3, "first_limit_time": "09:35:00", "is_one_word_limit": False,
            "break_limit_count": 3, "seal_amount": 2000.0, "day_amount": 30000.0,
        },
    ]

    result = service.screen_dragon_top3(pool)
    assert result["total_screened"] == 5
    assert result["passed_count"] == 3
    assert len(result["top3_dragons"]) == 3

    top1 = result["top3_dragons"][0]
    assert top1["stock_code"] == "002001"
    assert top1["is_dragon_top3"] is True
    assert top1["dragon_score"] >= 90.0  # 35 + 35 + 30 = 100
    assert "集合竞价" in top1["next_day_auction_hint"]
