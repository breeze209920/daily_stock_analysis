# -*- coding: utf-8 -*-
"""OHLC 预测的状态自适应漂移门控（纯计算，不取数、不落库）。

背景见 ``docs/agent-dashboard/kronos-ohlc-accuracy-tuning.md`` 5.3：
整体样本上收盘方向接近抛硬币，但收益率存在正自相关的趋势段里，动量外推仍有
条件价值；随机游走 / 均值回归段则应把漂移收缩回昨收锚点。

本模块只输出 ``[min_weight, 1.0]`` 的有界权重与诊断信息，不直接改四价。
是否生效由调用方决定（``build_ohlc_forecast(regime_mode="on")`` 或
``OHLC_REGIME_DRIFT_GATE=true``），默认关闭，不改变既有预测口径。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Dict, List, Optional, Sequence

# 默认观察窗口与最小样本数：样本不足时不做状态判断（weight=1.0）
DEFAULT_LOOKBACK = 20
MIN_SAMPLES = 12
# 收益率 lag-1 自相关的趋势 / 均值回归判定边界
POSITIVE_ACF = 0.15
NEGATIVE_ACF = -0.15
# 均值回归状态下的最小漂移权重（不把四价完全压成昨收，保留区间表达）
MIN_DRIFT_WEIGHT = 0.35


def _finite_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def extract_closes(bars: Optional[Sequence[Any]]) -> List[float]:
    """从 dict / 对象两种日线输入中抽取有效收盘价，保持原顺序。"""
    closes: List[float] = []
    for bar in bars or []:
        raw = bar.get("close") if isinstance(bar, Mapping) else getattr(bar, "close", None)
        value = _finite_number(raw)
        if value is not None and value > 0:
            closes.append(value)
    return closes


def lag1_return_autocorrelation(
    closes: Sequence[float],
    *,
    min_samples: int = MIN_SAMPLES,
) -> Optional[float]:
    """日收益率的一阶自相关；样本不足或方差为零时返回 None。

    使用简单收益率而非价格水平，避免把趋势本身误判成「高自相关」。
    """
    values = [value for value in (_finite_number(item) for item in closes) if value and value > 0]
    if len(values) < max(2, int(min_samples)) + 1:
        return None
    returns = [values[i] / values[i - 1] - 1.0 for i in range(1, len(values))]
    mean = sum(returns) / len(returns)
    denominator = sum((item - mean) ** 2 for item in returns)
    if denominator <= 0:
        return None
    covariance = sum(
        (returns[i] - mean) * (returns[i - 1] - mean)
        for i in range(1, len(returns))
    )
    value = covariance / denominator
    if not math.isfinite(value):
        return None
    return max(-1.0, min(1.0, value))


def drift_gate(
    bars: Optional[Sequence[Any]],
    *,
    lookback: int = DEFAULT_LOOKBACK,
    min_samples: int = MIN_SAMPLES,
    positive_acf: float = POSITIVE_ACF,
    negative_acf: float = NEGATIVE_ACF,
    min_weight: float = MIN_DRIFT_WEIGHT,
) -> Dict[str, Any]:
    """把最近 ``lookback`` 根的收益率自相关折算成漂移权重。

    - 自相关 >= ``positive_acf``：趋势段，weight=1.0（保留原漂移）；
    - 自相关 <= ``negative_acf``：均值回归段，weight=``min_weight``；
    - 两者之间线性插值；
    - 样本不足 / 方差为零：weight=1.0，``available=False``。

    Returns:
        ``{"available", "weight", "acf_lag1", "state", "samples"}``
    """
    try:
        upper = float(positive_acf)
        lower = float(negative_acf)
        floor = float(min_weight)
    except (TypeError, ValueError):
        upper, lower, floor = POSITIVE_ACF, NEGATIVE_ACF, MIN_DRIFT_WEIGHT
    if upper <= lower:
        upper, lower = POSITIVE_ACF, NEGATIVE_ACF
    floor = max(0.0, min(1.0, floor))

    window = extract_closes(bars)[-max(2, int(lookback)):]
    acf = lag1_return_autocorrelation(window, min_samples=min_samples)
    if acf is None:
        return {
            "available": False,
            "weight": 1.0,
            "acf_lag1": None,
            "state": "insufficient",
            "samples": len(window),
        }

    if acf >= upper:
        weight, state = 1.0, "trend"
    elif acf <= lower:
        weight, state = floor, "mean_reversion"
    else:
        ratio = (acf - lower) / (upper - lower)
        weight = floor + (1.0 - floor) * ratio
        state = "transitional"
    return {
        "available": True,
        "weight": round(max(floor, min(1.0, weight)), 4),
        "acf_lag1": round(acf, 4),
        "state": state,
        "samples": len(window),
    }
