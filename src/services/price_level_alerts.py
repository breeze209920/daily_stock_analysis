# -*- coding: utf-8 -*-
"""个股关键价位提醒：低位/高位区间与关键位接近度（实时价口径）。

覆盖三类用户可配置的异动提醒
    1. ``mode="low_zone"``    价格进入预设低位区间 ``[low, high]``（低位吸筹提示）
    2. ``mode="high_zone"``   价格进入预设高位区间 ``[low, high]``（高位兑现提示）
    3. ``mode="near_level"``  价格接近关键位 ``level``（``level_kind``: support / resistance，
       容差 ``tolerance_pct``），支撑看回踩到支撑附近、压力看逼近压力位

设计要点
    - **及时**：与 ``price_cross`` 同一取数口径 —— 后台 worker 用**实时行情**评测，
      不用日线收盘价，盘中价格进入区间/逼近关键位即刻触发；
    - **醒目且信息完整**：触发文案自带「信号类型 + 参考价位 + 趋势说明」，
      前端弹窗直接展示，不需要再解析文本拼装；
    - **不重复打扰**：条件成立期间由既有 worker 指纹与 DB 冷却策略抑制重复推送
      （见 ``alert_worker`` 的 cooldown/fingerprint），本模块只负责判定与文案；
    - 参数在保存时统一归一化（区间上下沿自动排序、容差范围、关键位类型枚举），
      运行时不接受非法参数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

#: 本模块负责的规则类型（AlertService 会并入 SYMBOL_ALERT_TYPES）
PRICE_LEVEL_ALERT_TYPES = frozenset({"price_level", "follow_value"})

MODES = ("low_zone", "high_zone", "near_level")
LEVEL_KINDS = ("support", "resistance")
MODE_LABELS = {"low_zone": "低位区间", "high_zone": "高位区间", "near_level": "关键位"}
MIN_TOLERANCE_PCT = 0.05
MAX_TOLERANCE_PCT = 10.0
DEFAULT_TOLERANCE_PCT = 0.5


@dataclass
class PriceLevelAlert:
    """一次「关键价位」评测所需的全部参数。"""

    stock_code: str
    mode: str
    low: Optional[float] = None
    high: Optional[float] = None
    level: Optional[float] = None
    level_kind: str = "support"
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PriceLevelEvaluation:
    """评测结果：状态 + 观察值 + 参考价位 + 可读文案（signal_label / reason / trend）。"""

    status: str
    observed_value: Optional[float]
    threshold: Optional[float]
    message: str
    signal_label: str = ""
    reference: str = ""
    trend: str = ""


def _as_positive_float(value: Any, field_name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid {field_name}: {value}") from exc
    if number <= 0:
        raise ValueError(f"{field_name} must be > 0")
    return number


def normalize_price_level_parameters(alert_type: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
    """归一化参数；非法配置在保存规则时就拒绝，避免运行期静默失效。"""
    if alert_type not in PRICE_LEVEL_ALERT_TYPES:
        raise ValueError(f"unsupported alert_type: {alert_type}")
    if not isinstance(parameters, dict):
        raise ValueError("parameters must be an object")

    mode = str(parameters.get("mode") or "").strip().lower()
    if mode not in MODES:
        raise ValueError(f"invalid mode: {mode or '(empty)'} (expected one of {', '.join(MODES)})")

    if mode in {"low_zone", "high_zone"}:
        first = _as_positive_float(parameters.get("low"), "low")
        second = _as_positive_float(parameters.get("high"), "high")
        low, high = (first, second) if first <= second else (second, first)
        return {"mode": mode, "low": round(low, 4), "high": round(high, 4)}

    level = _as_positive_float(parameters.get("level"), "level")
    level_kind = str(parameters.get("level_kind") or "support").strip().lower()
    if level_kind not in LEVEL_KINDS:
        raise ValueError(f"invalid level_kind: {level_kind} (expected support / resistance)")
    raw_tolerance = parameters.get("tolerance_pct", DEFAULT_TOLERANCE_PCT)
    tolerance = _as_positive_float(raw_tolerance, "tolerance_pct")
    if not (MIN_TOLERANCE_PCT <= tolerance <= MAX_TOLERANCE_PCT):
        raise ValueError(
            f"tolerance_pct must be between {MIN_TOLERANCE_PCT} and {MAX_TOLERANCE_PCT}"
        )
    return {
        "mode": mode,
        "level": round(level, 4),
        "level_kind": level_kind,
        "tolerance_pct": round(tolerance, 3),
    }


def threshold_for_price_level(params: Dict[str, Any]) -> Optional[float]:
    """触发阈值（写入台账的 threshold 列，便于事后核对触发线）。"""
    mode = str(params.get("mode") or "")
    if mode == "low_zone":
        return params.get("high")
    if mode == "high_zone":
        return params.get("low")
    if mode == "near_level":
        return params.get("level")
    return None


def _trend_note(
    *,
    price: float,
    prev_close: Optional[float],
    day_high: Optional[float],
    day_low: Optional[float],
) -> str:
    """一句话趋势说明：涨跌幅 + 今日区间分位，数据缺失时如实说明。"""
    parts = []
    if prev_close and prev_close > 0:
        parts.append(f"较昨收 {(price / prev_close - 1) * 100:+.2f}%")
    if day_high and day_low and day_high > day_low:
        position = (price - day_low) / (day_high - day_low) * 100.0
        parts.append(f"位于今日 {day_low:.2f}~{day_high:.2f} 区间的 {position:.0f}% 分位")
    return "；".join(parts) if parts else "缺少分时数据，请结合盘面自行判断"


def evaluate_price_level(
    rule: PriceLevelAlert,
    *,
    price: float,
    prev_close: Optional[float] = None,
    day_high: Optional[float] = None,
    day_low: Optional[float] = None,
    name: str = "",
) -> PriceLevelEvaluation:
    """用实时价判定是否命中；返回带信号类型 / 参考价位 / 趋势说明的结果。"""
    params = {
        "mode": rule.mode,
        "low": rule.low,
        "high": rule.high,
        "level": rule.level,
        "level_kind": rule.level_kind,
    }
    threshold = threshold_for_price_level(params)
    label = f"{name}（{rule.stock_code}）" if name else str(rule.stock_code)
    trend = _trend_note(price=price, prev_close=prev_close, day_high=day_high, day_low=day_low)

    mode = str(rule.mode or "")
    if mode in {"low_zone", "high_zone"}:
        low, high = float(rule.low or 0.0), float(rule.high or 0.0)
        if low <= 0 or high <= 0:
            return PriceLevelEvaluation("degraded", None, threshold, "规则缺少区间上下沿", trend=trend)
        reference = f"{low:.2f}~{high:.2f}"
        inside = low <= price <= high
        signal_label = MODE_LABELS[mode]
        message = (
            f"{label} 现价 {price:.2f} 元进入{signal_label} {reference}。{trend}"
            if inside
            else f"{label} 现价 {price:.2f} 元尚未进入{signal_label} {reference}。{trend}"
        )
        return PriceLevelEvaluation(
            status="triggered" if inside else "not_triggered",
            observed_value=price,
            threshold=threshold,
            message=message,
            signal_label=signal_label,
            reference=reference,
            trend=trend,
        )

    if mode == "near_level":
        level = float(rule.level or 0.0)
        if level <= 0:
            return PriceLevelEvaluation("degraded", None, threshold, "规则缺少关键位", trend=trend)
        tolerance = max(0.0, float(rule.tolerance_pct or DEFAULT_TOLERANCE_PCT)) / 100.0
        if rule.level_kind == "resistance":
            signal_label = "接近压力位"
            reference = f"压力位 {level:.2f}"
            near = level * (1 - tolerance) <= price <= level
        else:
            signal_label = "接近支撑位"
            reference = f"支撑位 {level:.2f}"
            near = level <= price <= level * (1 + tolerance)
        distance_pct = (price / level - 1) * 100.0 if level else 0.0
        message = (
            f"{label} 现价 {price:.2f} 元{signal_label}（{reference}，距关键位 {distance_pct:+.2f}%）。{trend}"
            if near
            else f"{label} 现价 {price:.2f} 元尚未{signal_label}（{reference}）。{trend}"
        )
        return PriceLevelEvaluation(
            status="triggered" if near else "not_triggered",
            observed_value=price,
            threshold=threshold,
            message=message,
            signal_label=signal_label,
            reference=reference,
            trend=trend,
        )

    return PriceLevelEvaluation("degraded", None, threshold, f"unsupported mode: {mode}", trend=trend)
