# -*- coding: utf-8 -*-
"""多维卖出决策：固定止损、固定止盈、回撤止盈。

策略自身的均线破位、RSI 等卖出信号仍由 ``strategies.evaluate_signal`` 产生；
本模块只负责统一的风控卖出优先级，供自动操盘和回测共用。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional

import pandas as pd

DEFAULT_TRAILING_TRIGGER_PCT = 0.08
DEFAULT_TRAILING_DRAWDOWN_PCT = 0.04
DEFAULT_TRAILING_LOOKBACK = 20


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return float(default)
    return result if math.isfinite(result) else float(default)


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
