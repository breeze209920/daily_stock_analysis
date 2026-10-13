# -*- coding: utf-8 -*-
"""关键价位提醒（低位/高位区间、接近支撑压力）的判定与文案测试。

锁定三件事：
1. 参数在保存时就被归一化（区间上下沿排序、容差范围、支撑/压力枚举），非法配置直接拒绝；
2. 判定用实时价：进入区间 / 逼近关键位才触发，差一点不触发（避免误报）；
3. 触发文案自带「信号类型 + 参考价位 + 趋势说明」，前端弹窗可直接展示。
"""
from __future__ import annotations

import pytest

from src.services.alert_service import SYMBOL_ALERT_TYPES
from src.services.price_level_alerts import (
    PriceLevelAlert,
    evaluate_price_level,
    normalize_price_level_parameters,
    threshold_for_price_level,
)


def test_alert_type_is_registered_for_symbol_rules() -> None:
    """类型必须挂在个股规则集合里，否则 API 层会直接拒绝创建。"""
    assert "price_level" in SYMBOL_ALERT_TYPES


def test_normalize_sorts_zone_bounds_and_rejects_bad_parameters() -> None:
    normalized = normalize_price_level_parameters("price_level", {"mode": "low_zone", "low": 12.5, "high": 11.8})
    assert normalized == {"mode": "low_zone", "low": 11.8, "high": 12.5}

    normalized_near = normalize_price_level_parameters(
        "price_level",
        {"mode": "near_level", "level": 9.5, "level_kind": "resistance", "tolerance_pct": 0.8},
    )
    assert normalized_near["level_kind"] == "resistance"
    assert normalized_near["tolerance_pct"] == 0.8

    with pytest.raises(ValueError):
        normalize_price_level_parameters("price_level", {"mode": "somewhere", "low": 1, "high": 2})
    with pytest.raises(ValueError):
        normalize_price_level_parameters("price_level", {"mode": "low_zone", "low": 0, "high": 2})
    with pytest.raises(ValueError):
        normalize_price_level_parameters("price_level", {"mode": "near_level", "level": 9.5, "level_kind": "middle"})
    with pytest.raises(ValueError):
        normalize_price_level_parameters("price_level", {"mode": "near_level", "level": 9.5, "tolerance_pct": 30})


def test_low_zone_triggers_only_inside_the_zone() -> None:
    rule = PriceLevelAlert(stock_code="300450", mode="low_zone", low=36.5, high=37.1)

    inside = evaluate_price_level(rule, price=36.73, prev_close=37.2, day_low=36.6, day_high=37.5, name="先导智能")
    assert inside.status == "triggered"
    assert inside.signal_label == "低位区间"
    assert inside.reference == "36.50~37.10"
    assert inside.threshold == 37.1
    assert "先导智能（300450）" in inside.message and "36.73" in inside.message
    assert "较昨收" in inside.trend and "分位" in inside.trend

    below = evaluate_price_level(rule, price=35.9)
    assert below.status == "not_triggered"
    assert "尚未进入低位区间" in below.message


def test_high_zone_and_near_level_semantics() -> None:
    high_rule = PriceLevelAlert(stock_code="600519", mode="high_zone", low=1800.0, high=1900.0)
    assert evaluate_price_level(high_rule, price=1850.0).status == "triggered"
    assert evaluate_price_level(high_rule, price=1950.0).status == "not_triggered"

    support = PriceLevelAlert(
        stock_code="300450", mode="near_level", level=36.0, level_kind="support", tolerance_pct=0.5
    )
    # 回踩到支撑上方 0.3%：命中；离支撑 2%：不命中
    hit = evaluate_price_level(support, price=36.11)
    assert hit.status == "triggered"
    assert hit.signal_label == "接近支撑位"
    assert hit.reference == "支撑位 36.00"
    assert "距关键位" in hit.message
    assert evaluate_price_level(support, price=36.72).status == "not_triggered"

    resistance = PriceLevelAlert(
        stock_code="300450", mode="near_level", level=40.0, level_kind="resistance", tolerance_pct=1.0
    )
    near = evaluate_price_level(resistance, price=39.8)
    assert near.status == "triggered"
    assert near.signal_label == "接近压力位"
    # 已经突破压力位 1% 以上不算「接近」，交由价格突破规则处理
    assert evaluate_price_level(resistance, price=41.0).status == "not_triggered"


def test_missing_data_degrades_instead_of_silently_passing() -> None:
    broken = PriceLevelAlert(stock_code="300450", mode="low_zone", low=0.0, high=0.0)
    degraded = evaluate_price_level(broken, price=36.73)
    assert degraded.status == "degraded"
    assert "缺少区间" in degraded.message

    assert threshold_for_price_level({"mode": "low_zone", "high": 37.1}) == 37.1
    assert threshold_for_price_level({"mode": "high_zone", "low": 18.0}) == 18.0
    assert threshold_for_price_level({"mode": "near_level", "level": 36.0}) == 36.0
