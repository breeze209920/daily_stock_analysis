# -*- coding: utf-8 -*-
"""Unit tests for the Kronos prediction-scenario engine (scenario.py)."""

from __future__ import annotations

import pandas as pd

from src.services.kronos.scenario import (
    INCLUDE_SCENARIO_TRADING_ACTION,
    build_prediction_scenario,
)


def _history():
    # 60 根日线，价格 9.0 -> 10.0 缓慢上行
    closes = [9.0 + i * 0.02 for i in range(50)]
    closes += [10.0 + i * 0.01 for i in range(10)]
    highs = [c + 0.3 for c in closes]
    lows = [c - 0.3 for c in closes]
    return pd.DataFrame({"close": closes, "high": highs, "low": lows})


def _predicted_data():
    base = 10.0
    bars = []
    for i in range(5):
        c = round(base * (1 + 0.01 * (i + 1)), 4)
        bars.append(
            {
                "date": f"2026-08-{5 + i}",
                "open": round(c * 0.99, 4),
                "high": round(c * 1.03, 4),
                "low": round(c * 0.97, 4),
                "close": c,
                "upper_bound": round(c * 1.02, 4),
                "lower_bound": round(c * 0.98, 4),
                "upper_bound_95": round(c * 1.05, 4),
                "lower_bound_95": round(c * 0.95, 4),
                "prob_up": 0.65,
                "turn_point": None,
                "reliable_horizon": i < 3,
            }
        )
    return bars


def _summary(**overrides):
    base = {
        "last_close": 10.0,
        "pred_final_close": 10.5,
        "pred_change_pct": 5.0,
        "pred_max_close": 10.8,
        "pred_min_close": 9.7,
        "direction": "up",
        "expected_profit_ratio": 1.4,
        "reliable_horizon": 3,
    }
    base.update(overrides)
    return base


def test_scenarios_probabilities_sum_to_100():
    res = build_prediction_scenario(
        df=_history(),
        predicted_data=_predicted_data(),
        summary=_summary(),
        quality={"consensus_score": 72, "reliable_horizon": 3},
    )
    probs = [s["prob"] for s in res["scenarios"] if s["prob"] is not None]
    assert abs(sum(probs) - 100.0) <= 1.5, probs


def test_key_levels_are_sorted_and_sane():
    res = build_prediction_scenario(df=_history(), predicted_data=_predicted_data(), summary=_summary())
    kl = res["key_levels"]
    assert kl["support"] == sorted(kl["support"], reverse=True)
    assert kl["resistance"] == sorted(kl["resistance"])
    assert kl["pred_low"] < kl["pred_high"]
    assert kl["support"] and kl["resistance"]


def test_empty_input_degrades_gracefully():
    res = build_prediction_scenario(df=None, predicted_data=[], summary={})
    assert res["advice"]["bias"] in ("偏多", "偏空", "震荡")
    assert res["key_levels"]["pred_high"] == res["key_levels"]["pred_low"]
    probs = [s["prob"] for s in res["scenarios"] if s["prob"] is not None]
    assert abs(sum(probs) - 100.0) <= 1.5


def test_up_direction_yields_bullish_advice():
    """上涨情景：方向偏好仍为「偏多」，但操作倾向文案受交易语义开关控制。

    - ``advice.bias``（偏多 / 偏空 / 震荡）是**情景形态描述**，由预测方向直接决定，
      与交易语义开关无关，故恒为「偏多」—— 这一条不随开关变化。
    - ``advice.action`` / ``advice.reason`` 是**可执行交易动作**：2026-10-07 起随
      ``scenario.INCLUDE_SCENARIO_TRADING_ACTION = False`` 下线（依据：1 日回测显示
      次日方向 / 动作无预测力），此后 action 统一为中性观望文案、reason 去掉
      「预测方向偏多」。开关位置与回滚步骤见 ``docs/交易语义下线开关与回滚指南.md``
      第 14 项。
    - 断言按开关分支、而不是写死「永远观望」：该开关是**回滚开关**，翻回 True 即恢复
      「正T偏好」原文案，写死会让回滚后的测试变成新的红灯。
      （旧断言 ``"正T" in action`` 自 2026-10-07 下线起一直失败，2026-10-08 修正。）
    """
    # 夹具说明：summary 方向取 up；quality 给 80 分高共识（与预测方向一致）；
    # 预测段 prob_up 用 _predicted_data() 默认的 0.65（偏多）。三者同向，
    # 保证这里测到的是「上涨情景」本身，而不是被低共识/低 prob_up 抵消后的中性结果。
    res = build_prediction_scenario(
        df=_history(),
        predicted_data=_predicted_data(),
        summary=_summary(direction="up"),
        quality={"consensus_score": 80},
    )
    assert res["advice"]["bias"] == "偏多"
    # 动作文案的两套期望值，按开关分支（背景见 docstring）
    if INCLUDE_SCENARIO_TRADING_ACTION:
        assert "正T" in res["advice"]["action"]
    else:
        # 下线后：动作统一为中性观望，reason 不再出现「预测方向{bias}」
        assert "正T" not in res["advice"]["action"]
        assert res["advice"]["action"].startswith("观望")
        assert "预测方向" not in res["advice"]["reason"]
        assert "次日方向 / 动作经回测无预测力" in res["advice"]["reason"]
    # 情景概率：上涨预测下乐观情景概率不得低于悲观情景（与下面 down 用例对称
    # —— 那侧要靠把 prob_up 压到 0.35 才把 bear 抬起来）。此断言与交易语义开关无关。
    bull = next(s for s in res["scenarios"] if s["tag"] == "bull")
    bear = next(s for s in res["scenarios"] if s["tag"] == "bear")
    assert bull["prob"] >= bear["prob"]


def test_down_direction_yields_bearish_advice():
    # 预测段整体 prob_up 低 → 悲观情景概率更高
    down_data = [{**b, "prob_up": 0.35} for b in _predicted_data()]
    res = build_prediction_scenario(
        df=_history(),
        predicted_data=down_data,
        summary=_summary(direction="down"),
        quality={"consensus_score": 30},
    )
    assert res["advice"]["bias"] == "偏空"
    bear = next(s for s in res["scenarios"] if s["tag"] == "bear")
    bull = next(s for s in res["scenarios"] if s["tag"] == "bull")
    assert bear["prob"] >= bull["prob"]


def test_reliability_horizon_passthrough():
    res = build_prediction_scenario(
        df=_history(),
        predicted_data=_predicted_data(),
        summary=_summary(),
        quality={"reliable_horizon": 4, "data_source": "akshare", "market_regime": "trend_up"},
    )
    assert res["reliability"]["reliable_horizon"] == 4
    assert res["reliability"]["data_source"] == "akshare"
    assert res["reliability"]["market_regime"] == "trend_up"
