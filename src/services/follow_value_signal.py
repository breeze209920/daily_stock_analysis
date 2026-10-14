# -*- coding: utf-8 -*-
"""跟随价值信号：把全量四价预测翻译成可跟随的方向提示（三重确认）。

1. 价格：实时价进入预测区间（贴近预测最低=买点区，贴近预测最高=卖出区，跌破=破位）
2. 量能：当日量比 >= 阈值（买/卖方向需要，破位不需要）
3. 台账：该标的近 30 日「收盘偏离 ≤1%」命中率 >= 阈值，过滤长期不准的票

本模块只做判定，不触发通知；接入由 alert_worker / price_level_alerts 负责。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

DEFAULT_VOLUME_RATIO = 1.2
DEFAULT_MIN_HIT_RATE = 0.5
DEFAULT_COOLDOWN_MINUTES = 30
DEFAULT_ZONE_BUFFER_PCT = 3.0
DEFAULT_BREAKDOWN_PCT = 1.0


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        return default


def is_follow_signal_enabled() -> bool:
    return str(os.getenv("SIM_FOLLOW_SIGNAL_ENABLED", "true")).strip().lower() == "true"


@dataclass(frozen=True)
class FollowSignalThresholds:
    volume_ratio: float = DEFAULT_VOLUME_RATIO
    min_hit_rate: float = DEFAULT_MIN_HIT_RATE
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES
    zone_buffer_pct: float = DEFAULT_ZONE_BUFFER_PCT
    breakdown_pct: float = DEFAULT_BREAKDOWN_PCT

    @classmethod
    def from_env(cls) -> "FollowSignalThresholds":
        try:
            cooldown = int(_env_float("SIM_FOLLOW_SIGNAL_COOLDOWN_MINUTES", DEFAULT_COOLDOWN_MINUTES))
        except (TypeError, ValueError):
            cooldown = DEFAULT_COOLDOWN_MINUTES
        return cls(
            volume_ratio=_env_float("SIM_FOLLOW_SIGNAL_VOLUME_RATIO", DEFAULT_VOLUME_RATIO),
            min_hit_rate=_env_float("SIM_FOLLOW_SIGNAL_MIN_HIT_RATE", DEFAULT_MIN_HIT_RATE),
            cooldown_minutes=max(1, cooldown),
        )


def _none(reason: str, confirmed: Optional[list] = None) -> Dict[str, Any]:
    return {"action": "none", "label": "", "reason": reason, "confirmed_by": confirmed or []}


def evaluate_follow_value_signal(
    *,
    price: Optional[float],
    predicted_low: Optional[float],
    predicted_high: Optional[float],
    volume_ratio: Optional[float] = None,
    ledger_hit_rate: Optional[float] = None,
    thresholds: Optional[FollowSignalThresholds] = None,
    enabled: Optional[bool] = None,
) -> Dict[str, Any]:
    """返回 {'action','label','reason','confirmed_by'}；无信号时 action='none'。"""
    th = thresholds or FollowSignalThresholds.from_env()
    on = is_follow_signal_enabled() if enabled is None else bool(enabled)
    if not on:
        return _none("跟随提醒未开启")
    if price is None or predicted_low is None or predicted_high is None:
        return _none("缺少价格或预测区间")
    try:
        p, low, high = float(price), float(predicted_low), float(predicted_high)
    except (TypeError, ValueError):
        return _none("价格/区间不是数值")
    if low <= 0 or high <= 0 or high < low:
        return _none("预测区间非法")

    if ledger_hit_rate is not None and float(ledger_hit_rate) < th.min_hit_rate:
        return _none(f"台账命中率 {float(ledger_hit_rate):.0%} 低于阈值 {th.min_hit_rate:.0%}")

    confirmations = ["预测区间"]
    if volume_ratio is not None and float(volume_ratio) >= th.volume_ratio:
        confirmations.append(f"量比≥{th.volume_ratio:g}")
    if ledger_hit_rate is not None:
        confirmations.append(f"命中率{float(ledger_hit_rate):.0%}")
    has_volume = f"量比≥{th.volume_ratio:g}" in confirmations

    if p < low * (1 - max(0.0, th.breakdown_pct) / 100.0):
        return {
            "action": "breakdown",
            "label": "跌破预测下限",
            "reason": f"现价 {p:.2f} 跌破预测最低 {low:.2f}，跟随计划应观望或离场",
            "confirmed_by": confirmations + ["破位"],
        }

    # 区间内边界：既尊重绝对容差，又限制在区间宽度的 25% 以内，
    # 避免预测区间很窄时「买点区/卖出区」互相吞并（2026-10-14 修正）。
    buffer = max(0.0, th.zone_buffer_pct) / 100.0
    span = high - low
    buy_ceiling = min(low * (1 + buffer), low + span * 0.25)
    sell_floor = max(high * (1 - buffer), high - span * 0.25)
    if p <= buy_ceiling:
        if not has_volume:
            return _none(f"贴近预测最低但量比不足（需≥{th.volume_ratio:g}）", confirmations)
        return {
            "action": "buy_zone",
            "label": "买点临近",
            "reason": f"现价 {p:.2f} 贴近预测最低 {low:.2f}，量能确认，可跟随买入区间",
            "confirmed_by": confirmations,
        }

    if p >= sell_floor:
        if not has_volume:
            return _none(f"贴近预测最高但量比不足（需≥{th.volume_ratio:g}）", confirmations)
        return {
            "action": "sell_zone",
            "label": "卖出区间",
            "reason": f"现价 {p:.2f} 贴近预测最高 {high:.2f}，量能确认，可跟随卖出区间",
            "confirmed_by": confirmations,
        }

    return _none(f"现价 {p:.2f} 位于预测区间 {low:.2f}~{high:.2f} 中部，暂无跟随价值", confirmations)
