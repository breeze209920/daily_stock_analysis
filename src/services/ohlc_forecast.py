# -*- coding: utf-8 -*-
"""OHLC 四价预测校准与偏差校验（推理中枢统一输出标准）。

本模块只做**纯计算**，不取数、不落库，便于单测与复用：

1. ``build_ohlc_forecast``：把「智能体推理研判结果」（评分 / 动作 / 周线趋势）
   **与最近日线的技术因子**（均线 / 布林 / 量能 / K 线形态 / 趋势，见
   ``src.services.ohlc_factors``）融合，产出下一交易日的开、高、低、收四价；
2. ``validate_ohlc``：硬约束校验（高 ≥ max(开,收)、低 ≤ min(开,收)、价格为正、
   不越过涨跌停）；
3. ``verify_forecast``：预测四价 vs 真实四价的逐字段偏差、方向命中与定级
   （方向优先取独立的 ``direction`` 信号层，见 ``src.services.ohlc_direction``）；
4. ``summarize_deviation``：多期偏差汇总（MAPE / 命中率 / 方向 / 定级分布），
   并给出方向覆盖率与「恒定看涨/看跌」基线，避免单一命中率掩盖能力问题。

所有对外字段沿用大屏 OHLC 契约：``date`` + ``open/high/low/close/volume``。
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from src.services import ohlc_gap, ohlc_regime
from src.services.ohlc_direction import build_direction_signal
from src.services.ohlc_factors import compute_technical_factors, normalize_ohlcv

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
# ── 四价点估计校准（2026-12-19）─────────────────────────────────────────────
# 离线 walk-forward：data/quant_lab/bars 8 标的 / 5080 步，切分 2025-07-24
# （训练 2528 步、验证 2552 步）。两段逐字段 MAPE 同向下降后才落地：
#
#   字段    训练段 旧→新        验证段 旧→新
#   open    0.654% → 0.582%     0.631% → 0.528%
#   high    1.179% → 1.138%     1.034% → 0.987%
#   low     1.023% → 0.966%     0.957% → 0.910%
#   close   1.458% → 1.400%     1.331% → 1.282%
#
# 1) 收盘漂移收缩：原口径把「动量 + 推理倾向」按 1.0 外推，样本上收盘 MAPE
#    反而劣于「照抄昨收」；按 0.15 收缩后两段均优于照抄昨收，且不改变漂移符号，
#    方向信号层（ohlc_direction）不受影响。
# 2) 开盘缺口：原口径 gap = drift*0.3 + last_body*0.2 两段都劣于平开；实体外推项
#    无增量（系数归零），漂移项保留 0.05 倍作为方向性位移（保留高开/低开语义）。
DRIFT_CALIBRATION_SCALE = 0.15
GAP_DRIFT_COEF = 0.05
GAP_BODY_COEF = 0.0
# 校准关闭（calibration_mode="off" / OHLC_PRICE_CALIBRATION=off）时回到的旧系数
_LEGACY_GAP_DRIFT_COEF = 0.3
_LEGACY_GAP_BODY_COEF = 0.2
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
    kind = type(value)
    if kind is float:
        return value if math.isfinite(value) else None
    if kind is int:
        return float(value)
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _field(bar: Any, key: str) -> Optional[float]:
    if type(bar) is dict or isinstance(bar, Mapping):
        return _num(bar.get(key))
    return _num(getattr(bar, key, None))


def _normalize_bars(bars: Optional[Iterable[Any]]) -> List[Dict[str, float]]:
    """抽取有效的 OHLCV 行；委托 ``ohlc_factors.normalize_ohlcv`` 单一实现。"""
    return normalize_ohlcv(bars)


def price_limit_pct_for(
    code: str,
    name: Optional[str] = None,
    as_of: Any = None,
) -> Optional[float]:
    """复用核心 A 股规则返回有效涨跌幅（%）；非 A 股/无涨跌幅窗口返回 None。

    ``as_of`` 是适用涨跌幅规则的目标交易日，而不是行情锚点日期。股票名称只在
    主板 ST 判定所需时传入；名称缺失时不猜测 ST 身份。
    """
    from src.core.price_limit import board_limit_rate, in_no_limit_window

    rate = board_limit_rate(code, name)
    if rate is None:
        return None
    if as_of is not None and in_no_limit_window(code, as_of):
        return None
    return float(rate) * 100.0


def _forecast_limit_date(bars: List[Any], target: str) -> Optional[date]:
    """由最后一根真实日线和目标跨度推导适用规则的交易日。"""
    source_date = None
    for bar in reversed(bars):
        if isinstance(bar, Mapping):
            raw = bar.get("date") or bar.get("trade_date") or bar.get("timestamp")
        else:
            raw = getattr(bar, "date", None)
        if raw:
            try:
                source_date = date.fromisoformat(str(raw)[:10])
                break
            except (TypeError, ValueError):
                continue
    if source_date is None:
        return None

    target_text = str(target or "").strip()
    try:
        return date.fromisoformat(target_text[:10])
    except (TypeError, ValueError):
        pass

    target_key = target_text.lower()
    if target_key in {"t1", "next_session", "next_1_session", "next_1_sessions"}:
        span = 1
    elif target_key in {"t2", "next_2_sessions"}:
        span = 2
    else:
        match = re.fullmatch(r"long_(\d+)d", target_key)
        if not match:
            return None
        span = max(1, int(match.group(1)))
    try:
        from src.core.trading_calendar import nth_trading_day

        return nth_trading_day("cn", source_date, span + 1)
    except Exception:  # noqa: BLE001 - if calendar lookup is unavailable, do not guess a listing window
        return None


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


def validate_ohlc(
    ohlc: Mapping[str, Any],
    price_limit_pct: Optional[float] = 10.0,
) -> List[str]:
    """返回违反 OHLC 契约的问题列表；None/0 表示该市场或目标日无涨跌幅限制。"""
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
    if anchor and anchor > 0 and price_limit_pct is not None and price_limit_pct > 0:
        upper = anchor * (1 + price_limit_pct / 100.0)
        lower = anchor * (1 - price_limit_pct / 100.0)
        # 四价已 round 到分（A 股最小变动单位 0.01），边界却是未舍入的理论值。
        # 例：prev_close=10.05、涨停 10% → upper=11.055，合法涨停价 11.06 会被
        # 误判为越界（11.06 > 11.055 + 1e-6）。故比较时放宽半个 tick 的舍入容差；
        # 真正越界（如 11.10）仍会被拦下。所有价位均为两位小数，tick 固定 0.01。
        tick_tolerance = 0.005 + 1e-9
        if (max(open_, high, low, close) > upper + tick_tolerance
                or min(open_, high, low, close) < lower - tick_tolerance):
            issues.append("价格越过涨跌停区间")
    return issues


def build_ohlc_forecast(
    bars: Optional[Iterable[Any]],
    reasoning: Optional[Mapping[str, Any]] = None,
    *,
    code: str = "",
    name: Optional[str] = None,
    price_limit_pct: Optional[float] = None,
    target: str = "next_session",
    market_bars: Optional[Iterable[Any]] = None,
    market_code: str = "",
    reference_change_pct: Optional[float] = None,
    reference_weight: float = 0.0,
    factor_mode: str = "on",
    direction_mode: str = "on",
    regime_mode: Optional[str] = None,
    gap_mode: Optional[str] = None,
    range_width: Optional[float] = None,
    calibration_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """生成下一交易日 OHLC 四价预测。

    Args:
        bars: 最近日线序列（至少 2 根，建议 20+ 根），字段 open/high/low/close。
        reasoning: 智能体研判结果，支持 ``score`` / ``action`` / ``weekly_trend``。
        code: 标的代码，用于解析适用市场与板块规则。
        name: 股票名称；提供时可识别主板 ST 的 ±5% 限制。
        price_limit_pct: 显式覆盖涨跌停幅度（%）；None 时按核心规则和目标交易日解析。
        target: 目标交易日标签。
        market_bars: 大盘指数日线（如上证指数），作为个股波动 / 动量的核心锚；
            缺省或不足 2 根时完全按个股自身口径计算，行为与未接入时一致。
        market_code: 大盘指数代码，仅用于回执里的来源标注。
        reference_change_pct: 外部模型（如 Kronos 台账）对同一目标日的收盘涨跌幅参考（%）。
        reference_weight: 模型参考在收盘漂移中的混合权重（0~0.6）；为 0 或参考缺失时
            完全走「动量 + 推理倾向」原口径，行为与未接入时一致。
        factor_mode: ``"on"``（默认）用传统技术因子抑制动量/推理外推过冲并调制
            影线与置信度；``"off"`` 则逐字段退回 v1 旧口径，用于 A/B 与回滚。
        direction_mode: ``"on"``（默认）附一份独立的次日方向信号（状态校准 +
            置信分层，不改四价）；``"off"`` 则退回「从四价反推方向」的旧行为。
        regime_mode: ``"on"`` 用最近收益率的 lag-1 自相关对漂移做有界收缩
            （趋势段保留、均值回归段收缩）；缺省时读取 ``OHLC_REGIME_DRIFT_GATE``，
            默认关闭。无论开关如何，四价始终满足原有涨跌停与 OHLC 约束。
        gap_mode: ``"on"`` 读取最近一次开盘缺口及其日内回补行为，对预测开盘
            漂移做有界位移；缺省时读取 ``OHLC_GAP_AWARE``，默认关闭。
            这是研究型 opt-in 能力，不改变关闭时的任何输出字段与数值。
        range_width: 影线区间宽度乘数（>0），只放大/收缩 high/low 的影线，
            不改开收价与收盘 MAPE。缺省时读取 ``OHLC_RANGE_WIDTH``，默认 2.0。
            量化实验室 8 标的 / 5312 步 walk-forward：``2.0`` 相对 ``1.0`` 在
            训练与验证段同时降低 high/low MAPE、提升区间覆盖率，且收盘 MAPE 不变；
            传 ``1.0`` 或设 ``OHLC_RANGE_WIDTH=1.0`` 可完整回到旧影线口径。
        calibration_mode: ``"on"``（默认）对收盘漂移做 0.15 收缩、开盘缺口只保留
            漂移的 0.05 倍方向性位移（见模块常量处两段 walk-forward 数据）；
            ``"off"`` 逐字段退回校准前口径，用于 A/B 与回滚。缺省时读取
            ``OHLC_PRICE_CALIBRATION``，默认开启。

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

    target_limit_date = _forecast_limit_date(bar_list, target)
    limit_pct = (
        float(price_limit_pct)
        if price_limit_pct is not None
        else price_limit_pct_for(code, name=name, as_of=target_limit_date)
    )
    # 无交易所限制时，仍对模型漂移使用既有 ±6% 的保守收敛上限；这不是涨跌停规则。
    model_drift_cap_pct = 0.6 * limit_pct if limit_pct is not None and limit_pct > 0 else 6.0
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

    # ── 技术因子层（均线 / 布林 / 量能 / K线形态 / 趋势）──────────────────
    # 目的：v1 把「动量 + 推理倾向」线性外推成收盘漂移，walk-forward 显示这会
    # 系统性过冲（收盘 MAPE 劣于「照抄昨日」）。因子给出「漂移衰减 + 均值回归
    # 拉力 + 影线缩放 + 置信度修正」，全部有界，且 factor_mode="off" 可完整回退。
    neutral_bias = {
        "mean_reversion_pct": 0.0, "drift_damping": 1.0,
        "wick_scale": 1.0, "confidence_delta": 0.0,
        "support": None, "resistance": None,
    }
    factor_mode = str(factor_mode or "on").strip().lower()
    factors: Dict[str, Any] = {"available": False, "bias": dict(neutral_bias)}
    if factor_mode != "off":
        computed = compute_technical_factors(normalized, pre_normalized=True)
        factors = computed
        bias = {**neutral_bias, **(computed.get("bias") or {})}
    else:
        bias = dict(neutral_bias)
    factor_damping = float(bias["drift_damping"])
    mean_reversion_pct = float(bias["mean_reversion_pct"])
    wick_scale = float(bias["wick_scale"])
    confidence_delta = float(bias["confidence_delta"])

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

    # v1 原口径是 (0.35*动量 + 0.65*推理倾向) 的线性外推；v2 用因子对该外推做
    # 有界衰减，再叠加均值回归拉力（中性行情恒为 0），抑制方向性过冲。
    base_drift = (0.35 * momentum + 0.65 * tilt["total_tilt_pct"]) * factor_damping
    raw_drift = base_drift + mean_reversion_pct
    # 模型参考通道：Kronos 等外部模型的收盘涨跌幅按固定权重与集成漂移混合，
    # 让「多单元集成」与「时序模型」互相校准，而不是各说各话。
    weight = max(0.0, min(0.6, float(reference_weight or 0.0)))
    reference_pct = _num(reference_change_pct)
    reference_info: Dict[str, Any] = {"applied": False, "weight": round(weight, 4)}
    if reference_pct is not None and weight > 0:
        bounded_reference = max(-model_drift_cap_pct, min(model_drift_cap_pct, reference_pct))
        raw_drift = (1 - weight) * raw_drift + weight * bounded_reference
        reference_info = {
            "applied": True,
            "weight": round(weight, 4),
            "change_pct": round(reference_pct, 4),
            "bounded_change_pct": round(bounded_reference, 4),
        }
    drift_pct = max(-model_drift_cap_pct, min(model_drift_cap_pct, raw_drift))

    # 状态自适应漂移门控（opt-in）：样本上收盘方向接近抛硬币，但对收益率有正
    # 自相关的趋势段仍有条件信息；随机游走/均值回归段把漂移有界收缩回锚点。
    # 默认关闭，因此此处不改变既有四价口径，仅在回执里追加诊断字段。
    drift_before_regime = drift_pct
    resolved_regime = str(
        regime_mode if regime_mode is not None
        else os.getenv("OHLC_REGIME_DRIFT_GATE", "false")
    ).strip().lower()
    regime_on = resolved_regime in ("on", "true", "1", "yes")
    if regime_on:
        gate = ohlc_regime.drift_gate(normalized)
        if gate.get("available"):
            drift_pct = round(drift_pct * float(gate["weight"]), 6)
        regime_info = {"applied": bool(gate.get("available")), "mode": "on", **gate}
    else:
        regime_info = {"applied": False, "mode": "off", "available": False,
                       "weight": 1.0, "acf_lag1": None, "state": "disabled",
                       "samples": 0}

    # 四价点估计校准（默认 on；off 时逐字段回到校准前口径）。
    # 注意 inputs.drift_pct 仍保留校准前的漂移信号，便于既有契约与 A/B 对照；
    # 真正作用到开收价的是 applied_drift_pct，并在 price_calibration 回执里留痕。
    resolved_calibration = str(
        calibration_mode if calibration_mode is not None
        else os.getenv("OHLC_PRICE_CALIBRATION", "on")
    ).strip().lower()
    calibration_on = resolved_calibration not in ("off", "false", "0", "no")
    if calibration_on:
        drift_scale, gap_drift_coef, gap_body_coef = DRIFT_CALIBRATION_SCALE, GAP_DRIFT_COEF, GAP_BODY_COEF
    else:
        drift_scale, gap_drift_coef, gap_body_coef = 1.0, _LEGACY_GAP_DRIFT_COEF, _LEGACY_GAP_BODY_COEF
    applied_drift_pct = drift_pct * drift_scale

    last_body_pct = (last["close"] - last["open"]) / max(last["open"], 0.01) * 100
    gap_pct = min(
        _MAX_GAP_ATR * atr_pct,
        max(-_MAX_GAP_ATR * atr_pct, drift_pct * gap_drift_coef + last_body_pct * gap_body_coef),
    )

    # 缺口行为门控（opt-in）：最近一次开盘缺口若日内被回补，说明该缺口方向
    # 的延续性较弱；这里只把位移限制在 ATR 的一小部分内，避免用单次事件
    # 覆盖技术因子与推理倾向。默认关闭，因此不改变关闭时的四价口径。
    resolved_gap = str(
        gap_mode if gap_mode is not None
        else os.getenv("OHLC_GAP_AWARE", "false")
    ).strip().lower()
    gap_on = resolved_gap in ("on", "true", "1", "yes")
    gap_info: Dict[str, Any] = {"applied": False, "mode": "on" if gap_on else "off"}
    if gap_on:
        historical_gap = ohlc_gap.latest_gap(normalized, min_gap_pct=0.5, code=code)
        if historical_gap is not None:
            follow_through = float(historical_gap["close_return_pct"])
            magnitude = min(0.12 * atr_pct, abs(follow_through) * 0.15)
            shift = magnitude if follow_through > 0 else -magnitude
            before_gap = gap_pct
            gap_pct = min(
                _MAX_GAP_ATR * atr_pct,
                max(-_MAX_GAP_ATR * atr_pct, gap_pct + shift),
            )
            gap_info = {
                "applied": True,
                "mode": "on",
                "direction": historical_gap["direction"],
                "kind": historical_gap["kind"],
                "historical_gap_pct": historical_gap["gap_pct"],
                "close_return_pct": round(follow_through, 4),
                "filled_prev_close": historical_gap["filled_prev_close"],
                "shift_pct": round(gap_pct - before_gap, 6),
            }

    open_ = prev_close * (1 + gap_pct / 100.0)
    close = prev_close * (1 + applied_drift_pct / 100.0)
    # 区间宽度乘数：只放大 high/low 影线，不改开收价，因此收盘 MAPE 恒定。
    # 缺省读取 OHLC_RANGE_WIDTH，默认 2.0（walk-forward 两段同向改善）；显式传参优先，
    # 传 1.0 或设 OHLC_RANGE_WIDTH=1.0 可完整回到旧影线口径。
    if range_width is None:
        try:
            resolved_width = float(os.getenv("OHLC_RANGE_WIDTH", "2.0"))
        except (TypeError, ValueError):
            resolved_width = 2.0
    else:
        resolved_width = float(range_width)
    if not math.isfinite(resolved_width) or resolved_width <= 0:
        resolved_width = 2.0
    # 上界防止误配置把区间推到涨跌停外（validate_ohlc 会兜底，但这里先收敛）。
    resolved_width = min(10.0, resolved_width)
    # 影线幅度由 ATR / 漂移决定，再用布林收口开口与波动率缩放；上下影线按
    # 最近一根 K 线的实际影线比例做轻微非对称，避免永远对称外扩。
    wick_pct = max(0.18 * atr_pct, 0.35 * abs(applied_drift_pct)) * wick_scale * resolved_width
    upper_wick = max(0.0, float((factors.get("candle") or {}).get("upper_wick_pct") or 0.0))
    lower_wick = max(0.0, float((factors.get("candle") or {}).get("lower_wick_pct") or 0.0))
    wick_total = upper_wick + lower_wick
    upper_share = upper_wick / wick_total if wick_total > 0 else 0.5
    upper_share = max(0.3, min(0.7, upper_share))
    high = max(open_, close) * (1 + wick_pct * (2.0 * upper_share) / 100.0)
    low = min(open_, close) * (1 - wick_pct * (2.0 * (1.0 - upper_share)) / 100.0)

    # 仅在核心规则确认存在限制时裁剪；非 A 股及上市初期窗口不套用 A 股边界。
    if limit_pct is not None and limit_pct > 0:
        upper = prev_close * (1 + limit_pct / 100.0)
        lower = prev_close * (1 - limit_pct / 100.0)
        open_ = min(upper, max(lower, open_))
        close = min(upper, max(lower, close))
        high = min(upper, max(lower, high))
        low = min(upper, max(lower, low))
        limit_band = {"low": _round_price(lower), "high": _round_price(upper)}
    else:
        limit_band = None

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
    confidence_score = round(
        max(0.15, min(0.95, 0.45 + 0.35 * agreement - 0.01 * atr_pct + confidence_delta)), 3
    )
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
        "limit_as_of": target_limit_date.isoformat() if target_limit_date is not None else None,
        "prev_close": _round_price(prev_close),
        "open": forecast["open"],
        "high": forecast["high"],
        "low": forecast["low"],
        "close": forecast["close"],
        "change_pct": round(change_pct, 3),
        "range_pct": round(range_pct, 3),
        "limit_pct": round(limit_pct, 2) if limit_pct is not None else None,
        "band": limit_band,
        "confidence": {
            "level": confidence_level,
            "score": confidence_score,
        },
        "method": (
            ("reasoning-ohlc-calibration-v2-factors" if factor_mode != "off"
             else "reasoning-ohlc-calibration-v1")
            + ("+regime" if regime_info.get("applied") else "")
            + ("+gap" if gap_info.get("applied") else "")
        ),
        "regime": regime_info,
        "regime_adjustment": {
            "enabled": regime_on,
            "drift_before_pct": round(drift_before_regime, 6),
            "drift_after_pct": round(drift_pct, 6),
        },
        "reasoning": tilt,
        "market": market_info,
        "model_reference": reference_info,
        # 因子快照与本次实际生效的调整量：供前端核对、台账审计、walk-forward A/B 使用。
        "factors": factors,
        "factor_adjustment": {
            "mode": "on" if factor_mode != "off" else "off",
            "drift_damping": round(factor_damping, 3),
            "mean_reversion_pct": round(mean_reversion_pct, 4),
            "wick_scale": round(wick_scale, 3),
            "confidence_delta": round(confidence_delta, 3),
            "base_drift_pct": round(base_drift, 4),
        },
        "range_width": {
            "applied": round(resolved_width, 4),
            "source": "param" if range_width is not None else "env/default",
        },
        "inputs": {
            "atr_pct": round(atr_pct, 3),
            "momentum_pct": round(momentum, 3),
            "drift_pct": round(drift_pct, 3),
            "applied_drift_pct": round(applied_drift_pct, 3),
            "gap_pct": round(gap_pct, 3),
            "wick_pct": round(wick_pct, 3),
        },
        "price_calibration": {
            "mode": "on" if calibration_on else "off",
            "drift_scale": drift_scale,
            "gap_drift_coef": gap_drift_coef,
            "gap_body_coef": gap_body_coef,
            "drift_pct": round(drift_pct, 4),
            "applied_drift_pct": round(applied_drift_pct, 4),
        },
    }
    if gap_info.get("applied"):
        result["gap"] = gap_info
    # 方向信号层与四价精度解耦：四价仍按 MAPE 最优口径收敛，方向单独给出
    # 校准结论、置信度与「不建议按方向行动」标记，避免用价格精度冒充方向能力。
    result["direction"] = build_direction_signal(result, mode=direction_mode)

    issues = validate_ohlc({**result, "prev_close": prev_close}, price_limit_pct=limit_pct)
    result["valid"] = not issues
    result["issues"] = issues
    return result


