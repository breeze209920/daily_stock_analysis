# -*- coding: utf-8 -*-
"""日内实时因子层：在既有五大类技术因子之上补充**日内衍生特征**与增量计算。

为什么单独一层（2026-12-13 实时动态板块迭代）
    ``src/services/ohlc_factors.py`` 已覆盖均线 / 布林 / 量能 / K线形态 / 趋势五类
    **日线**因子，并给出 ``bias``；但它每次要吃整段日线序列，属于收盘后口径。
    「实时动态」板块每 8 秒刷新一次，不能每次重算 60 根日线、更不能触发取数。
    本模块做两件事：

      1. **复用**：日线五类因子沿用 ``compute_technical_factors``（唯一真源，不重写口径），
         按交易日缓存，只在日切 / 首次时算一次；
      2. **增强**：针对日内实时流补一组衍生特征（每类都有），并由
         ``IntradayFactorEngine`` 以 O(1) 增量方式维护——同一分钟桶覆盖更新，
         不重放历史、不取数、不落库，输出 ``compute_ms`` 供延迟验收。

设计纪律（与 docs/intraday-quant-standard.md 的诚实口径一致）
    · 所有折算量**有界**（clamp），因子只调制「剩余波动空间」与置信度，不凭空造价；
    · 基本面 / 消息面 / 流动性 / 大盘联动等**不可量化因子**只作用于风险开关、
      波动空间缩放与置信度折扣，绝不直接改写四价点位；
    · 数据缺失一律中性退化（bias=1.0 / 0），不抛错、不阻塞行情返回。

输出契约
    ``compute_intraday_factors`` 返回 ``categories``（既有五类）、``intraday``（日内衍生）、
    ``bias``（预测可用有界调整量）、``contributions``（因子明细与贡献）、
    ``market_adaptation``（不可量化因子适配）、``dimension_hints``；
    ``build_technical_context`` / ``build_forecast_context`` 产出前端既有类型契约
    （``JiayiTechnicalContext`` / ``JiayiForecastContext``），经 toCamelCase 直接消费。
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from src.services.ohlc_factors import compute_technical_factors

SCHEMA_VERSION = 2

#: 分钟桶容量 = A 股连续竞价 240 分钟，环形缓冲上限
RING_CAPACITY = 240
#: 单笔行情相对上一有效价超过该幅度视为异常 tick（不落入任何因子）
DEFAULT_OUTLIER_PCT = 8.0
#: 日内衍生特征需要的分时样本下限（不足时该维度退化为中性）
MIN_TICKS_FOR_MICRO = 3
#: 各类 bias 的硬边界（防止因子叠加把预测拉飞）
EXTENT_SCALE_BOUNDS = (0.70, 1.60)
CLOSE_DRIFT_BOUNDS = (-0.80, 0.80)      # 单位：%
CONFIDENCE_DELTA_BOUNDS = (-0.25, 0.20)


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _pos(value: Any) -> Optional[float]:
    out = _num(value)
    return out if (out is not None and out > 0) else None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _r(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(value, digits)


def _pct(value: Optional[float], base: Optional[float]) -> Optional[float]:
    """相对偏差（%）；任一侧缺失或基准非正返回 None。"""
    if value is None or base is None or base <= 0:
        return None
    return (value - base) / base * 100.0


def _safe_div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    return a / b if (a is not None and b is not None and abs(b) > 1e-12) else None


# ---------------------------------------------------------------------------
# 日内衍生特征（五大类各有对应增强）
# ---------------------------------------------------------------------------

def _intraday_ma(tick: Mapping[str, Any], daily: Mapping[str, Any]) -> Dict[str, Any]:
    """均线类日内化：现价 / VWAP 相对日线均线簇的位置与偏离速度。

    日线均线是「昨天收盘后的静态参照」，盘中真正有意义的是**现价离它多远**、
    以及**当日均价是否也站在同一侧**——两者同侧才算趋势确认，背离则削弱。
    """
    ma = (daily.get("ma") or {}) if daily else {}
    values = ma.get("values") or {}
    deviations = ma.get("deviation_pct") or {}
    slopes = ma.get("slope") or {}
    last, vwap = _pos(tick.get("last")), _pos(tick.get("vwap"))
    ma5, ma20 = _pos(values.get("ma5")), _pos(values.get("ma20"))
    out: Dict[str, Any] = {
        "price_vs_ma5_pct": _r(_pct(last, ma5), 3),
        "price_vs_ma20_pct": _r(_pct(last, ma20), 3),
        "vwap_vs_ma5_pct": _r(_pct(vwap, ma5), 3),
        "vwap_vs_ma20_pct": _r(_pct(vwap, ma20), 3),
        "ma20_deviation_pct": _r(_num(deviations.get("ma20")), 3),
        "ma5_slope": _r(_num(slopes.get("ma5")), 4),
        "alignment": ma.get("alignment") or "unknown",
        "confirmed": None,
    }
    pv, vv = out["price_vs_ma5_pct"], out["vwap_vs_ma5_pct"]
    if pv is not None and vv is not None:
        out["confirmed"] = bool(pv * vv > 0 and abs(pv) >= 0.3 and abs(vv) >= 0.3)
    return out


def _intraday_bollinger(tick: Mapping[str, Any], daily: Mapping[str, Any]) -> Dict[str, Any]:
    """布林带日内化：现价在日线布林通道中的位置 + 当日已实现区间的通道位置。"""
    boll = (daily.get("bollinger") or {}) if daily else {}
    upper, lower = _pos(boll.get("upper")), _pos(boll.get("lower"))
    last = _pos(tick.get("last"))
    high, low = _pos(tick.get("high")), _pos(tick.get("low"))
    width = (upper - lower) if (upper is not None and lower is not None and upper > lower) else None
    pct_b = _clamp((last - lower) / width, -0.5, 1.5) if (last is not None and width) else None
    # 当日已实现区间内的位置（0=最低, 1=最高）——日内最直接的超买超卖读数
    day_pos = None
    if last is not None and high is not None and low is not None and high > low:
        day_pos = _clamp((last - low) / (high - low), 0.0, 1.0)
    return {
        "pct_b": _r(pct_b, 3),
        "day_range_position": _r(day_pos, 3),
        "bandwidth_pct": _r(_num(boll.get("bandwidth_pct")), 3),
        "state": boll.get("state") or "unknown",
        "touched": boll.get("touched"),
        "upper": _r(upper, 2), "lower": _r(lower, 2),
        "upper_break_intraday": bool(upper is not None and high is not None and high > upper),
        "lower_break_intraday": bool(lower is not None and low is not None and low < lower),
    }


def _intraday_volume(
    tick: Mapping[str, Any], daily: Mapping[str, Any], progress: float,
) -> Dict[str, Any]:
    """量能因子日内化：按进度折算的「全天量比」、量能脉冲与 VWAP 压力。

    盘中累计成交量不能直接和日线均量比（09:45 的量当然小），故按**进度线性折算**
    成全天预期量再比；进度太早（<5%）时不折算，避免除以极小数放大噪声。
    """
    vol = (daily.get("volume") or {}) if daily else {}
    ma5v, ma10v = _pos(vol.get("ma", {}).get("ma5v")), _pos(vol.get("ma", {}).get("ma10v"))
    cum_volume = _pos(tick.get("volume"))
    amount = _pos(tick.get("amount"))
    last, vwap = _pos(tick.get("last")), _pos(tick.get("vwap"))
    projected = cum_volume / max(progress, 0.05) if (cum_volume and progress >= 0.05) else None
    # 行情源 volume 单位可能与日线口径不一致（手 / 股），比值会离谱；
    # 夹到 [0,5] 再交给 bias（那里还有一层 clamp），避免展示出 148.81 这种噪声读数。
    def _ratio(base: Optional[float]) -> Optional[float]:
        value = _safe_div(projected, base)
        return _clamp(value, 0.0, 5.0) if value is not None else None
    return {
        "cum_volume": _r(cum_volume, 2),
        "projected_volume": _r(projected, 2),
        "projected_ratio_5d": _r(_ratio(ma5v), 3),
        "projected_ratio_10d": _r(_ratio(ma10v), 3),
        "state": vol.get("state") or "unknown",
        "divergence": vol.get("divergence") or "none",
        "amount": _r(amount, 2),
        "vwap_pressure_pct": _r(_pct(last, vwap), 3),  # 现价高于均价 = 买盘占优
        "progress": round(progress, 4),
    }


def _intraday_candle(tick: Mapping[str, Any], daily: Mapping[str, Any]) -> Dict[str, Any]:
    """K线形态日内化：当日**正在形成**的那根 K 线的实体 / 影线 / 缺口 / 支撑阻力。"""
    open_, high, low, last, prev_close = (
        _pos(tick.get("open")), _pos(tick.get("high")), _pos(tick.get("low")),
        _pos(tick.get("last")), _pos(tick.get("prev_close")))
    rng = (high - low) if (high is not None and low is not None and high >= low) else None
    body_pct = _pct(last, open_) if (last is not None and open_) else None
    body_top = max(open_, last) if (open_ is not None and last is not None) else None
    body_bottom = min(open_, last) if (open_ is not None and last is not None) else None
    upper_wick_pct = ((high - body_top) / rng * 100) if (rng and body_top is not None and high is not None) else None
    lower_wick_pct = ((body_bottom - low) / rng * 100) if (rng and body_bottom is not None and low is not None) else None
    position = _clamp((last - low) / rng, 0.0, 1.0) if (rng and last is not None and low is not None) else None
    candle = (daily.get("candle") or {}) if daily else {}
    return {
        "body_pct": _r(body_pct, 3),
        "upper_wick_pct": _r(upper_wick_pct, 3),
        "lower_wick_pct": _r(lower_wick_pct, 3),
        "range_pct": _r(_safe_div(rng, last) * 100 if (rng is not None and last) else None, 3),
        "gap_pct": _r(_pct(open_, prev_close), 3),
        "position_in_range": _r(position, 3),
        "realized_high": _r(high, 2), "realized_low": _r(low, 2),
        "swing_high": _r(_num(candle.get("swing_high")), 2),
        "swing_low": _r(_num(candle.get("swing_low")), 2),
    }


def _intraday_trend(
    tick: Mapping[str, Any], daily: Mapping[str, Any], progress: float,
    micro: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """趋势类日内化：开盘→现价 / 均价→现价动量、已实现振幅相对 ATR、微趋势。"""
    open_, vwap, last, prev_close = (
        _pos(tick.get("open")), _pos(tick.get("vwap")), _pos(tick.get("last")),
        _pos(tick.get("prev_close")))
    high, low = _pos(tick.get("high")), _pos(tick.get("low"))
    trend = (daily.get("trend") or {}) if daily else {}
    atr_pct = _num(trend.get("atr_pct"))
    realized_range_pct = None
    if high is not None and low is not None and last:
        realized_range_pct = (high - low) / last * 100.0
    # 微趋势：最近若干分钟桶的净变化（%），只用增量缓冲，不重放历史
    micro_pct = None
    if len(micro) >= MIN_TICKS_FOR_MICRO:
        first, latest = _pos(micro[0].get("last")), _pos(micro[-1].get("last"))
        micro_pct = _pct(latest, first)
    return {
        "momentum_from_open_pct": _r(_pct(last, open_), 3),
        "momentum_from_vwap_pct": _r(_pct(last, vwap), 3),
        "change_from_prev_close_pct": _r(_pct(last, prev_close), 3),
        "realized_range_pct": _r(realized_range_pct, 3),
        "realized_range_vs_atr": _r(_safe_div(realized_range_pct, atr_pct), 3),
        "atr_pct": _r(atr_pct, 3),
        "micro_trend_pct": _r(micro_pct, 3),
        "progress": round(progress, 4),
        "ticks_seen": len(micro),
    }


# ---------------------------------------------------------------------------
# 不可量化因子适配（基本面 / 消息面 / 流动性 / 大盘联动）
# ---------------------------------------------------------------------------

def market_adaptation(context: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """把不可量化/弱量化因素转成**风险开关 + 波动缩放 + 置信度折扣**。

    明确边界：这一层**不产生价格点位**。基本面、消息面、行业与大盘联动在
    日内 8 秒级刷新里无法稳定量化成「涨到 X 元」，硬塞进预测式只会放大
    回测-实盘偏差（docs/intraday-quant-standard.md §10.11 的 ML 结论同理）。
    因此它们只做三件事：
      ① ``risk_switches``：重大公告 / 流动性枯竭 / 大盘极端时抑制信号；
      ② ``volatility_multiplier``：消息面与大盘联动对剩余波动空间做有界缩放；
      ③ ``confidence_discount``：数据不足或环境不确定时下调置信度。
    """
    ctx = dict(context or {})
    market = dict(ctx.get("market") or {})
    industry = dict(ctx.get("industry") or {})
    fundamental = dict(ctx.get("fundamental") or {})
    news = dict(ctx.get("news") or {})
    liquidity = dict(ctx.get("liquidity") or {})
    flags: List[str] = []
    notes: List[str] = []
    discount = 0.0
    vol_mult = 1.0
    suppress = False

    # 基本面：只做「口径缺失/异常」旗标与置信度折扣，不参与定价
    pe = _num(fundamental.get("pe_ttm"))
    if pe is not None and (pe <= 0 or pe > 300):
        flags.append("fundamental_extreme_valuation")
        notes.append("估值口径异常（亏损/极高 PE），日内技术信号置信度下调")
        discount += 0.04
    if fundamental.get("st_risk") or fundamental.get("delisting_risk"):
        flags.append("fundamental_risk_warning")
        suppress = True
        notes.append("基本面风险标记（ST/退市风险），抑制交易信号")
    if not fundamental:
        flags.append("fundamental_missing")
        notes.append("基本面上下文缺失：本层保持中性，不外推到价格")
        discount += 0.01

    # 消息面：公告/财报窗口放大波动但不给方向；情绪只做轻微方向性置信调整
    news_sent = _num(news.get("sentiment"))
    if news.get("has_announcement") or news.get("has_earnings"):
        flags.append("news_event_window")
        vol_mult += 0.18
        discount += 0.05
        notes.append("公告/财报窗口：只放大剩余波动空间，不注入方向")
    if news_sent is not None and abs(news_sent) >= 0.6:
        flags.append("news_strong_sentiment")
        vol_mult += 0.10
        notes.append("强消息情绪：波动放大并下调置信度（方向仍由量价决定）")
        discount += 0.04
    if not news:
        flags.append("news_missing")
        notes.append("消息面上下文缺失：按无事件处理，不臆造")

    # 流动性：换手/价差/成交额档位 → 影响波动与信号可用性
    spread = _num(liquidity.get("bid_ask_spread_pct"))
    turnover = _num(liquidity.get("turnover_rate"))
    amount_yi = _num(liquidity.get("amount_yi"))
    if spread is not None and spread >= 0.8:
        flags.append("liquidity_wide_spread")
        vol_mult -= 0.08
        discount += 0.06
        notes.append("盘口价差偏宽：成交滑点风险，信号置信度下调")
    if amount_yi is not None and amount_yi < 0.3:
        flags.append("liquidity_thin")
        vol_mult -= 0.10
        discount += 0.08
        suppress = True
        notes.append("成交额过低（<0.3 亿）：日内流动性不足，抑制交易信号")
    if turnover is not None and turnover >= 15.0:
        flags.append("liquidity_high_turnover")
        vol_mult += 0.10
        notes.append("换手过热：波动放大")
    if not liquidity:
        flags.append("liquidity_missing")
        discount += 0.01

    # 大盘联动 / 行业：只做风险偏好与波动调制，方向不由指数代替个股决定
    index_chg = _num(market.get("index_change_pct"))
    if index_chg is not None and abs(index_chg) >= 2.0:
        flags.append("market_extreme_move")
        vol_mult += 0.15
        discount += 0.05
        notes.append("大盘极端波动：剩余波动空间放大，个股方向仍以自身量价为准")
    if market.get("regime") == "risk_off":
        flags.append("market_risk_off")
        discount += 0.03
        notes.append("风险偏好收缩：不下调价格，只收紧信号门槛")
    ind_chg = _num(industry.get("change_pct"))
    if ind_chg is not None and abs(ind_chg) >= 3.0:
        flags.append("industry_extreme_move")
        vol_mult += 0.08
        notes.append("行业板块异动：波动放大")
    if not market and not industry:
        flags.append("market_linkage_missing")
        discount += 0.01

    return {
        "available": bool(context),
        "flags": flags,
        "notes": notes,
        "risk_switches": {
            "suppress_signal": suppress,
            "reduce_confidence": discount > 0.05,
            "allow_ml_amplification": False,   # 与既有 ML 纪律一致：不可量化层不放大 ML 权重
        },
        "confidence_discount": round(_clamp(discount, 0.0, 0.30), 3),
        "volatility_multiplier": round(_clamp(vol_mult, 0.75, 1.45), 3),
        "market": market, "industry": industry, "fundamental": fundamental,
        "news": news, "liquidity": liquidity,
    }


# ---------------------------------------------------------------------------
# bias 折算：把五大类 + 日内衍生 + 市场适配压成预测可用的有界调整量
# ---------------------------------------------------------------------------

def _bias_from_factors(
    intraday: Mapping[str, Any], daily: Mapping[str, Any],
    adaptation: Mapping[str, Any], weights: Optional[Mapping[str, float]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """返回 ``(bias, contributions)``；贡献明细供前端展示与权重迭代使用。"""
    w = dict(weights or {})
    def _w(key: str, default: float) -> float:
        return _clamp(_num(w.get(key)) if w.get(key) is not None else default, 0.0, 2.0)

    ma, boll, volume = intraday["ma"], intraday["bollinger"], intraday["volume"]
    candle, trend = intraday["candle"], intraday["trend"]
    daily_bias = (daily.get("bias") or {}) if daily else {}
    items: List[Dict[str, Any]] = []
    extent = 1.0
    drift = 0.0
    conf = 0.0

    def add(key: str, category: str, value: Optional[float], weight: float,
            detail: str, *, on_extent: float = 0.0, on_drift: float = 0.0,
            on_conf: float = 0.0) -> None:
        nonlocal extent, drift, conf
        eff = 0.0 if value is None else _clamp(float(value), -1.0, 1.0) * weight
        extent += on_extent * eff
        drift += on_drift * eff
        conf += on_conf * eff
        items.append({
            "key": key, "category": category,
            "value": _r(value, 4), "weight": round(weight, 3),
            "contribution": round(eff, 4), "detail": detail,
        })

    # 均线类：现价/均价同侧确认 → 轻微趋势延续 + 置信度；日线偏离度 → 回归拉力
    confirmed = 1.0 if ma.get("confirmed") else (0.0 if ma.get("confirmed") is None else -0.5)
    add("ma_confirmation", "ma", confirmed, _w("ma_confirmation", 1.0),
        "现价与日内均价同处均线簇一侧（趋势确认）", on_conf=0.06, on_drift=0.05)
    add("ma20_deviation", "ma", _safe_div(_num(ma.get("ma20_deviation_pct")), 5.0),
        _w("ma20_deviation", 1.0), "偏离 MA20 超过 5% 时给出温和回归",
        on_drift=-0.12, on_conf=-0.03)

    # 布林类：带宽状态主导波动空间，触轨与日内位置给回归/置信度
    state = boll.get("state")
    state_val = {"expansion": 1.0, "squeeze": -1.0}.get(state, 0.0)
    add("boll_state", "bollinger", state_val, _w("boll_state", 1.0),
        "布林开口放大 / 收口收窄剩余波动空间", on_extent=0.20)
    dpos = _num(boll.get("day_range_position"))
    add("boll_day_position", "bollinger", None if dpos is None else (dpos - 0.5) * 2.0,
        _w("boll_day_position", 1.0), "现价在当日区间的位置（超买超卖）",
        on_drift=-0.10, on_extent=0.05)
    add("boll_touch", "bollinger", 1.0 if boll.get("touched") == "upper" else (
        -1.0 if boll.get("touched") == "lower" else 0.0), _w("boll_touch", 1.0),
        "触碰布林上/下轨", on_drift=-0.08, on_conf=-0.03)

    # 量能类：折算全天量比 → 波动空间；VWAP 压力 → 收盘漂移；背离 → 置信度
    ratio = _num(volume.get("projected_ratio_5d"))
    add("volume_run_rate", "volume", None if ratio is None else _clamp(ratio - 1.0, -1.0, 1.0),
        _w("volume_run_rate", 1.0), "按进度折算的全天量比（放量放大波动）",
        on_extent=0.18, on_conf=0.04)
    pressure = _num(volume.get("vwap_pressure_pct"))
    add("vwap_pressure", "volume", None if pressure is None else _safe_div(pressure, 2.0),
        _w("vwap_pressure", 1.0), "现价相对日内均价的压力（买盘/卖盘占优）",
        on_drift=0.18)
    divergence = volume.get("divergence") or "none"
    add("volume_divergence", "volume", 0.0 if divergence == "none" else 1.0,
        _w("volume_divergence", 1.0), "量价背离（价涨量缩 / 价跌量增）",
        on_conf=-0.10, on_extent=-0.05)

    # K 线形态：上下影线 → 波动空间；缺口 → 波动与置信度
    up_wick = _num(candle.get("upper_wick_pct"))
    low_wick = _num(candle.get("lower_wick_pct"))
    wick_bias = None
    if up_wick is not None and low_wick is not None:
        wick_bias = _clamp((up_wick - low_wick) / 50.0, -1.0, 1.0)
    add("candle_wick", "candle", wick_bias, _w("candle_wick", 1.0),
        "当日 K 线上下影线不对称（上影压制 / 下影支撑）",
        on_extent=0.10, on_drift=-0.08)
    gap = _num(candle.get("gap_pct"))
    add("candle_gap", "candle", None if gap is None else _safe_div(gap, 3.0),
        _w("candle_gap", 1.0), "开盘缺口（跳空日波动放大）",
        on_extent=0.10, on_conf=-0.03)

    # 趋势类：日内动量与已实现振幅 / ATR → 波动与漂移（衰减，避免线性外推）
    mom = _num(trend.get("momentum_from_open_pct"))
    add("intraday_momentum", "trend", None if mom is None else _safe_div(mom, 3.0),
        _w("intraday_momentum", 1.0), "开盘→现价动量（按 drift_damping 收敛，不外推）",
        on_drift=0.20)
    rel = _num(trend.get("realized_range_vs_atr"))
    add("range_vs_atr", "trend", None if rel is None else _clamp(rel - 0.7, -1.0, 1.0),
        _w("range_vs_atr", 1.0), "已实现振幅 / 日线 ATR（超出常态则放大剩余空间）",
        on_extent=0.15)
    micro = _num(trend.get("micro_trend_pct"))
    add("micro_trend", "trend", None if micro is None else _safe_div(micro, 1.0),
        _w("micro_trend", 1.0), "近端分钟桶净变化（微趋势，权重最低）",
        on_drift=0.06)

    # 既有日线 bias 作为先验注入（唯一真源，不重复解释因子）
    add("daily_wick_scale", "trend", (_num(daily_bias.get("wick_scale")) or 1.0) - 1.0,
        _w("daily_wick_scale", 1.0), "日线影线缩放（ohlc_factors.bias）", on_extent=0.25)
    add("daily_mean_reversion", "ma", _safe_div(_num(daily_bias.get("mean_reversion_pct")), 1.2),
        _w("daily_mean_reversion", 1.0), "日线均值回归拉力（ohlc_factors.bias）",
        on_drift=0.20, on_conf=-0.02)

    # 不可量化因子：只作用波动缩放与置信度折扣
    vol_mult = _num(adaptation.get("volatility_multiplier")) or 1.0
    discount = _num(adaptation.get("confidence_discount")) or 0.0
    extent *= vol_mult
    conf -= discount
    items.append({
        "key": "market_adaptation", "category": "context",
        "value": round(vol_mult - 1.0, 4), "weight": 1.0,
        "contribution": round(vol_mult - 1.0, 4),
        "detail": "不可量化因子适配（波动缩放 + 置信度折扣，不改价格）",
    })

    bias = {
        "extent_scale": round(_clamp(extent, *EXTENT_SCALE_BOUNDS), 3),
        "close_drift_pct": round(_clamp(drift, *CLOSE_DRIFT_BOUNDS), 4),
        "confidence_delta": round(_clamp(conf, *CONFIDENCE_DELTA_BOUNDS), 3),
        "volatility_multiplier": round(vol_mult, 3),
        "confidence_discount": round(discount, 3),
        "support": _num(candle.get("swing_low")) or _num(candle.get("realized_low")),
        "resistance": _num(candle.get("swing_high")) or _num(candle.get("realized_high")),
    }
    return bias, items


# ---------------------------------------------------------------------------
# 对外：一次性计算（无状态）与增量引擎（有状态）
# ---------------------------------------------------------------------------

def compute_intraday_factors(
    tick: Optional[Mapping[str, Any]],
    *,
    daily_bars: Optional[Iterable[Any]] = None,
    daily_factors: Optional[Mapping[str, Any]] = None,
    context: Optional[Mapping[str, Any]] = None,
    micro_bars: Optional[Sequence[Mapping[str, Any]]] = None,
    weights: Optional[Mapping[str, float]] = None,
) -> Dict[str, Any]:
    """从一条实时行情计算「五类既有因子 + 日内衍生特征 + bias + 市场适配」。

    纯计算：不取数、不落库、不抛错。``daily_factors`` 可由调用方传入已缓存的
    ``compute_technical_factors`` 结果（推荐，日内热路径零日线重算）；未传且给了
    ``daily_bars`` 时才现场算一次。
    """
    started = time.perf_counter()
    t = dict(tick or {})
    # 兼容实时行情的两种字段名
    if t.get("last") is None:
        t["last"] = t.get("price")
    if t.get("open") is None:
        t["open"] = t.get("open_price")
    daily = dict(daily_factors or {})
    if not daily and daily_bars is not None:
        daily = compute_technical_factors(daily_bars)
    if not daily.get("available"):
        daily = {}
    progress = _clamp(_num(t.get("progress")) if t.get("progress") is not None
                      else _num(t.get("session_progress")) or 0.0, 0.0, 1.0)
    micro = list(micro_bars or [])

    intraday = {
        "ma": _intraday_ma(t, daily),
        "bollinger": _intraday_bollinger(t, daily),
        "volume": _intraday_volume(t, daily, progress),
        "candle": _intraday_candle(t, daily),
        "trend": _intraday_trend(t, daily, progress, micro),
    }
    adaptation = market_adaptation(context)
    bias, contributions = _bias_from_factors(intraday, daily, adaptation, weights)
    hints = (daily.get("dimension_hints") or {})
    return {
        "available": bool(_pos(t.get("last")) is not None),
        "schema_version": SCHEMA_VERSION,
        "compute_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "categories": {
            "ma": daily.get("ma") or {}, "bollinger": daily.get("bollinger") or {},
            "volume": daily.get("volume") or {}, "candle": daily.get("candle") or {},
            "trend": daily.get("trend") or {},
        },
        "daily_available": bool(daily),
        "daily_bias": daily.get("bias") or {},
        "intraday": intraday,
        "bias": bias,
        "contributions": contributions,
        "dimension_hints": {
            "trend": hints.get("trend", "neutral"),
            "momentum": hints.get("momentum", "neutral"),
            "volume": hints.get("volume", "unknown"),
            "volatility": hints.get("volatility", "normal"),
        },
        "market_adaptation": adaptation,
        "progress": round(progress, 4),
    }


class IntradayFactorEngine:
    """增量式日内特征引擎：按分钟桶环形缓冲，``update`` 与 ``snapshot`` 均 O(1)。

    日线五类因子按 ``trade_date`` 缓存（日切才重算），因此 8 秒级热路径上
    不做任何全序列重算 / IO / 模型推理；``snapshot`` 只处理当前分钟桶与
    若干标量状态。异常 tick 被拒绝并计数，绝不影响行情返回。
    """

    def __init__(self, *, outlier_pct: float = DEFAULT_OUTLIER_PCT,
                 capacity: int = RING_CAPACITY) -> None:
        self.outlier_pct = max(0.5, float(outlier_pct))
        self._buckets: Deque[Dict[str, Any]] = deque(maxlen=max(8, int(capacity)))
        self._daily: Dict[str, Any] = {}
        self._daily_date: str = ""
        self._weights: Dict[str, float] = {}
        self._context: Dict[str, Any] = {}
        self._last_valid: Optional[float] = None
        self._rejected = 0
        self._updates = 0
        self._last_compute_ms = 0.0

    def set_daily_bars(self, bars: Optional[Iterable[Any]], trade_date: str = "") -> None:
        """日切 / 首次时重算五类日线因子；同一交易日重复调用直接跳过。"""
        key = str(trade_date or "")[:10]
        if key and key == self._daily_date and self._daily:
            return
        self._daily = compute_technical_factors(bars)
        self._daily_date = key

    def set_context(self, context: Optional[Mapping[str, Any]]) -> None:
        self._context = dict(context or {})

    def set_weights(self, weights: Optional[Mapping[str, float]]) -> None:
        self._weights = dict(weights or {})

    def _minute_key(self, tick: Mapping[str, Any]) -> str:
        stamp = str(tick.get("updated_at") or tick.get("timestamp") or "")
        return stamp[:16] if len(stamp) >= 16 else stamp

    def update(self, tick: Optional[Mapping[str, Any]]) -> bool:
        """喂一条实时行情；返回是否接纳（异常 / 缺价则拒绝，不污染因子）。"""
        if not tick:
            return False
        last = _pos(tick.get("last")) or _pos(tick.get("price"))
        if last is None:
            self._rejected += 1
            return False
        if self._last_valid is not None:
            jump = abs(last / self._last_valid - 1.0) * 100.0
            if jump > self.outlier_pct:
                self._rejected += 1
                return False
        self._last_valid = last
        self._updates += 1
        key = self._minute_key(tick)
        bucket = {
            "minute": key, "last": last,
            "high": _pos(tick.get("high")) or last,
            "low": _pos(tick.get("low")) or last,
            "volume": _pos(tick.get("volume")),
            "amount": _pos(tick.get("amount")),
        }
        # 同一分钟桶覆盖更新（不重放历史）：O(1)
        if self._buckets and self._buckets[-1]["minute"] == key and key:
            prev = self._buckets[-1]
            bucket["volume"] = bucket["volume"] or prev["volume"]
            bucket["amount"] = bucket["amount"] or prev["amount"]
            bucket["high"] = max(prev["high"], bucket["high"])
            bucket["low"] = min(prev["low"], bucket["low"])
            self._buckets[-1] = bucket
        else:
            self._buckets.append(bucket)
        return True

    def snapshot(self, tick: Optional[Mapping[str, Any]] = None,
                 progress: float = 0.0) -> Dict[str, Any]:
        """输出当前特征快照（O(1) 计算 + 一次纯函数折算）。"""
        started = time.perf_counter()
        t = dict(tick or {})
        if not t and self._buckets:
            b = self._buckets[-1]
            t = {"last": b["last"], "high": b["high"], "low": b["low"],
                 "volume": b["volume"], "amount": b["amount"]}
        t["progress"] = _clamp(progress, 0.0, 1.0)
        micro = list(self._buckets)
        result = compute_intraday_factors(
            t, daily_factors=self._daily or None, context=self._context or None,
            micro_bars=micro, weights=self._weights or None,
        )
        result["engine"] = {
            "ticks_seen": self._updates,
            "buckets": len(self._buckets),
            "rejected_ticks": self._rejected,
            "daily_cached": bool(self._daily),
            "daily_date": self._daily_date or None,
            "incremental": True,
            "compute_ms": round((time.perf_counter() - started) * 1000.0, 3),
        }
        self._last_compute_ms = result["engine"]["compute_ms"]
        return result


# ---------------------------------------------------------------------------
# 前端既有契约适配（toCamelCase 递归转换，故此处保持 snake_case）
# ---------------------------------------------------------------------------

def build_technical_context(snapshot: Mapping[str, Any], *,
                            as_of: Optional[str] = None) -> Dict[str, Any]:
    """产出 ``JiayiTechnicalContext``：五类因子压成可读信号 + 置信度 + 校准量。"""
    if not snapshot.get("available"):
        return {"available": False, "reason": "实时因子不可用"}
    intra, bias = snapshot.get("intraday") or {}, snapshot.get("bias") or {}
    daily = snapshot.get("daily_bias") or {}
    signals: List[str] = []
    ma, boll, vol, trend = (intra.get(k) or {} for k in ("ma", "bollinger", "volume", "trend"))
    if ma.get("confirmed"):
        signals.append("均线同侧确认")
    elif ma.get("confirmed") is False:
        signals.append("现价与均价背离")
    if boll.get("state") == "expansion":
        signals.append("布林开口")
    elif boll.get("state") == "squeeze":
        signals.append("布林收口")
    if vol.get("divergence") and vol["divergence"] != "none":
        signals.append("量价背离")
    ratio = _num(vol.get("projected_ratio_5d"))
    if ratio is not None and ratio >= 1.5:
        signals.append("放量")
    elif ratio is not None and ratio <= 0.7:
        signals.append("缩量")
    if _num(trend.get("realized_range_vs_atr")) is not None \
            and float(trend["realized_range_vs_atr"]) >= 1.0:
        signals.append("振幅超 ATR")
    adaptation = snapshot.get("market_adaptation") or {}
    signals.extend(adaptation.get("flags") or [])
    conf = _clamp(0.52 + (_num(bias.get("confidence_delta")) or 0.0)
                  - (_num(adaptation.get("confidence_discount")) or 0.0), 0.05, 0.95)
    return {
        "available": True,
        "reason": None,
        "source": "intraday_realtime_factors",
        "bars": (snapshot.get("engine") or {}).get("ticks_seen"),
        "as_of": as_of,
        "generated_at": None,
        "confidence": round(conf, 3),
        "range_regime": ("振幅放大" if (_num(bias.get("extent_scale")) or 1.0) > 1.1
                         else "振幅收敛" if (_num(bias.get("extent_scale")) or 1.0) < 0.9
                         else "振幅常态"),
        "signals": signals,
        "pattern": None,
        "sentiment": None,
        "calibration": {
            "amplitude_multiplier": round(_num(bias.get("extent_scale")) or 1.0, 3),
            "directional_bias": round(_num(bias.get("close_drift_pct")) or 0.0, 4) / 100.0,
            "close_bias_pct": round(_num(daily.get("mean_reversion_pct")) or 0.0, 4),
            "reason": "五大类日线因子 + 日内衍生特征 + 不可量化因子适配（有界折算）",
        },
    }


def build_forecast_context(
    snapshot: Mapping[str, Any], *,
    prior: Optional[Mapping[str, Any]] = None,
    prediction: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """产出 ``JiayiForecastContext.ensemble`` 五层证据链（prior / technical / industry / market / path）。

    权重是**可迭代**的（``set_weights`` / 校准层可更新），但 ML 放大开关恒为 False：
    与 §10.11 结论一致，日内不做 ML 驱动的方向放大。
    """
    if not snapshot.get("available"):
        return {"ensemble": {"available": False, "label": "实时证据链不可用", "regime": "mixed",
                             "score": None, "raw_score": None, "confidence": 0,
                             "coverage": None, "agreement": None, "dispersion": None,
                             "weights": {}, "evidence": [], "summary": "实时因子不可用"}}
    adaptation = snapshot.get("market_adaptation") or {}
    bias = snapshot.get("bias") or {}
    intra = snapshot.get("intraday") or {}
    hints = snapshot.get("dimension_hints") or {}
    contributions = snapshot.get("contributions") or []

    # 五层证据：分数统一到 [-1, 1]
    technical = _clamp((_num(bias.get("close_drift_pct")) or 0.0) / 0.8, -1.0, 1.0)
    market_ctx = adaptation.get("market") or {}
    industry_ctx = adaptation.get("industry") or {}
    market_score = _clamp((_num(market_ctx.get("index_change_pct")) or 0.0) / 3.0, -1.0, 1.0)
    industry_score = _clamp((_num(industry_ctx.get("change_pct")) or 0.0) / 4.0, -1.0, 1.0)
    pred_close, prev_close = _pos((prediction or {}).get("close")), _pos((prediction or {}).get("prev_close"))
    prior_score = _clamp(_safe_div(_pct(pred_close, prev_close), 3.0) or 0.0, -1.0, 1.0) \
        if (pred_close and prev_close) else 0.0
    path_score = _clamp((_num((intra.get("trend") or {}).get("momentum_from_open_pct")) or 0.0) / 3.0,
                        -1.0, 1.0)
    weights = {
        "prior": 0.20, "technical": 0.35, "industry": 0.10, "market": 0.10, "path": 0.25,
    }
    raw = {
        "prior": prior_score, "technical": technical, "industry": industry_score,
        "market": market_score, "path": path_score,
    }
    layer_cn = {"prior": "固定预测", "technical": "技术因子", "industry": "行业",
                "market": "大盘", "path": "日内路径"}
    evidence = [{
        "key": key, "layer": layer_cn[key], "score": round(raw[key], 3),
        "weight": weights[key], "contribution": round(raw[key] * weights[key], 4),
        "available": True,
        "detail": ("来自固定预测四价" if key == "prior" else
                   "五大类因子 + 日内衍生特征折算" if key == "technical" else
                   "板块联动（只调制波动与置信度）" if key == "industry" else
                   "大盘联动（只调制波动与置信度）" if key == "market" else
                   "开盘→现价动量与微趋势"),
    } for key in weights]
    score = sum(item["contribution"] for item in evidence)
    scores = [item["score"] for item in evidence]
    agreement = sum(1 for s in scores if s * score > 0) / len(scores) if score else 0.5
    dispersion = max(scores) - min(scores)
    discount = _num(adaptation.get("confidence_discount")) or 0.0
    confidence = _clamp(0.55 * agreement + 0.25 * (1 - min(1.0, dispersion / 2))
                        + (_num(bias.get("confidence_delta")) or 0.0) - discount, 0.05, 0.95)
    regime = "risk_off" if (market_ctx.get("regime") == "risk_off" or score <= -0.2) else (
        "risk_on" if score >= 0.2 else "mixed")
    label = {"risk_on": "偏多共振", "risk_off": "偏空谨慎", "mixed": "分歧震荡"}[regime]
    return {
        "market": {"available": bool(market_ctx), "index_change_pct": market_ctx.get("index_change_pct"),
                   "regime": market_ctx.get("regime"), "label": market_ctx.get("label"),
                   "up_ratio_pct": market_ctx.get("up_ratio_pct")},
        "industry": {"available": bool(industry_ctx), "change_pct": industry_ctx.get("change_pct"),
                     "relative_strength_pct": industry_ctx.get("relative_strength_pct")},
        "technical": build_technical_context(snapshot),
        "ensemble": {
            "available": True, "label": label, "regime": regime,
            "score": round(score, 4), "raw_score": round(score, 4),
            "confidence": round(confidence, 3),
            "coverage": round(sum(1 for e in evidence if e["available"]) / len(evidence), 2),
            "agreement": round(agreement, 3), "dispersion": round(dispersion, 3),
            "weights": weights, "evidence": evidence,
            "dominant_signal": max(evidence, key=lambda e: abs(e["contribution"])),
            "summary": "五层证据链（日内技术因子主导；不可量化层只调制波动/置信度，不改价格）",
            "calibration": {
                "amplitude_multiplier": round(_num(bias.get("extent_scale")) or 1.0, 3),
                "directional_bias": round(score, 4),
                "close_bias_pct": round(_num(bias.get("close_drift_pct")) or 0.0, 4),
                "reason": "由实时因子 bias 与不可量化适配层折算",
            },
        },
        "contributions": contributions,
        "dimension_hints": hints,
    }
