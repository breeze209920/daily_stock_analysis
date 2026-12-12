# -*- coding: utf-8 -*-
"""OHLC 四价预测校准与偏差校验（推理中枢统一输出标准）。

本模块只做**纯计算**，不取数、不落库，便于单测与复用：

1. ``build_ohlc_forecast``：把「智能体推理研判结果」（评分 / 动作 / 周线趋势）
   与最近日线 OHLC 融合，产出下一交易日的开、高、低、收四价；
2. ``validate_ohlc``：硬约束校验（高 ≥ max(开,收)、低 ≤ min(开,收)、价格为正、
   不越过涨跌停）；
3. ``verify_forecast``：预测四价 vs 真实四价的逐字段偏差、方向命中与定级；
4. ``summarize_deviation``：多期偏差汇总（MAPE / 命中率 / 方向 / 定级分布）。

所有对外字段沿用大屏 OHLC 契约：``date`` + ``open/high/low/close/volume``。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Mapping, Optional

SCHEMA_VERSION = 1

# 偏差定级阈值（%）：与台账「精准 / 标准 / 偏离 / 错误」口径保持同级
GRADE_EXACT_PCT = 1.0
GRADE_NORMAL_PCT = 2.5
GRADE_DEVIATED_PCT = 5.0

# 单日振幅下限（%）：低波动标的也必须有可验证的预测区间
_MIN_ATR_PCT = 0.35
# 推理倾向的最大偏移（%）：避免单一评分把四价推到不合理的极端
_MAX_TILT_PCT = 2.4
# 开盘缺口相对 ATR 的上限
_MAX_GAP_ATR = 0.45
# 大盘指数在「波动 / 动量」上的锚定权重：个股自有的日线结构仍是主体，指数只做核心校准，
# 避免个股噪声把区间宽度推到与大盘完全脱钩的水平。
MARKET_ANCHOR_WEIGHT = 0.35

_ACTION_TILT = {
    "strong_buy": 0.9,
    "buy": 0.5,
    "watch": -0.2,
    "hold": 0.0,
    "reduce": -0.5,
    "sell": -0.9,
    "strong_sell": -1.2,
}

_WEEKLY_TILT = {"up": 0.5, "down": -0.5, "flat": 0.0}


def _num(value: Any) -> Optional[float]:
    """宽松数值解析：None / 空串 / NaN / 非数一律返回 None（不伪造价格）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _field(bar: Any, key: str) -> Optional[float]:
    if isinstance(bar, Mapping):
        return _num(bar.get(key))
    return _num(getattr(bar, key, None))


def _normalize_bars(bars: Optional[Iterable[Any]]) -> List[Dict[str, float]]:
    """抽取有效的 OHLC 四价行；缺任一价格直接丢弃。"""
    normalized: List[Dict[str, float]] = []
    for bar in bars or []:
        open_ = _field(bar, "open")
        high = _field(bar, "high")
        low = _field(bar, "low")
        close = _field(bar, "close")
        if None in (open_, high, low, close) or close <= 0:
            continue
        normalized.append({"open": open_, "high": high, "low": low, "close": close})
    return normalized


def price_limit_pct_for(code: str) -> float:
    """按代码前缀推断涨跌停幅度：创业板/科创板 20%，北交所 30%，其余 10%。"""
    bare = str(code or "").strip().upper()
    for prefix in ("SH", "SZ", "BJ", "."):
        if bare.startswith(prefix):
            bare = bare[len(prefix):]
    bare = bare.split(".")[0]
    if bare.startswith(("300", "301", "688", "689")):
        return 20.0
    if bare.startswith(("4", "8")):
        return 30.0
    return 10.0


def _true_range_pct(bars: List[Dict[str, float]], window: int = 20) -> float:
    """近 N 日平均真实波幅（相对前收，%）。"""
    if not bars:
        return _MIN_ATR_PCT
    sample = bars[-window:]
    ranges: List[float] = []
    for index, bar in enumerate(sample):
        prev_close = sample[index - 1]["close"] if index > 0 else bar["close"]
        if prev_close <= 0:
            continue
        high_low = bar["high"] - bar["low"]
        high_prev = abs(bar["high"] - prev_close)
        low_prev = abs(bar["low"] - prev_close)
        ranges.append(max(high_low, high_prev, low_prev) / prev_close * 100)
    if not ranges:
        return _MIN_ATR_PCT
    return max(_MIN_ATR_PCT, min(12.0, sum(ranges) / len(ranges)))


