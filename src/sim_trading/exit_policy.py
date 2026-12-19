# -*- coding: utf-8 -*-
"""多维卖出决策：固定止损、固定止盈、回撤止盈。

策略自身的均线破位、RSI 等卖出信号仍由 ``strategies.evaluate_signal`` 产生；
本模块只负责统一的风控卖出优先级，供自动操盘和回测共用。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from src.utils.numbers import finite_float_or

import pandas as pd

# 2026-12-19 收紧默认：浮盈 5% 即启用移动止盈，从高点回撤 2.5% 落袋。
# 原 8%/4% 对当日冲高回落过于宽松（实盘案例：盘中浮盈 +8.8% 尾盘倒亏 -3.1%，
# 4% 回撤线到收盘都没触及）。用户仍可通过 params 覆盖为任意档位。
DEFAULT_TRAILING_TRIGGER_PCT = 0.05
DEFAULT_TRAILING_DRAWDOWN_PCT = 0.025
DEFAULT_TRAILING_LOOKBACK = 20


def _num(value: Any, default: float = 0.0) -> float:
    # 薄委托：历史语义（非法/NaN/Inf -> float(default)）由公共 finite_float_or 承载。
    return finite_float_or(value, default)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def evaluate_exit_decision(
    *,
    frame: Optional[pd.DataFrame],
    avg_cost: float,
    current_price: float,
    stop_loss_pct: float,
    take_profit_pct: float,
    params: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """返回是否触发卖出及原因；未触发时 ``triggered=False``。"""
    raw = dict(params or {})
    if avg_cost <= 0 or current_price <= 0:
        return {"triggered": False, "reason": "", "pnl_pct": 0.0}

    pnl_pct = current_price / avg_cost - 1.0
    stop_loss = _clamp(_num(stop_loss_pct), 0.0, 1.0)
    take_profit = _clamp(_num(take_profit_pct), 0.0, 5.0)

    if stop_loss > 0 and pnl_pct <= -stop_loss:
        return {
            "triggered": True,
            "condition": "stop_loss",
            "reason": f"触发止损：浮亏 {pnl_pct * 100:.2f}%",
            "pnl_pct": round(pnl_pct * 100, 4),
        }
    if take_profit > 0 and pnl_pct >= take_profit:
        return {
            "triggered": True,
            "condition": "take_profit",
            "reason": f"触发止盈：浮盈 {pnl_pct * 100:.2f}%",
            "pnl_pct": round(pnl_pct * 100, 4),
        }

    # 目标位止盈（auto_trader 注入 params.pred_high）：现价触及「预测高位」即高位出货，
    # 实现「低位吸入、高位出」，默认启用、可关闭。
    # 口径：pred_high 优先取「选股时记录」的目标位（selection，与选股看到的严格同值），
    # 其次是本 tick 取的面板预测最高（panel），面板不可用时回退引擎预测（engine）；
    # 来源由 pred_high_source 标注，仅用于可解释性。
    #
    # 追加约束（2026-10-14 复盘修复）：**目标位必须高于持仓成本**才允许以「止盈」名义卖出。
    # 此前只要现价触及 pred_high 就触发，实测出现过「触及面板预测高位 28.96，目标位止盈（浮盈 -2.33%）」
    # —— 预测高位低于成本时，这条规则实际是在亏损区卖出，语义失真且会掩盖真实止损需求。
    # 阈值可由 params.pred_target_min_profit_pct 覆盖（默认 0，即至少不亏）。
    pred_high = _num(raw.get("pred_high"), 0.0)
    pred_high_source = str(raw.get("pred_high_source") or "").strip().lower()
    pred_target_enabled = _as_bool(raw.get("pred_target_take_profit_enabled"), True)
    pred_target_min_profit = max(0.0, _num(raw.get("pred_target_min_profit_pct"), 0.0))
    pred_target_above_cost = pred_high >= avg_cost * (1.0 + pred_target_min_profit)
    if (
        pred_target_enabled
        and pred_high > 0
        and pred_target_above_cost
        and current_price >= pred_high * 0.995
    ):
        origin = (
            "选股时预测" if pred_high_source == "selection"
            else "面板预测" if pred_high_source == "panel"
            else "引擎预测" if pred_high_source == "engine"
            else "预测"
        )
        return {
            "triggered": True,
            "condition": "pred_target_take_profit",
            "reason": f"触及{origin}高位 {pred_high:.2f}，目标位止盈（浮盈 {pnl_pct * 100:.2f}%）",
            "pnl_pct": round(pnl_pct * 100, 4),
            "pred_high": round(pred_high, 4),
            "pred_high_source": pred_high_source or None,
        }

    trailing_enabled = _as_bool(raw.get("trailing_take_profit_enabled"), True)
    trigger_pct = _clamp(
        _num(raw.get("trailing_take_profit_trigger_pct"), DEFAULT_TRAILING_TRIGGER_PCT),
        0.0,
        5.0,
    )
    drawdown_pct = _clamp(
        _num(raw.get("trailing_take_profit_drawdown_pct"), DEFAULT_TRAILING_DRAWDOWN_PCT),
        0.001,
        1.0,
    )
    lookback = max(3, min(120, int(_num(raw.get("trailing_take_profit_lookback"), DEFAULT_TRAILING_LOOKBACK))))

    if trailing_enabled and trigger_pct > 0 and pnl_pct >= trigger_pct and frame is not None and not frame.empty:
        high = (
            pd.to_numeric(frame["high"], errors="coerce").dropna().tail(lookback)
            if "high" in frame.columns
            else pd.Series(dtype=float)
        )
        peak = float(high.max()) if not high.empty else current_price
        peak = max(peak, current_price)
        drawdown = current_price / peak - 1.0 if peak > 0 else 0.0
        if drawdown <= -drawdown_pct:
            return {
                "triggered": True,
                "condition": "trailing_take_profit",
                "reason": (
                    f"触发回撤止盈：浮盈 {pnl_pct * 100:.2f}%，"
                    f"从近 {lookback} 日高点回撤 {abs(drawdown) * 100:.2f}%"
                ),
                "pnl_pct": round(pnl_pct * 100, 4),
                "peak_price": round(peak, 4),
                "drawdown_pct": round(drawdown * 100, 4),
            }

    return {
        "triggered": False,
        "condition": "",
        "reason": "",
        "pnl_pct": round(pnl_pct * 100, 4),
    }
