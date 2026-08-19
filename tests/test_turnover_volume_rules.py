# -*- coding: utf-8 -*-
"""换手率×量比交叉判定共享规则模块测试（四条铁律 + 分档）。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.services.quant.turnover_volume_rules import (
    classify_turnover,
    is_panic_turnover,
    judge_turnover_volume_cross,
)


def test_classify_turnover_tiers() -> None:
    assert classify_turnover(60.0) == "恐慌出逃区间"
    assert classify_turnover(30.0) == "超高风险区间"
    assert classify_turnover(10.0) == "高活跃度区间"
    assert classify_turnover(4.0) == "中度活跃区间"
    assert classify_turnover(2.0) == "低活跃区间"
    assert classify_turnover(0.5) == "死寂区间"
    assert is_panic_turnover(51.0) is True
    assert is_panic_turnover(25.0) is False


def test_rule_4_high_turnover_low_volume_ratio() -> None:
    scenario, advice = judge_turnover_volume_cross(8.0, 1.1, 0.3)
    assert "资金撤退" in scenario
    assert "果断离场" in advice


def test_rule_3_low_position_accumulation() -> None:
    scenario, advice = judge_turnover_volume_cross(12.0, 6.0, 0.2)
    assert "主力吸筹" in scenario


def test_rule_3_high_position_distribution() -> None:
    scenario, advice = judge_turnover_volume_cross(12.0, 6.0, 0.9)
    assert "出货风险" in scenario
    assert "不做接盘侠" in advice


def test_rule_2_continuous_funding() -> None:
    scenario, _ = judge_turnover_volume_cross(7.0, 4.0, 0.5)
    assert "主升浪" in scenario


def test_rule_1_standard_launch() -> None:
    scenario, _ = judge_turnover_volume_cross(6.0, 2.5, 0.5)
    assert "标准启动" in scenario


def test_high_position_suppresses_bullish_rules() -> None:
    scenario, _ = judge_turnover_volume_cross(6.0, 2.5, 0.9)
    assert scenario == ""


def test_below_min_turnover_skipped() -> None:
    scenario, _ = judge_turnover_volume_cross(4.0, 2.5, 0.5)
    assert scenario == ""


def test_missing_inputs_skipped() -> None:
    assert judge_turnover_volume_cross(None, 2.5, 0.5) == ("", "")
    assert judge_turnover_volume_cross(6.0, None, 0.5) == ("", "")
    assert judge_turnover_volume_cross("x", 2.5, 0.5) == ("", "")