def _bar_date(bars: Optional[Iterable[Any]]) -> str:
    """取最后一根带有效日期的日线（跳过 T+N 推演中的无日期合成 bar）。"""
    for bar in reversed(list(bars or [])):
        if isinstance(bar, Mapping):
            value = bar.get("date") or bar.get("trade_date") or bar.get("timestamp")
        else:
            value = getattr(bar, "date", None)
        text = str(value or "").strip()
        if text:
            return text[:10]
    return ""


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

    predicted_change_pct = (
        (float(rows["close"]["pred"]) / prev_close - 1) * 100 if prev_close and prev_close > 0 else None
    )
    actual_change_pct = (
        (float(rows["close"]["actual"]) / prev_close - 1) * 100 if prev_close and prev_close > 0 else None
    )

    # 方向优先取独立的 direction 信号层；旧回执（无 direction）沿用四价反推，
    # 保证历史台账与 naive 基线仍能按原口径校验。
    direction = forecast.get("direction") or {}
    direction_source = "direction_signal" if direction.get("available") else "four_price"
    abstain = bool(direction.get("abstain"))
    label = direction.get("label") if direction_source == "direction_signal" else None
    if label not in ("up", "down", "neutral"):
        label = None

    direction_ok: Optional[bool] = None
    if actual_change_pct is not None and abs(actual_change_pct) >= 0.2 and not abstain:
        actual_dir = actual_change_pct > 0
        if label == "up":
            predicted_dir = True
        elif label == "down":
            predicted_dir = False
        else:
            predicted_dir = (
                float(rows["close"]["pred"]) / prev_close - 1 > 0
                if prev_close and prev_close > 0 else False
            )
        direction_ok = predicted_dir == actual_dir

    grade = _grade(max_dev, direction_ok)
    return {
        "available": True,
        "fields": rows,
        "max_dev_field": max_field,
        "max_dev_pct": round(max_dev, 3),
        "grade": grade,
        "direction_ok": direction_ok,
        "direction_source": direction_source,
        "direction_label": label or ("neutral" if abstain else None),
        "direction_abstain": abstain,
        "confidence_level": (direction.get("confidence") or {}).get("level"),
        "predicted_change_pct": round(predicted_change_pct, 3) if predicted_change_pct is not None else None,
        "actual_change_pct": round(actual_change_pct, 3) if actual_change_pct is not None else None,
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
            "direction_diagnostics": {
                "effective_days": 0, "covered": 0, "abstained": 0,
                "coverage_pct": None, "always_up_hit_rate_pct": None,
                "always_down_hit_rate_pct": None,
                "hit_rate_by_confidence": {}, "hit_rate_by_source": {},
            },
        }

    grades: Dict[str, int] = {}
    field_hits: Dict[str, List[float]] = {key: [] for key in ("open", "high", "low", "close")}
    close_ape: List[float] = []
    direction_pool: List[bool] = []
    # 方向能力诊断：有效方向日总数 / 弃权数 / 恒定基线 / 置信分层
    effective_direction_days = 0
    abstained = 0
    baseline_up = baseline_down = 0
    by_confidence: Dict[str, List[bool]] = {}
    by_source: Dict[str, List[bool]] = {}
    for row in rows:
        grades[row["grade"]] = grades.get(row["grade"], 0) + 1
        for key, field in row["fields"].items():
            field_hits[key].append(float(field["abs_dev_pct"]))
        close_ape.append(float(row["fields"]["close"]["abs_dev_pct"]))
        actual_change = row.get("actual_change_pct")
        if actual_change is not None and abs(float(actual_change)) >= 0.2:
            effective_direction_days += 1
            up = float(actual_change) > 0
            baseline_up += int(up)
            baseline_down += int(not up)
        if row.get("direction_abstain"):
            abstained += 1
        if row.get("direction_ok") is not None:
            value = bool(row["direction_ok"])
            direction_pool.append(value)
            level = str(row.get("confidence_level") or "未分层")
            by_confidence.setdefault(level, []).append(value)
            source = str(row.get("direction_source") or "four_price")
            by_source.setdefault(source, []).append(value)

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
        # 单一命中率会掩盖「能力弱时该观望」：覆盖率与恒定基线一起给出，
        # 让 51% 这类数字能被正确解读（本样本中「恒定看跌」基线达 52.91%）。
        "direction_diagnostics": {
            "effective_days": effective_direction_days,
            "covered": len(direction_pool),
            "abstained": abstained,
            "coverage_pct": round(len(direction_pool) / effective_direction_days * 100, 2)
            if effective_direction_days else None,
            "always_up_hit_rate_pct": round(baseline_up / effective_direction_days * 100, 2)
            if effective_direction_days else None,
            "always_down_hit_rate_pct": round(baseline_down / effective_direction_days * 100, 2)
            if effective_direction_days else None,
            "hit_rate_by_confidence": {
                key: round(sum(values) / len(values) * 100, 2)
                for key, values in by_confidence.items()
            },
            "hit_rate_by_source": {
                key: round(sum(values) / len(values) * 100, 2)
                for key, values in by_source.items()
            },
        },
    }
