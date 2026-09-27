# -*- coding: utf-8 -*-
"""低位买入时机评分。

评分只使用两类可解释信息：
    1. 量化快照中的概率、盈亏比、趋势和严格机会等级；
    2. 最新日线与实时行情中的回踩位置、均线结构、RSI、日内分位和当日涨幅。

该模块是纯函数模块，自动操盘与回测共用同一套时机判断，避免“回测能买、模拟盘
却按另一套规则买”的口径漂移。
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Optional

import pandas as pd

DEFAULT_ENTRY_MIN_SCORE = 55.0
DEFAULT_MAX_ENTRY_DAY_GAIN_PCT = 4.0
DEFAULT_MAX_ENTRY_PERCENTILE = 0.65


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


def entry_timing_policy(params: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """从策略参数解析买入时机闸门。"""
    raw = dict(params or {})
    return {
        "enabled": _as_bool(raw.get("entry_timing_enabled"), True),
        "min_score": _clamp(_num(raw.get("entry_min_score"), DEFAULT_ENTRY_MIN_SCORE), 0.0, 100.0),
        "max_day_gain_pct": _clamp(
            _num(raw.get("entry_max_day_gain_pct"), DEFAULT_MAX_ENTRY_DAY_GAIN_PCT),
            0.0,
            20.0,
        ),
        "max_percentile": _clamp(
            _num(raw.get("entry_max_percentile"), DEFAULT_MAX_ENTRY_PERCENTILE),
            0.1,
            1.0,
        ),
    }


def rank_candidate_timing(row: Mapping[str, Any]) -> dict[str, Any]:
    """仅根据量化快照给候选打时机分，供候选池排序和界面展示。"""
    score = 50.0
    reasons: list[str] = []

    probability = _num(
        row.get("next_day_probability_pct", row.get("probability_pct"))
    )
    if probability >= 65.0:
        score += 12.0
        reasons.append(f"次日概率 {probability:.1f}%")
    elif probability >= 55.0:
        score += 6.0

    risk_reward = _num(row.get("risk_reward_ratio"))
    if risk_reward >= 1.5:
        score += 10.0
        reasons.append(f"盈亏比 {risk_reward:.2f}")
    elif risk_reward >= 1.0:
        score += 4.0

    trend_score = _num(row.get("trend_score"), 50.0)
    if trend_score >= 65.0:
        score += 8.0
        reasons.append(f"趋势分 {trend_score:.1f}")
    elif trend_score < 45.0:
        score -= 8.0

    grade = str(row.get("grade") or row.get("opportunity_grade") or "")
    if row.get("strict_opportunity") or grade.startswith("A"):
        score += 10.0
        reasons.append("严格机会")
    elif row.get("entry_ready") or grade.startswith("B"):
        score += 6.0
        reasons.append("满足入场条件")

    change_pct = abs(_num(row.get("change_pct")))
    if change_pct >= 7.0:
        score -= 10.0
        reasons.append("当日异动偏大")

    final_score = round(_clamp(score, 0.0, 100.0), 1)
    return {
        "entry_score": final_score,
        "entry_label": _label_for_score(final_score),
        "entry_reasons": reasons[:4],
    }


def _label_for_score(score: float) -> str:
    if score >= 75.0:
        return "低位优质"
    if score >= DEFAULT_ENTRY_MIN_SCORE:
        return "回踩可介入"
    return "时机未到"


def _technical_context(frame: Optional[pd.DataFrame]) -> dict[str, Optional[float]]:
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return {}
    close = pd.to_numeric(frame.get("close"), errors="coerce").dropna()
    if len(close) < 2:
        return {}

    current = float(close.iloc[-1])
    previous = float(close.iloc[-2])
    ma5 = float(close.rolling(5, min_periods=3).mean().iloc[-1]) if len(close) >= 3 else current
    ma10 = float(close.rolling(10, min_periods=5).mean().iloc[-1]) if len(close) >= 5 else current
    ma20 = float(close.rolling(20, min_periods=10).mean().iloc[-1]) if len(close) >= 10 else current

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, pd.NA)
    rsi = float((100 - 100 / (1 + rs)).fillna(50.0).iloc[-1])

    recent = close.tail(20)
    recent_low = float(recent.min())
    recent_high = float(recent.max())
    range_position = (
        (current - recent_low) / (recent_high - recent_low)
        if recent_high > recent_low
        else 0.5
    )

    return {
        "current": current,
        "day_gain_pct": (current / previous - 1.0) * 100.0 if previous > 0 else 0.0,
        "ma5": ma5,
        "ma10": ma10,
        "ma20": ma20,
        "rsi14": rsi,
        "range_position_20d": range_position,
        "recent_low": recent_low,
    }


def evaluate_entry_timing(
    *,
    frame: Optional[pd.DataFrame],
    params: Optional[Mapping[str, Any]] = None,
    candidate: Optional[Mapping[str, Any]] = None,
    day_gain_pct: Optional[float] = None,
    percentile: Optional[float] = None,
) -> dict[str, Any]:
    """返回是否允许买入及可解释评分。

    ``percentile`` 为实时价在当日高低区间的位置（0=最低，1=最高）。
    ``day_gain_pct`` 为实时涨幅；缺失时回退到日线末两根。
    """
    policy = entry_timing_policy(params)
    row = dict(candidate or {})
    technical = _technical_context(frame)

    ranked = rank_candidate_timing(row) if row else {"entry_score": 50.0, "entry_reasons": []}
    score = float(ranked["entry_score"])
    reasons = list(ranked.get("entry_reasons") or [])
    blockers: list[str] = []

    current = _num(technical.get("current"), 0.0)
    ma5 = _num(technical.get("ma5"), current)
    ma10 = _num(technical.get("ma10"), current)
    ma20 = _num(technical.get("ma20"), current)
    rsi = _num(technical.get("rsi14"), 50.0)
    range_position = _num(technical.get("range_position_20d"), 0.5)

    if current > 0:
        if ma5 >= ma10 >= ma20:
            score += 8.0
            reasons.append("均线多头")
        if current <= ma5 * 1.015:
            score += 8.0
            reasons.append("回踩 MA5 附近")
        elif current >= ma20 * 1.15:
            score -= 12.0
            blockers.append("偏离 MA20 过远")

        if 35.0 <= rsi <= 55.0:
            score += 8.0
            reasons.append(f"RSI {rsi:.1f} 处于承接区")
        elif rsi >= 72.0:
            score -= 12.0
            blockers.append(f"RSI {rsi:.1f} 偏高")

        if range_position <= 0.35:
            score += 10.0
            reasons.append("位于 20 日区间低位")
        elif range_position >= 0.78:
            score -= 15.0
            # 实时分位可用于覆盖日线区间：上升趋势中的回踩会同时呈现
            # “20 日区间偏高 + 日内低位”，此时不应被日线位置误杀。
            if percentile is None:
                blockers.append("接近 20 日区间高位")

    effective_day_gain = (
        _num(day_gain_pct, _num(technical.get("day_gain_pct"), 0.0))
        if day_gain_pct is not None
        else _num(technical.get("day_gain_pct"), 0.0)
    )
    if effective_day_gain > policy["max_day_gain_pct"]:
        blockers.append(
            f"当日涨幅 {effective_day_gain:.2f}% 超过 {policy['max_day_gain_pct']:.2f}%"
        )

    effective_percentile = _num(percentile, -1.0) if percentile is not None else None
    if effective_percentile is not None and effective_percentile >= 0.0:
        if effective_percentile <= 0.30:
            score += 10.0
            reasons.append("处于日内低位")
        if effective_percentile > policy["max_percentile"]:
            blockers.append(
                f"日内分位 {effective_percentile:.0%} 高于 {policy['max_percentile']:.0%}"
            )

    final_score = round(_clamp(score, 0.0, 100.0), 1)
    passed = bool(policy["enabled"]) and final_score >= policy["min_score"] and not blockers

    if current > 0:
        support = min(value for value in (ma5, ma10, current) if value > 0)
        low_buy_price = round(max(0.01, support * 0.985), 3)
        high_buy_price = round(max(low_buy_price, min(ma5, current * 1.015)), 3)
    else:
        low_buy_price = high_buy_price = None

    return {
        **policy,
        "entry_score": final_score,
        "entry_label": _label_for_score(final_score),
        "passed": passed,
        "blocked": bool(blockers),
        "blockers": blockers,
        "reasons": list(dict.fromkeys(reasons))[:5],
        "low_buy_price": low_buy_price,
        "high_buy_price": high_buy_price,
        "day_gain_pct": round(effective_day_gain, 3),
        "percentile": round(effective_percentile, 4) if effective_percentile is not None else None,
    }
