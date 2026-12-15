# -*- coding: utf-8 -*-
"""交易决策辅助服务单测：纯计算，无网络依赖。

覆盖：模式区分、T+2 两段迭代、诚实性降级（abstain / 反向）、
盈利空间与盈亏比、回测校验、数据不足边界。
"""

from __future__ import annotations

import math

from src.services import trading_decision_assist as tda


def _bars(n: int = 40, drift: float = 0.05, base: float = 10.0) -> list:
    rows = []
    for i in range(n):
        c = base + i * drift
        rows.append({
            "date": f"2026-11-{i + 1:02d}",
            "open": c - 0.03, "high": c + 0.12, "low": c - 0.15,
            "close": c, "volume": 100000 + i,
        })
    return rows


def test_short_mode_iterates_to_t2():
    result = tda.build_decision_assist(_bars(), "600519", "short")
    assert result["available"] is True
    assert result["mode"] == "short"
    assert result["method"] == "iterative-two-step-t2"
    assert result["horizon_days"] == 2
    # T+1 中间态存在，且 T+2 目标四价自洽
    assert result["t1"] is not None
    target = result["target"]
    assert target["high"] >= max(target["open"], target["close"])
    assert target["low"] <= min(target["open"], target["close"])
    for key in ("open", "high", "low", "close"):
        assert isinstance(target[key], float) and target[key] > 0


def test_long_mode_has_holding_scenario_and_clamped_horizon():
    result = tda.build_decision_assist(_bars(), "000001", "long", horizon=99)
    assert result["available"] is True
    assert result["mode"] == "long"
    assert result["horizon_days"] == tda.LONG_MAX_HORIZON
    holding = result["holding"]
    assert holding is not None
    assert holding["scenario_low"] <= holding["scenario_center"] <= holding["scenario_high"]
    assert result["method"].startswith("trend-anchor-long")


def test_probability_is_bounded_and_never_fabricated():
    for mode in ("short", "long"):
        result = tda.build_decision_assist(_bars(), "600519", mode)
        assert result["available"] is True
        p = result["up_probability"]
        assert 0.0 <= p <= 1.0
        # 弱信号概率被钳制在方向信号的实证区间内（0.38~0.62），不得包装成高确定性
        assert 0.38 - 1e-9 <= p <= 0.62 + 1e-9


def test_non_actionable_degrades_feasibility():
    """方向不可行动时，无论盈利空间多大都必须降级——这是诚实性底线。"""
    result = tda.build_decision_assist(_bars(), "600519", "short")
    if not result["actionable"]:
        assert result["feasibility"] == "insufficient"
        assert "数据不足" in result["feasibility_cn"]


def test_disclaimer_always_present():
    result = tda.build_decision_assist(_bars(), "600519", "short")
    assert result["available"] is True
    assert result["disclaimer"]
    assert "非投资建议" in result["disclaimer"]


def test_price_limit_by_board():
    # 创业板 20%、北交所 30%、主板 10%：T+2 预测不得越界
    for code, limit in (("300750", 20.0), ("688981", 20.0), ("830799", 30.0), ("600519", 10.0)):
        result = tda.build_decision_assist(_bars(), code, "short")
        assert result["available"] is True
        base = result["base_price"]
        target = result["target"]
        for key in ("open", "high", "low", "close"):
            assert target[key] <= base * (1 + limit / 100) + 0.02
            assert target[key] >= base * (1 - limit / 100) - 0.02


def test_insufficient_bars():
    for bars in ([], _bars(1)):
        result = tda.build_decision_assist(bars, "600519", "short")
        assert result["available"] is False
        assert result["reason"]


def test_invalid_mode_falls_back_to_short():
    result = tda.build_decision_assist(_bars(), "600519", "bogus")
    assert result["mode"] == "short"


def test_nan_and_missing_values_are_dropped():
    bars = _bars(30)
    bars[5]["close"] = float("nan")
    bars[6]["high"] = None
    result = tda.build_decision_assist(bars, "600519", "short")
    assert result["available"] is True
    for key in ("open", "high", "low", "close"):
        val = result["target"][key]
        assert val is None or math.isfinite(val)


def test_verify_assist_reports_honestly():
    assist = tda.build_decision_assist(_bars(), "600519", "short")
    actual = {"open": 11.0, "high": 11.5, "low": 10.8, "close": 11.1}
    verified = tda.verify_assist(assist, actual)
    assert verified["available"] is True
    assert "close" in verified["fields"]
    assert isinstance(verified["range_covers_close"], bool)
    assert isinstance(verified["direction_hit"], bool)
    assert "actual_change_pct" in verified


def test_verify_assist_handles_missing():
    assert tda.verify_assist(None, {})["available"] is False
    assert tda.verify_assist({"available": False}, {})["available"] is False