def _momentum_pct(bars: List[Dict[str, float]], days: int = 5) -> float:
    """近 N 日动量（%），不足 N 根时退化为可用区间。"""
    if len(bars) < 2:
        return 0.0
    window = min(days, len(bars) - 1)
    base = bars[-1 - window]["close"]
    if base <= 0:
        return 0.0
    return max(-8.0, min(8.0, (bars[-1]["close"] / base - 1) * 100))


def _reasoning_tilt(reasoning: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """把推理研判结果折算成百分比倾向（评分 0-100，50 为中性）。"""
    data = reasoning or {}
    score = _num(data.get("score"))
    score = 50.0 if score is None else max(0.0, min(100.0, score))
    action = str(data.get("action") or data.get("bias") or "").strip().lower()
    weekly = data.get("weekly_trend")
    if weekly is None and isinstance(data.get("weekly"), Mapping):
        weekly = data["weekly"].get("trend")
    weekly = str(weekly or "flat").strip().lower()

    score_tilt = (score - 50.0) / 50.0 * _MAX_TILT_PCT
    action_tilt = _ACTION_TILT.get(action, 0.0)
    weekly_tilt = _WEEKLY_TILT.get(weekly, 0.0)
    total = max(-4.0, min(4.0, score_tilt + action_tilt + weekly_tilt))
    return {
        "score": round(score, 2),
        "action": action or None,
        "weekly_trend": weekly,
        "score_tilt_pct": round(score_tilt, 3),
        "action_tilt_pct": round(action_tilt, 3),
        "weekly_tilt_pct": round(weekly_tilt, 3),
        "total_tilt_pct": round(total, 3),
    }


def _round_price(value: float) -> float:
    return round(max(0.01, float(value)), 2)


def validate_ohlc(ohlc: Mapping[str, Any], price_limit_pct: float = 10.0) -> List[str]:
    """返回违反 OHLC 契约的问题列表；空列表表示合法。"""
    issues: List[str] = []
    values = {key: _num(ohlc.get(key)) for key in ("open", "high", "low", "close")}
    if any(value is None for value in values.values()):
        return ["缺少开高低收四价"]
    open_, high, low, close = (float(values[key]) for key in ("open", "high", "low", "close"))
    if min(open_, high, low, close) <= 0:
        issues.append("价格必须为正")
    if high < max(open_, close) - 1e-9:
        issues.append("最高价低于开盘/收盘")
    if low > min(open_, close) + 1e-9:
        issues.append("最低价高于开盘/收盘")
    if high < low - 1e-9:
        issues.append("最高价低于最低价")
    anchor = _num(ohlc.get("prev_close"))
    if anchor and anchor > 0 and price_limit_pct > 0:
        upper = anchor * (1 + price_limit_pct / 100.0)
        lower = anchor * (1 - price_limit_pct / 100.0)
        if max(open_, high, low, close) > upper + 1e-6 or min(open_, high, low, close) < lower - 1e-6:
            issues.append("价格越过涨跌停区间")
    return issues


def build_ohlc_forecast(
    bars: Optional[Iterable[Any]],
    reasoning: Optional[Mapping[str, Any]] = None,
    *,
    code: str = "",
    price_limit_pct: Optional[float] = None,
    target: str = "next_session",
    market_bars: Optional[Iterable[Any]] = None,
    market_code: str = "",
    reference_change_pct: Optional[float] = None,
    reference_weight: float = 0.0,
) -> Dict[str, Any]:
    """生成下一交易日 OHLC 四价预测。

    Args:
        bars: 最近日线序列（至少 2 根，建议 20+ 根），字段 open/high/low/close。
        reasoning: 智能体研判结果，支持 ``score`` / ``action`` / ``weekly_trend``。
        code: 标的代码，用于推断涨跌停幅度。
        price_limit_pct: 显式覆盖涨跌停幅度（%）。
        target: 目标交易日标签。
        market_bars: 大盘指数日线（如上证指数），作为个股波动 / 动量的核心锚；
            缺省或不足 2 根时完全按个股自身口径计算，行为与未接入时一致。
        market_code: 大盘指数代码，仅用于回执里的来源标注。
        reference_change_pct: 外部模型（如 Kronos 台账）对同一目标日的收盘涨跌幅参考（%）。
        reference_weight: 模型参考在收盘漂移中的混合权重（0~0.6）；为 0 或参考缺失时
            完全走「动量 + 推理倾向」原口径，行为与未接入时一致。

    Returns:
        含四价、涨跌幅、区间、置信度、推理倾向与输入指标的字典；
        数据不足时返回 ``available=False``，不抛错、不伪造。
    """
    bar_list = list(bars or [])
    normalized = _normalize_bars(bar_list)
    as_of = _bar_date(bar_list)
    if len(normalized) < 2:
        return {
            "schema_version": SCHEMA_VERSION,
            "available": False,
            "code": code,
            "target": target,
            "reason": "日线不足 2 根，无法生成四价预测",
        }

    limit_pct = float(price_limit_pct) if price_limit_pct is not None else price_limit_pct_for(code)
    last = normalized[-1]
    prev_close = last["close"]
    if prev_close <= 0:
        return {
            "schema_version": SCHEMA_VERSION,
            "available": False,
            "code": code,
            "target": target,
            "reason": "最新收盘价无效",
        }

    atr_pct = _true_range_pct(normalized)
    momentum = _momentum_pct(normalized)
    tilt = _reasoning_tilt(reasoning)

    # 大盘指数 OHLC 是个股 OHLC 的核心锚：把指数自身的振幅与动量按固定权重混入，
    # 再走同一套「推理倾向 + 涨跌停 + 四价自洽」口径。指数缺数据时不改任何数值。
    market_info: Dict[str, Any] = {"available": False, "code": market_code or None}
    market_source = list(market_bars or [])
    market_normalized = _normalize_bars(market_source)
    if len(market_normalized) >= 2:
        market_atr_pct = _true_range_pct(market_normalized)
        market_momentum = _momentum_pct(market_normalized)
        market_prev_close = market_normalized[-2]["close"]
        market_change_pct = (
            (market_normalized[-1]["close"] / market_prev_close - 1) * 100
            if market_prev_close > 0 else 0.0
        )
        weight = MARKET_ANCHOR_WEIGHT
        atr_pct = (1 - weight) * atr_pct + weight * market_atr_pct
        momentum = (1 - weight) * momentum + weight * market_momentum
        market_info = {
            "available": True,
            "code": market_code or None,
            "as_of": _bar_date(market_source) or None,
            "change_pct": round(market_change_pct, 3),
            "momentum_pct": round(market_momentum, 3),
            "atr_pct": round(market_atr_pct, 3),
            "weight": weight,
        }

    raw_drift = 0.35 * momentum + 0.65 * tilt["total_tilt_pct"]
    # 模型参考通道：Kronos 等外部模型的收盘涨跌幅按固定权重与集成漂移混合，
    # 让「多单元集成」与「时序模型」互相校准，而不是各说各话。
    weight = max(0.0, min(0.6, float(reference_weight or 0.0)))
    reference_pct = _num(reference_change_pct)
    reference_info: Dict[str, Any] = {"applied": False, "weight": round(weight, 4)}
    if reference_pct is not None and weight > 0:
        bounded_reference = max(-0.6 * limit_pct, min(0.6 * limit_pct, reference_pct))
        raw_drift = (1 - weight) * raw_drift + weight * bounded_reference
        reference_info = {
            "applied": True,
            "weight": round(weight, 4),
            "change_pct": round(reference_pct, 4),
            "bounded_change_pct": round(bounded_reference, 4),
        }
    drift_pct = max(-0.6 * limit_pct, min(0.6 * limit_pct, raw_drift))

    last_body_pct = (last["close"] - last["open"]) / max(last["open"], 0.01) * 100
    gap_pct = min(
        _MAX_GAP_ATR * atr_pct,
        max(-_MAX_GAP_ATR * atr_pct, drift_pct * 0.3 + last_body_pct * 0.2),
    )

    open_ = prev_close * (1 + gap_pct / 100.0)
    close = prev_close * (1 + drift_pct / 100.0)
    wick_pct = max(0.18 * atr_pct, 0.35 * abs(drift_pct))
    high = max(open_, close) * (1 + wick_pct / 100.0)
    low = min(open_, close) * (1 - wick_pct / 100.0)

    # 涨跌停硬约束 + 两位小数后重新保持四价顺序
    upper = prev_close * (1 + limit_pct / 100.0)
    lower = prev_close * (1 - limit_pct / 100.0)
    open_ = min(upper, max(lower, open_))
    close = min(upper, max(lower, close))
    high = min(upper, max(lower, high))
    low = min(upper, max(lower, low))

    forecast = {
        "open": _round_price(open_),
        "high": _round_price(high),
        "low": _round_price(low),
        "close": _round_price(close),
    }
    forecast["high"] = max(forecast["high"], forecast["open"], forecast["close"])
    forecast["low"] = min(forecast["low"], forecast["open"], forecast["close"])

    # 置信度：动量与推理同向 → 高；一方中性 → 中；明显背离 → 低
    agreement = _agreement(momentum, tilt["total_tilt_pct"])
    confidence_score = round(max(0.15, min(0.95, 0.45 + 0.35 * agreement - 0.01 * atr_pct)), 3)
    if confidence_score >= 0.68:
        confidence_level = "高"
    elif confidence_score >= 0.45:
        confidence_level = "中"
    else:
        confidence_level = "低"

    change_pct = (forecast["close"] / prev_close - 1) * 100
    range_pct = (forecast["high"] - forecast["low"]) / prev_close * 100

    result = {
        "schema_version": SCHEMA_VERSION,
        "available": True,
        "code": code,
        "target": target,
        "as_of": as_of or None,
        "prev_close": _round_price(prev_close),
        "open": forecast["open"],
        "high": forecast["high"],
        "low": forecast["low"],
        "close": forecast["close"],
        "change_pct": round(change_pct, 3),
        "range_pct": round(range_pct, 3),
        "limit_pct": round(limit_pct, 2),
        "band": {
            "low": _round_price(lower),
            "high": _round_price(upper),
        },
        "confidence": {
            "level": confidence_level,
            "score": confidence_score,
        },
        "method": "reasoning-ohlc-calibration-v1",
        "reasoning": tilt,
        "market": market_info,
        "model_reference": reference_info,
        "inputs": {
            "atr_pct": round(atr_pct, 3),
            "momentum_pct": round(momentum, 3),
            "drift_pct": round(drift_pct, 3),
            "gap_pct": round(gap_pct, 3),
            "wick_pct": round(wick_pct, 3),
        },
    }
    issues = validate_ohlc({**result, "prev_close": prev_close}, price_limit_pct=limit_pct)
    result["valid"] = not issues
    result["issues"] = issues
    return result


def _bar_date(bars: Optional[Iterable[Any]]) -> str:
    """取最后一根的交易日（宽松解析 date/trade_date/timestamp）。"""
    if not bars:
        return ""
    last = list(bars)[-1]
    if isinstance(last, Mapping):
        value = last.get("date") or last.get("trade_date") or last.get("timestamp")
    else:
        value = getattr(last, "date", None)
    return str(value or "")[:10]


def _agreement(momentum_pct: float, tilt_pct: float) -> float:
    """动量与推理倾向的一致性（0-1）：同向且幅度清晰 → 接近 1。"""
    if abs(momentum_pct) < 0.05 or abs(tilt_pct) < 0.05:
        return 0.35
    return 1.0 if (momentum_pct > 0) == (tilt_pct > 0) else 0.0


def verify_forecast(
    forecast: Optional[Mapping[str, Any]],
    actual: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """预测四价 vs 真实四价：逐字段偏离、方向命中与定级。"""
    if not forecast or not actual:
        return {"available": False, "reason": "缺少预测或真实四价"}
    rows: Dict[str, Dict[str, float]] = {}
    values: Dict[str, float] = {}
    for key in ("open", "high", "low", "close"):
        predicted = _num(forecast.get(key))
        real = _num(actual.get(key))
        if predicted is None or real is None or real <= 0:
            return {"available": False, "reason": f"缺少 {key} 价格"}
        deviation = (predicted - real) / real * 100
        rows[key] = {
            "pred": round(predicted, 2),
            "actual": round(real, 2),
            "dev_pct": round(deviation, 3),
            "abs_dev_pct": round(abs(deviation), 3),
        }
        values[key] = abs(deviation)

    max_field = max(values, key=values.get)
    max_dev = values[max_field]
    prev_close = _num(forecast.get("prev_close"))
    direction_ok: Optional[bool] = None
    if prev_close and prev_close > 0:
        predicted_dir = (float(rows["close"]["pred"]) / prev_close - 1) > 0
        actual_dir = (float(rows["close"]["actual"]) / prev_close - 1) > 0
        if abs(float(rows["close"]["actual"]) / prev_close - 1) * 100 >= 0.2:
            direction_ok = predicted_dir == actual_dir

    grade = _grade(max_dev, direction_ok)
    return {
        "available": True,
        "fields": rows,
        "max_dev_field": max_field,
        "max_dev_pct": round(max_dev, 3),
        "grade": grade,
        "direction_ok": direction_ok,
    }


def _grade(max_dev_pct: float, direction_ok: Optional[bool]) -> str:
    if direction_ok is False and max_dev_pct >= GRADE_NORMAL_PCT:
        return "错误"
    if max_dev_pct <= GRADE_EXACT_PCT:
        return "精准"
    if max_dev_pct <= GRADE_NORMAL_PCT:
        return "标准"
    if max_dev_pct <= GRADE_DEVIATED_PCT:
        return "偏离"
    return "错误"


def summarize_deviation(results: Optional[Iterable[Mapping[str, Any]]]) -> Dict[str, Any]:
    """多期校验结果汇总：MAPE、四价命中率、方向命中率与定级分布。"""
    rows = [row for row in (results or []) if row.get("available")]
    if not rows:
        return {
            "schema_version": SCHEMA_VERSION,
            "verified": 0,
            "grades": {},
            "fields": {},
            "direction_hit_rate_pct": None,
            "mape_mean_pct": None,
        }

    grades: Dict[str, int] = {}
    field_hits: Dict[str, List[float]] = {key: [] for key in ("open", "high", "low", "close")}
    close_ape: List[float] = []
    direction_pool: List[bool] = []
    for row in rows:
        grades[row["grade"]] = grades.get(row["grade"], 0) + 1
        for key, field in row["fields"].items():
            field_hits[key].append(float(field["abs_dev_pct"]))
        close_ape.append(float(row["fields"]["close"]["abs_dev_pct"]))
        if row.get("direction_ok") is not None:
            direction_pool.append(bool(row["direction_ok"]))

    fields = {}
    for key, values in field_hits.items():
        fields[key] = {
            "mape_pct": round(sum(values) / len(values), 3) if values else None,
            "hit_1pct_rate": round(sum(1 for item in values if item <= 1.0) / len(values) * 100, 2)
            if values else None,
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "verified": len(rows),
        "grades": grades,
        "grade_thresholds_pct": {
            "精准": GRADE_EXACT_PCT,
            "标准": GRADE_NORMAL_PCT,
            "偏离": GRADE_DEVIATED_PCT,
            "错误": f">{GRADE_DEVIATED_PCT} 或方向反转",
        },
        "fields": fields,
        "mape_mean_pct": round(sum(close_ape) / len(close_ape), 3) if close_ape else None,
        "direction_hit_rate_pct": round(sum(direction_pool) / len(direction_pool) * 100, 2)
        if direction_pool else None,
    }
