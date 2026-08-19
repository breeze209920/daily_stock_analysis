# -*- coding: utf-8 -*-
"""
板块标准化与多维加权综合指标测试
"""

import pytest
from src.services.sector_standardization_service import (
    SectorStandardizationService,
    get_sector_standardization_service,
    normalize_sector_name,
)


def test_normalize_sector_name():
    """测试不同异构数据源板块名归一化。"""
    assert normalize_sector_name("半导体及元件") == "电子"
    assert normalize_sector_name("集成电路概念") == "电子"
    assert normalize_sector_name("白酒行业") == "食品饮料"
    assert normalize_sector_name("机器人概念板块") == "机械设备"
    assert normalize_sector_name("航天装备") == "国防军工"


def test_calculate_composite_indicators():
    """测试多维上涨与下跌综合指标计算。"""
    service = SectorStandardizationService()

    # 1. 领涨放量板块
    board_up = {
        "name": "半导体",
        "change_pct": 3.5,
        "volume_ratio": 1.4,
        "turnover_rate": 4.5,
        "up_ratio": 0.85,
    }
    # 全球半导体相关指数上涨
    global_indices = {"IXIC": 2.1, "KS11": 1.8}
    macro = {"TNX": -0.5}

    res_up = service.calculate_composite_indicators(
        board=board_up,
        global_score=1.5,
        global_indices_map=global_indices,
        macro_map=macro,
    )
    assert res_up["standard_name"] == "电子"
    assert res_up["bullish_composite_index"] > res_up["bearish_composite_index"]
    assert res_up["bullish_composite_index"] >= 65.0
    assert res_up["composite_grade"] in ("强势领涨", "偏强蓄势")

    # 2. 领跌承压板块
    board_down = {
        "name": "房地产",
        "change_pct": -2.8,
        "volume_ratio": 1.2,
        "turnover_rate": 2.0,
        "up_ratio": 0.15,
    }
    res_down = service.calculate_composite_indicators(
        board=board_down,
        global_score=-0.8,
        global_indices_map={"HSI": -1.5},
    )
    assert res_down["standard_name"] == "房地产"
    assert res_down["bearish_composite_index"] > res_down["bullish_composite_index"]
    assert res_down["bearish_composite_index"] >= 60.0


def test_process_sector_rankings():
    """测试批量处理板块并整合指标。"""
    service = get_sector_standardization_service()
    raw_sectors = {
        "industry": {
            "label": "行业板块",
            "top": [{"name": "电子", "change_pct": 2.0}],
            "bottom": [{"name": "煤炭", "change_pct": -1.5}],
        }
    }
    processed = service.process_sector_rankings(
        sectors=raw_sectors,
        global_score=0.5,
    )
    assert len(processed) >= 1
    ind_group = processed[0]
    assert len(ind_group["top"]) == 1
    assert "bullish_composite_index" in ind_group["top"][0]
    assert "bearish_composite_index" in ind_group["top"][0]
    assert "composite_grade" in ind_group["top"][0]
