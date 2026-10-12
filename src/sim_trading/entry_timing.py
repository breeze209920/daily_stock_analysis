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

# 引擎次日预测价位（pred_low / pred_high）的加扣分档位，按现价在预测区间内的
# **相对位置** pos 划档（0=预测低位，1=预测高位），而不是各档各用一个相对阈值。
#
# 历史问题（2026-10-08 修正）：旧实现用 `现价 <= 低×1.08` 与 `现价 >= 高×0.90`
# 两个独立 if。次日预测振幅通常只有 2%~6%，于是 `低×1.08 >= 高×0.90` 在
# `高/低 <= 1.2` 时成立 —— 也就是说几乎对所有标的，同一现价会**同时**吃
# 「靠近预测低位 +6/+10」和「距预测高位较近 -5/-12」，两档互相抵消，信号被搅成
# 净 +1/-2/-6 这类无意义的差值。改成按 pos 的一把阶梯后，档位互斥，窄区间/宽区间
# 都成立：窄区间就是"贴近低点"的窗口更窄，语义不再随区间宽度漂移。
PRED_POS_NEAR_LOW = 0.20  # pos <= 0.20：贴近预测低位
PRED_POS_NEAR_LOW_WEAK = 0.35  # pos <= 0.35：靠近预测低位
PRED_POS_NEAR_HIGH_WEAK = 0.60  # pos >= 0.60：距预测高位较近
PRED_POS_NEAR_HIGH = 0.75  # pos >= 0.75：已接近预测高位（硬拦截，不进中段）
# 注：高位两档（0.60 / 0.75）是刻意的严格口径 —— 上四成给"距高位较近"提示、
# 顶 25% 直接拦。对比修正前的 `现价 >= 高×0.98`（换算成 pos 约 0.31~0.78，
# 视区间宽度而定，实测 10-08 会拦掉 46% 的候选），那是个随区间宽度乱飘的阈值。
# 0.75 单独放宽到 0.90 即"只拦极端"；0.60 与 0.75 之间即 -5 提示带。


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


