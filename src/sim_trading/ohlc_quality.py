# -*- coding: utf-8 -*-
"""模拟跟随交易的 OHLC 四价质量画像。

该模块只做纯计算，不访问数据库或行情服务。调用方把候选股的实际 OHLC、
预测高低位和风险字段传入，得到可展示、可冻结、可回测复现的质量结果。
"""
from __future__ import annotations

from typing import Any

MIN_CLOSE_LOCATION = 0.55
MIN_BODY_RATIO = 0.18
MAX_UPPER_WICK_RATIO = 0.48
MIN_QUALITY_SCORE = 50.0
MIN_PREDICTED_UPSIDE_PCT = 0.5


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round(value: float, digits: int = 4) -> float:
    return round(float(value) + 1e-9, digits)


def _gate(
    gate_id: str,
    label: str,
    passed: bool,
    value: str,
    threshold: str,
) -> dict[str, Any]:
    return {
        "id": gate_id,
        "label": label,
        "passed": bool(passed),
        "value": value,
        "threshold": threshold,
    }


def analyze_ohlc(
    candidate: dict[str, Any],
    *,
    buy_tolerance_pct: float = 0.5,
    sell_tolerance_pct: float = 2.0,
    strict: bool = False,
) -> dict[str, Any]:
    """计算四价形态、质量分和交易可执行性。

    ``available=False`` 表示数据源没有提供完整实际 OHLC。为兼容历史快照，
    这种情况沿用旧规则执行，但前端会明确标注“四价数据不足”。

    ``strict=True`` 仅供旧调用方显式开启形态强校验；跟随清单默认只把
    结构异常、长上影、预测收盘空间不足视为不可执行，其余形态项用于计分和排序。
    """
    open_price = _num(candidate.get("open"))
    high_price = _num(candidate.get("high"))
    low_price = _num(candidate.get("low"))
    close_price = _num(candidate.get("close"))
    prev_close = _num(
        candidate.get("prev_close")
        or candidate.get("pre_close")
        or candidate.get("last_close")
    )
    pred_low = _num(candidate.get("pred_low"))
    pred_high = _num(candidate.get("pred_high"))
    pred_base_close = _num(
        candidate.get("pred_close")
        or candidate.get("pred_base_close")
        or candidate.get("base_close")
    )

    structure_valid = bool(
        open_price > 0
        and high_price > 0
        and low_price > 0
        and close_price > 0
        and low_price <= min(open_price, close_price)
        and high_price >= max(open_price, close_price)
        and high_price >= low_price
    )
    if not structure_valid:
        return {
            "available": False,
            "structure_valid": False,
            "quality_score": None,
            "quality_grade": "--",
            "quality_tags": ["四价数据不足"],
            "quality_gates": [],
            "execution_eligible": False,
            "execution_reason": "实际 OHLC 不完整，禁止生成新开仓计划",
            "anchor_field": "close",
            "anchor_price": close_price or pred_low,
            "entry_band_low": round(pred_low * (1 - max(0.0, buy_tolerance_pct) / 200.0), 2)
            if pred_low > 0
            else None,
            "entry_band_high": round(pred_low * (1 + max(0.0, buy_tolerance_pct) / 100.0), 2)
            if pred_low > 0
            else None,
            "buy_tolerance_pct": max(0.0, buy_tolerance_pct),
            "sell_tolerance_pct": max(0.0, sell_tolerance_pct),
            "ohlc": {},
            "features": {},
        }

    body_pct = (close_price - open_price) / open_price * 100.0
    price_range = max(high_price - low_price, 1e-8)
    range_pct = price_range / low_price * 100.0
    body_ratio = abs(close_price - open_price) / price_range
    close_location = (close_price - low_price) / price_range
    upper_wick_ratio = max(0.0, high_price - max(open_price, close_price)) / price_range
    lower_wick_ratio = max(0.0, min(open_price, close_price) - low_price) / price_range
    gap_pct = (
        (open_price - prev_close) / prev_close * 100.0
        if prev_close > 0
        else 0.0
    )
    predicted_upside_pct = (
        (pred_high / close_price - 1.0) * 100.0
        if pred_high > 0 and close_price > 0
        else 0.0
    )
    predicted_close_upside_pct = (
        (pred_base_close / close_price - 1.0) * 100.0
        if pred_base_close > 0 and close_price > 0
        else None
    )
    predicted_downside_pct = (
        (close_price / pred_low - 1.0) * 100.0
        if pred_low > 0 and close_price > 0
        else 0.0
    )
    amplitude_pct = _num(candidate.get("amplitude_pct"), range_pct)
    turnover_rate = _num(candidate.get("turnover_rate"))
    amount_yi = _num(candidate.get("amount_yi"))

    close_strength = _clamp((close_location - 0.40) / 0.60, 0.0, 1.0)
    body_strength = _clamp(body_ratio / 0.62, 0.0, 1.0)
    shadow_quality = 1.0 - _clamp(upper_wick_ratio / 0.62, 0.0, 1.0)
    range_quality = 1.0 - _clamp(abs(amplitude_pct - 4.5) / 5.5, 0.0, 1.0)
    gap_quality = 1.0 - _clamp(abs(gap_pct) / 3.2, 0.0, 1.0)
    upside_quality = _clamp((predicted_close_upside_pct or 0.0) / 3.0, 0.0, 1.0)
    liquidity_quality = _clamp(amount_yi / 20.0, 0.0, 1.0)
    turnover_quality = 1.0 - _clamp(max(0.0, turnover_rate - 8.0) / 12.0, 0.0, 1.0)

    score = (
        close_strength * 24
        + body_strength * 18
        + shadow_quality * 12
        + range_quality * 8
        + gap_quality * 7
        + upside_quality * 16
        + liquidity_quality * 8
        + turnover_quality * 7
    )
    score = _round(score, 1)
    if score >= 80:
        grade = "A"
    elif score >= 65:
        grade = "B"
    elif score >= 50:
        grade = "C"
    else:
        grade = "D"

    gates = [
        _gate(
            "structure",
            "四价结构",
            low_price <= min(open_price, close_price)
            and high_price >= max(open_price, close_price),
            f"O {open_price:.2f} / H {high_price:.2f} / L {low_price:.2f} / C {close_price:.2f}",
            "L ≤ O,C ≤ H",
        ),
        _gate(
            "bullish_body",
            "阳线实体",
            close_price > open_price,
            f"C {close_price:.2f} / O {open_price:.2f}",
            "C > O",
        ),
        _gate(
            "close_location",
            "收盘位置",
            close_location >= MIN_CLOSE_LOCATION,
            f"{close_location:.2f}",
            f"≥ {MIN_CLOSE_LOCATION:.2f}",
        ),
        _gate(
            "body_ratio",
            "实体占比",
            body_ratio >= MIN_BODY_RATIO,
            f"{body_ratio:.2f}",
            f"≥ {MIN_BODY_RATIO:.2f}",
        ),
        _gate(
            "upper_wick",
            "上影压力",
            upper_wick_ratio <= MAX_UPPER_WICK_RATIO,
            f"{upper_wick_ratio:.2f}",
            f"≤ {MAX_UPPER_WICK_RATIO:.2f}",
        ),
        _gate(
            "predicted_space",
            "收盘空间",
            predicted_close_upside_pct is not None
            and predicted_close_upside_pct >= MIN_PREDICTED_UPSIDE_PCT,
            (
                f"{predicted_close_upside_pct:.2f}%"
                if predicted_close_upside_pct is not None
                else "--"
            ),
            f"≥ {MIN_PREDICTED_UPSIDE_PCT:.1f}%",
        ),
        _gate(
            "quality_score",
            "质量分",
            score >= MIN_QUALITY_SCORE,
            f"{score:.1f}",
            f"≥ {MIN_QUALITY_SCORE:.0f}",
        ),
    ]
    hard_gate_ids = {"structure", "upper_wick", "predicted_space"}
    if strict:
        hard_gate_ids.update(
            {"bullish_body", "close_location", "body_ratio", "quality_score"}
        )
    failed_hard = next(
        (
            item
            for item in gates
            if item["id"] in hard_gate_ids and not item["passed"]
        ),
        None,
    )
    failed = next((item for item in gates if not item["passed"]), None)
    execution_eligible = failed_hard is None

    if (
        body_ratio <= 0.34
        and lower_wick_ratio >= 0.18
        and close_location < 0.78
    ):
        anchor_field = "open"
        anchor_reason = "下影承接，回踩开盘价"
    elif gap_pct <= -0.5 and body_ratio >= 0.28:
        anchor_field = "open"
        anchor_reason = "低开高走，回踩开盘价"
    else:
        anchor_field = "close"
        anchor_reason = "强收盘锚定"
    anchor_price = open_price if anchor_field == "open" else close_price

    tags = []
    if close_location >= 0.75:
        tags.append("收于上沿")
    if body_ratio >= 0.45:
        tags.append("实体主导")
    if upper_wick_ratio <= 0.22:
        tags.append("上影轻")
    if gap_pct <= -0.5 and close_price > open_price:
        tags.append("低开高走")
    if lower_wick_ratio >= 0.22:
        tags.append("下影承接")
    if amount_yi >= 10:
        tags.append("成交活跃")

    entry_band_low = (
        round(pred_low * (1.0 - max(0.0, buy_tolerance_pct) / 200.0), 2)
        if pred_low > 0
        else None
    )
    entry_band_high = (
        round(pred_low * (1.0 + max(0.0, buy_tolerance_pct) / 100.0), 2)
        if pred_low > 0
        else None
    )

    return {
        "available": True,
        "structure_valid": True,
        "quality_score": score,
        "quality_grade": grade,
        "quality_tags": tags,
        "quality_gates": gates,
        "execution_eligible": execution_eligible,
        "execution_reason": (
            None
            if execution_eligible
            else f"{(failed_hard or failed)['label']}未通过"
            if (failed_hard or failed)
            else None
        ),
        "anchor_field": anchor_field,
        "anchor_label": "开盘价" if anchor_field == "open" else "收盘价",
        "anchor_price": round(anchor_price, 2),
        "anchor_reason": anchor_reason,
        "entry_band_low": entry_band_low,
        "entry_band_high": entry_band_high,
        "buy_tolerance_pct": round(max(0.0, buy_tolerance_pct), 3),
        "sell_tolerance_pct": round(max(0.0, sell_tolerance_pct), 3),
        "ohlc": {
            "open": round(open_price, 2),
            "high": round(high_price, 2),
            "low": round(low_price, 2),
            "close": round(close_price, 2),
            "prev_close": round(prev_close, 2) if prev_close > 0 else None,
        },
        "features": {
            "body_pct": _round(body_pct),
            "range_pct": _round(range_pct),
            "body_ratio": _round(body_ratio),
            "close_location": _round(close_location),
            "upper_wick_ratio": _round(upper_wick_ratio),
            "lower_wick_ratio": _round(lower_wick_ratio),
            "gap_pct": _round(gap_pct),
            "predicted_upside_pct": _round(predicted_upside_pct),
            "predicted_close_upside_pct": (
                _round(predicted_close_upside_pct)
                if predicted_close_upside_pct is not None
                else None
            ),
            "predicted_downside_pct": _round(predicted_downside_pct),
            "amplitude_pct": _round(amplitude_pct),
            "turnover_rate": _round(turnover_rate),
        },
    }