def prediction_band_adjustment(
    current: float, pred_low: float, pred_high: float
) -> tuple[float, list[str], list[str]]:
    """按现价在预测次日区间里的相对位置返回 (加减分, 理由, 拦截)。

    档位互斥（一把阶梯），因此不会出现「既贴近低位又接近高位」的自我抵消；
    现价低于预测低位按 pos=0（最贴近低位）处理，高于预测高位按 pos=1（并拦截）。
    纯函数，供 `rank_candidate_timing`（选股排序）与 `evaluate_entry_timing`
    （实盘开仓闸门）共用，避免两处口径再次漂移。
    """
    reasons: list[str] = []
    blockers: list[str] = []
    if current <= 0 or pred_low <= 0 or pred_high < pred_low:
        return 0.0, reasons, blockers

    span = pred_high - pred_low
    if span <= 0:
        pos = 0.0 if current <= pred_low else 1.0
    else:
        pos = _clamp((current - pred_low) / span, 0.0, 1.0)

    if pos <= PRED_POS_NEAR_LOW:
        return 10.0, [f"贴近预测低位 {pred_low:.2f}"], blockers
    if pos <= PRED_POS_NEAR_LOW_WEAK:
        return 6.0, [f"靠近预测低位 {pred_low:.2f}"], blockers
    if pos >= PRED_POS_NEAR_HIGH:
        note = f"已接近预测高位 {pred_high:.2f}，不宜追高"
        return -12.0, [note], [note]
    if pos >= PRED_POS_NEAR_HIGH_WEAK:
        return -5.0, [f"距预测高位较近 {pred_high:.2f}，追涨空间有限"], blockers
    return 0.0, reasons, blockers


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

    # 引擎隔日预测参考（universe 选股时注入 row.pred_low / pred_high）：
    # 按现价在预测区间内的相对位置给分，档位互斥（口径见 prediction_band_adjustment）。
    # 此处仅加减分、不做硬性拦截；实盘闸门在同名函数调用时会额外拿到拦截项。
    pred_delta, pred_reasons, _pred_blockers = prediction_band_adjustment(
        _num(row.get("close"), 0.0), _num(row.get("pred_low"), 0.0), _num(row.get("pred_high"), 0.0)
    )
    if pred_delta:
        score += pred_delta
        reasons.extend(pred_reasons)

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
    market_context: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """返回是否允许买入及可解释评分。

    ``percentile`` 为实时价在当日高低区间的位置（0=最低，1=最高）。
    ``day_gain_pct`` 为实时涨幅；缺失时回退到日线末两根。
    ``market_context`` 可携带实时情绪与市场 regime；恐慌普跌或下行趋势时
    禁止新开仓，避免个股信号逆势覆盖系统级风险。
    """
    policy = entry_timing_policy(params)
    row = dict(candidate or {})
    technical = _technical_context(frame)

    # 起分来自 rank_candidate_timing，而它内部**已包含**同一套 pred_low/pred_high 加减分；
    # 所以这里先剥掉预测字段再起分，预测分只在本函数下方计一次。
    # 历史问题：不剥离会让同一预测信号被计两次（净权重 2×），开仓门禁的松紧与候选排序
    # 不一致 —— 例如 603979 曾被多出的那一次扣分从 92 分压到 80 分并拦下。
    # 回归护栏：scripts/smoke_next_day_sim.py 的 B1/B2（B2 断言 entry Δ == rank Δ）。
    seed_row = {k: v for k, v in row.items() if k not in ("pred_low", "pred_high")}
    ranked = rank_candidate_timing(seed_row) if seed_row else {"entry_score": 50.0, "entry_reasons": []}
    score = float(ranked["entry_score"])
    reasons = list(ranked.get("entry_reasons") or [])
    blockers: list[str] = []
    market_gate = _market_entry_gate(market_context)
    blockers.extend(market_gate["blockers"])
    # 情绪不可用是「没有门禁数据」，不是「市场恐慌」：只作说明，不拦截。
    # 放在最前面是为了不被下面 [:5] 的 reasons 截断。
    reasons = list(market_gate.get("notes") or []) + reasons

    current = _num(technical.get("current"), 0.0)
    ma5 = _num(technical.get("ma5"), current)
    ma10 = _num(technical.get("ma10"), current)
    ma20 = _num(technical.get("ma20"), current)
    rsi = _num(technical.get("rsi14"), 50.0)
    range_position = _num(technical.get("range_position_20d"), 0.5)

    # 引擎隔日预测低位/高位参考（auto_trader 注入 candidate.pred_low / pred_high）：
    # 现价贴近预测低位 → 低位吸筹加分；已接近预测高位 → 不追高（硬拦截）。
    # 档位互斥，口径与 rank_candidate_timing 共用同一函数，避免"排序一套、开仓另一套"。
    pred_delta, pred_reasons, pred_blockers = prediction_band_adjustment(
        current, _num(row.get("pred_low"), 0.0), _num(row.get("pred_high"), 0.0)
    )
    if pred_delta:
        score += pred_delta
    reasons.extend(pred_reasons)
    blockers.extend(pred_blockers)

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
        "market_gate": market_gate,
        "low_buy_price": low_buy_price,
        "high_buy_price": high_buy_price,
        "day_gain_pct": round(effective_day_gain, 3),
        "percentile": round(effective_percentile, 4) if effective_percentile is not None else None,
    }


def _market_entry_gate(
    market_context: Optional[Mapping[str, Any]],
) -> dict[str, Any]:
    """Normalize system-level conditions that must block new long entries."""
    context = dict(market_context or {})
    sentiment = dict(context.get("sentiment") or {})
    regime = dict(context.get("regime") or {})
    blockers: list[str] = []

    sentiment_level = str(sentiment.get("level") or "").strip().lower()
    if bool(sentiment.get("block")) or sentiment_level == "panic":
        blockers.append("市场情绪恐慌普跌，禁止新开仓")

    notes: list[str] = []
    if bool(sentiment.get("unavailable")) or sentiment_level == "unavailable":
        notes.append("市场情绪数据不可用，本轮未做情绪门禁")
    elif bool(sentiment.get("stale")):
        notes.append(
            f"沿用上一份市场情绪（{sentiment.get('label') or '未知'}，未按实时值门禁）"
        )

    regime_name = str(regime.get("regime") or "").strip().lower()
    gate_mode = str(context.get("market_gate_mode") or "").strip().lower()
    if regime_name == "trend_down":
        blockers.append("市场处于下行趋势，禁止新开仓")
    elif gate_mode == "bear":
        blockers.append("大盘熊市门禁生效，禁止新开仓")

    return {
        "allowed": not blockers,
        "blockers": list(dict.fromkeys(blockers)),
        "notes": notes,
        "sentiment_level": sentiment_level or None,
        "sentiment_stale": bool(sentiment.get("stale")),
        "sentiment_fallback_reason": str(sentiment.get("fallback_reason") or "") or None,
        "regime": regime_name or None,
        "market_gate_mode": gate_mode or None,
    }
