# -*- coding: utf-8 -*-
"""预测 OHLC 的传统技术因子层（纯计算、无 pandas/numpy 依赖、不取数不落库）。

口径刻意与仓库既有因子实现**对齐**，避免同一指标出现多套数值：

===========================  ==================================================
本模块                       对齐来源
===========================  ==================================================
MA 斜率 ``(ma[-1]-ma[-3])/2`` ``src.core.factors.trend_factors.TrendFactorProvider``
多头/空头排列判定             同上（bullish / bearish / consolidating）
布林 20,2 且 std ``ddof=0``   ``src.core.factors.volatility_factors``
ATR(14) Wilder 递推            ``src.utils.indicators.atr``（canonical）
量比 / 均量比                  ``src.core.factors.volume_price_factors``
===========================  ==================================================

覆盖五类传统技术因子（规则策略可直接消费）：

1. **均线类**：MA5/10/20/30、价格差值与偏离度、斜率、多头/空头排列；
2. **布林带**：%B 位置、带宽、收口/开口信号、触碰上下轨；
3. **量能**：MA5V/MA10V、量比、放量/缩量、量价背离（价涨量缩、价跌量增）；
4. **K 线形态**：实体、上下影线、近期高低点（前低 / 前高，即支撑阻力）；
5. **趋势**：N 日收益率、ATR 与波动率。

除原始因子外，还输出 ``bias``：把因子折算成预测 OHLC 可直接使用的一组
**有界调整量**（均值回归拉力、漂移衰减、影线缩放、置信度修正），以及
``dimension_hints``（趋势/动量/量能/波动四维提示，与 ``src.quant_lab.strength``
的维度命名对齐）。预测模块只消费 ``bias``，不重复解释因子。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Dict, Iterable, List, Optional, Sequence

SCHEMA_VERSION = 1

# 因子窗口（与既有因子库保持一致）
MA_PERIODS = (5, 10, 20, 30)
BOLL_PERIOD = 20
BOLL_K = 2.0
ATR_PERIOD = 14
VOL_PERIODS = (5, 10, 20)
SWING_LOOKBACK = 20
RETURN_PERIODS = (1, 3, 5, 10, 20)

# 判定阈值
SQUEEZE_PERCENTILE = 0.25   # 带宽处于近 20 期分位 25% 以下 = 收口
EXPANSION_RATIO = 1.5       # 带宽 / 近 20 期带宽均值 >= 1.5 = 开口
TOUCH_PCT_B_UPPER = 0.95
TOUCH_PCT_B_LOWER = 0.05
VOLUME_SURGE_RATIO = 1.5
VOLUME_SHRINK_RATIO = 0.7


def _num(value: Any) -> Optional[float]:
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


def normalize_ohlcv(bars: Optional[Iterable[Any]]) -> List[Dict[str, float]]:
    """抽取有效 OHLCV 行；四价缺一丢弃，volume 缺失/非法/为负按 0（不伪造成交量）。

    本函数是 OHLC 归一化的唯一实现（``ohlc_forecast._normalize_bars`` 直接委托于此），
    口径：四价缺一或 close<=0 丢弃；volume 非有限/负数归零，其余字段原样保留。
    热路径（walk-forward / 批量预测每次 600+ 根）：dict 行直接 ``get`` + 内联
    有限性校验，避免逐字段函数调用与 ``isinstance`` 协议检查。
    """
    normalized: List[Dict[str, float]] = []
    isfinite = math.isfinite
    for bar in bars or []:
        if type(bar) is dict:
            open_ = bar.get("open")
            high = bar.get("high")
            low = bar.get("low")
            close = bar.get("close")
        else:
            open_ = _field(bar, "open")
            high = _field(bar, "high")
            low = _field(bar, "low")
            close = _field(bar, "close")
        if open_ is None or high is None or low is None or close is None:
            continue
        try:
            open_f = float(open_)
            high_f = float(high)
            low_f = float(low)
            close_f = float(close)
        except (TypeError, ValueError):
            continue
        if not (isfinite(open_f) and isfinite(high_f) and isfinite(low_f) and isfinite(close_f)):
            continue
        if close_f <= 0:
            continue
        volume = bar.get("volume") if type(bar) is dict else _field(bar, "volume")
        try:
            volume_f = float(volume) if volume is not None and not isinstance(volume, bool) else 0.0
        except (TypeError, ValueError):
            volume_f = 0.0
        if not isfinite(volume_f) or volume_f < 0:
            volume_f = 0.0
        normalized.append({
            "open": open_f, "high": high_f, "low": low_f, "close": close_f,
            "volume": volume_f,
        })
    return normalized


def _sma(values: Sequence[float], period: int) -> Optional[float]:
    if len(values) < period or period <= 0:
        return None
    return sum(values[-period:]) / period


def _stdev_p(values: Sequence[float]) -> float:
    """总体标准差（ddof=0，与布林带 canonical 口径一致）。"""
    n = len(values)
    if n == 0:
        return 0.0
    mean = sum(values) / n
    return math.sqrt(sum((item - mean) ** 2 for item in values) / n)


def _wilder_atr(bars: Sequence[Dict[str, float]], period: int = ATR_PERIOD) -> Optional[float]:
    """Wilder ATR：首个 ATR 为前 period 根 TR 均值，之后逐根平滑递推。"""
    if len(bars) < period + 1:
        return None
    true_ranges: List[float] = []
    for index in range(1, len(bars)):
        bar = bars[index]
        prev_close = bars[index - 1]["close"]
        true_ranges.append(max(
            bar["high"] - bar["low"],
            abs(bar["high"] - prev_close),
            abs(bar["low"] - prev_close),
        ))
    if len(true_ranges) < period:
        return None
    atr_value = sum(true_ranges[:period]) / period
    for value in true_ranges[period:]:
        atr_value = (atr_value * (period - 1) + value) / period
    return atr_value


def _slope(closes: Sequence[float], period: int) -> Optional[float]:
    """均线斜率：近 3 个均值点、2 根跨度的每根平均变化（与 trend_factors 一致）。"""
    if len(closes) < period + 2:
        return None
    ma_last = _sma(closes, period)
    ma_prev = _sma(closes[:-2], period)
    if ma_last is None or ma_prev is None:
        return None
    return (ma_last - ma_prev) / 2.0


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(value, digits)


def compute_technical_factors(
    bars: Optional[Iterable[Any]], *, pre_normalized: bool = False,
) -> Dict[str, Any]:
    """从 OHLCV 日线计算传统技术因子快照 + 预测可用的有界 ``bias``。

    数据不足时按可用窗口尽力计算，绝不抛错、不伪造价格；``available`` 表示
    是否有足够样本（>= 2 根）产出最小可用因子集。

    ``pre_normalized=True`` 表示调用方（如 ``ohlc_forecast``）已用同一口径
    归一过 OHLCV，跳过重复归一化——纯性能优化，输出逐字段一致。
    """
    normalized = list(bars or []) if pre_normalized else normalize_ohlcv(bars)
    if len(normalized) < 2:
        return {"available": False, "schema_version": SCHEMA_VERSION,
                "bars_used": len(normalized), "reason": "日线不足 2 根"}

    closes = [bar["close"] for bar in normalized]
    volumes = [bar["volume"] for bar in normalized]
    last = normalized[-1]
    close = last["close"]

    factors: Dict[str, Any] = {
        "available": True,
        "schema_version": SCHEMA_VERSION,
        "bars_used": len(normalized),
        "ma": _ma_factors(closes, close),
        "bollinger": _bollinger_factors(closes, last),
        "volume": _volume_factors(normalized, closes, volumes),
        "candle": _candle_factors(normalized),
        "trend": _trend_factors(normalized, closes),
    }
    factors["signals"] = _signals(factors)
    factors["dimension_hints"] = _dimension_hints(factors)
    factors["bias"] = _bias(factors, close)
    return factors


def _ma_factors(closes: Sequence[float], close: float) -> Dict[str, Any]:
    mas: Dict[str, Optional[float]] = {}
    diffs: Dict[str, Optional[float]] = {}
    deviations: Dict[str, Optional[float]] = {}
    slopes: Dict[str, Optional[float]] = {}
    for period in MA_PERIODS:
        value = _sma(closes, period)
        key = f"ma{period}"
        mas[key] = _round(value, 2)
        diffs[key] = _round(None if value is None else close - value, 2)
        deviations[key] = _round(None if value is None or value <= 0 else (close / value - 1) * 100)
        slopes[key] = _round(_slope(closes, period), 4)

    ma5, ma10, ma20, ma30 = (mas.get(f"ma{p}") for p in (5, 10, 20, 30))
    if None not in (ma5, ma10, ma20) and ma5 > ma10 > ma20 > 0:
        alignment, alignment_cn = "bullish", "多头排列"
    elif None not in (ma5, ma10, ma20) and 0 < ma5 < ma10 < ma20:
        alignment, alignment_cn = "bearish", "空头排列"
    else:
        alignment, alignment_cn = "consolidating", "交织震荡"

    return {
        "values": mas,
        "price_diff": diffs,
        "deviation_pct": deviations,
        "slope": slopes,
        "alignment": alignment,
        "alignment_cn": alignment_cn,
        "ma20_deviation_pct": deviations.get("ma20"),
    }


def _bollinger_factors(closes: Sequence[float], last: Dict[str, float]) -> Dict[str, Any]:
    """布林 20,2（总体标准差），含 %B / 带宽 / 收口开口 / 触轨。"""
    # 样本不足时也必须给全字段：_signals / _dimension_hints 与前端都按同一套键读取。
    empty = {"available": False, "pct_b": None, "bandwidth_pct": None,
             "bandwidth_percentile": None, "upper": None, "mid": None,
             "lower": None, "std": None, "state": "unknown",
             "state_cn": "unknown", "touched": None, "touched_cn": None}
    if len(closes) < BOLL_PERIOD:
        return empty

    window = closes[-BOLL_PERIOD:]
    mid = sum(window) / BOLL_PERIOD
    std = _stdev_p(window)
    upper, lower = mid + BOLL_K * std, mid - BOLL_K * std
    width = upper - lower
    close, high, low = last["close"], last["high"], last["low"]
    pct_b = (close - lower) / width if width > 0 else 0.5
    bandwidth_pct = width / mid * 100 if mid > 0 else 0.0

    # 近 20 期带宽序列：用滚动窗口重算，判定收口（低分位）与开口（相对均值扩张）
    widths: List[float] = []
    if len(closes) >= BOLL_PERIOD + 19:
        for offset in range(20):
            sample = closes[len(closes) - BOLL_PERIOD - offset: len(closes) - offset]
            widths.append(4.0 * _stdev_p(sample))  # 2*K*std
    current_width = 4.0 * std
    if widths:
        lower_count = sum(1 for item in widths if item <= current_width)
        percentile = lower_count / len(widths)
        mean_width = sum(widths) / len(widths)
        squeeze = percentile <= SQUEEZE_PERCENTILE
        expansion = mean_width > 0 and current_width >= EXPANSION_RATIO * mean_width
    else:
        percentile = None
        mean_width = None
        squeeze = False
        expansion = False
    state = "expansion" if expansion else ("squeeze" if squeeze else "normal")

    # 触轨：%B 位置或当日高/低实际触及轨
    if (high >= upper > 0) or pct_b >= TOUCH_PCT_B_UPPER:
        touched = "upper"
    elif (low <= lower and lower > 0) or pct_b <= TOUCH_PCT_B_LOWER:
        touched = "lower"
    else:
        touched = None

    return {
        "available": True,
        "upper": round(upper, 2), "mid": round(mid, 2), "lower": round(lower, 2),
        "std": round(std, 3),
        "pct_b": round(pct_b, 3),
        "bandwidth_pct": round(bandwidth_pct, 3),
        "bandwidth_percentile": _round(percentile, 3),
        "state": state,
        "state_cn": {"squeeze": "布林收口", "expansion": "布林开口", "normal": "带宽正常"}[state],
        "touched": touched,
        "touched_cn": {"upper": "触碰上轨", "lower": "触碰下轨"}.get(touched),
    }


def _volume_factors(
    bars: Sequence[Dict[str, float]], closes: Sequence[float], volumes: Sequence[float],
) -> Dict[str, Any]:
    """量能：MA5V/MA10V/MA20V、量比、放量/缩量、量价背离。"""
    has_volume = sum(volumes) > 0
    mas: Dict[str, Optional[float]] = {}
    for period in VOL_PERIODS:
        mas[f"ma{period}v"] = _round(_sma(volumes, period), 2)
    ma5v, ma10v = mas.get("ma5v"), mas.get("ma10v")
    vol = volumes[-1]
    ratio_5 = vol / ma5v if (ma5v and ma5v > 0) else None
    ratio_10 = vol / ma10v if (ma10v and ma10v > 0) else None

    if ratio_5 is None:
        state, state_cn = "unknown", "无量能数据"
    elif ratio_5 >= VOLUME_SURGE_RATIO:
        state, state_cn = "surge", "放量"
    elif ratio_5 <= VOLUME_SHRINK_RATIO:
        state, state_cn = "shrink", "缩量"
    else:
        state, state_cn = "normal", "量能平稳"

    # 量价背离：价涨量缩（上攻乏力）/ 价跌量增（抛压放大）
    divergence, divergence_cn = "none", "无明显量价背离"
    if len(bars) >= 6 and has_volume:
        ret = (closes[-1] / closes[-6] - 1) * 100 if closes[-6] > 0 else 0.0
        base_vol = sum(volumes[-6:-1]) / 5
        recent_vol = sum(volumes[-3:]) / 3
        vol_trend = (recent_vol / base_vol - 1) if base_vol > 0 else 0.0
        if ret >= 1.0 and vol_trend <= -0.15:
            divergence, divergence_cn = "price_up_volume_down", "价涨量缩（上攻乏力）"
        elif ret <= -1.0 and vol_trend >= 0.15:
            divergence, divergence_cn = "price_down_volume_up", "价跌量增（抛压放大）"

    return {
        "available": has_volume,
        "last": round(vol, 2),
        "ma": mas,
        "ratio_5d": _round(ratio_5, 3),
        "ratio_10d": _round(ratio_10, 3),
        "state": state,
        "state_cn": state_cn,
        "divergence": divergence,
        "divergence_cn": divergence_cn,
    }


def _candle_factors(bars: Sequence[Dict[str, float]]) -> Dict[str, Any]:
    """K 线形态：实体/上下影线、近期高低点（前低 / 前高）。"""
    last = bars[-1]
    rng = last["high"] - last["low"]
    body_pct = (last["close"] - last["open"]) / max(last["open"], 0.01) * 100
    upper_wick = last["high"] - max(last["open"], last["close"])
    lower_wick = min(last["open"], last["close"]) - last["low"]
    upper_pct = upper_wick / rng * 100 if rng > 0 else 0.0
    lower_pct = lower_wick / rng * 100 if rng > 0 else 0.0

    window = bars[-SWING_LOOKBACK:]
    swing_low = min(bar["low"] for bar in window)
    swing_high = max(bar["high"] for bar in window)
    close = last["close"]

    return {
        "body_pct": round(body_pct, 3),
        "upper_wick_pct": round(upper_pct, 3),
        "lower_wick_pct": round(lower_pct, 3),
        "range_pct": round(rng / close * 100, 3) if close > 0 else 0.0,
        "swing_lookback": len(window),
        "swing_low": round(swing_low, 2),
        "swing_high": round(swing_high, 2),
        "distance_to_low_pct": round((close / swing_low - 1) * 100, 3) if swing_low > 0 else None,
        "distance_to_high_pct": round((1 - close / swing_high) * 100, 3) if swing_high > 0 else None,
    }


def _trend_factors(
    bars: Sequence[Dict[str, float]], closes: Sequence[float],
) -> Dict[str, Any]:
    """趋势：N 日收益率、Wilder ATR(14)、收益率波动率。"""
    returns: Dict[str, Optional[float]] = {}
    for period in RETURN_PERIODS:
        if len(closes) > period and closes[-1 - period] > 0:
            returns[f"ret{period}d_pct"] = round((closes[-1] / closes[-1 - period] - 1) * 100, 3)
        else:
            returns[f"ret{period}d_pct"] = None

    atr14 = _wilder_atr(bars, ATR_PERIOD)
    atr_pct = (atr14 / closes[-1] * 100) if (atr14 is not None and closes[-1] > 0) else None

    # 收益率波动率（近 20 根日收益率标准差，年化不在此做，保持日频口径）
    daily_returns = []
    for index in range(max(1, len(closes) - 20), len(closes)):
        if closes[index - 1] > 0:
            daily_returns.append((closes[index] / closes[index - 1] - 1) * 100)
    vol_pct = _stdev_p(daily_returns) if len(daily_returns) >= 5 else None

    return {
        "returns_pct": returns,
        "atr14": _round(atr14, 2),
        "atr_pct": _round(atr_pct, 3),
        "realized_vol_pct": _round(vol_pct, 3),
    }


def _signals(factors: Mapping[str, Any]) -> Dict[str, Any]:
    """派生信号标签：把五类因子压成一组规则策略可直接消费的标记。"""
    ma, boll = factors["ma"], factors["bollinger"]
    volume, candle, trend = factors["volume"], factors["candle"], factors["trend"]
    return {
        "ma_alignment": ma["alignment"],
        "ma_alignment_cn": ma["alignment_cn"],
        "boll_state": boll.get("state", "unknown"),
        "boll_state_cn": boll.get("state_cn") or "unknown",
        "boll_touched": boll.get("touched"),
        "boll_touched_cn": boll.get("touched_cn"),
        "volume_state": volume["state"],
        "volume_state_cn": volume["state_cn"],
        "volume_divergence": volume["divergence"],
        "volume_divergence_cn": volume["divergence_cn"],
        "near_swing_low": bool(
            candle["distance_to_low_pct"] is not None and candle["distance_to_low_pct"] <= 3.0
        ),
        "near_swing_high": bool(
            candle["distance_to_high_pct"] is not None and candle["distance_to_high_pct"] <= 3.0
        ),
        "atr_pct": trend["atr_pct"],
        "return_5d_pct": trend["returns_pct"].get("ret5d_pct"),
    }


def _dimension_hints(factors: Mapping[str, Any]) -> Dict[str, str]:
    """四维提示，命名与 ``src.quant_lab.strength`` 的 DIMENSIONS 对齐。"""
    ma, boll = factors["ma"], factors["bollinger"]
    volume = factors["volume"]
    boll_pct_b = boll.get("pct_b")
    if ma["alignment"] == "bullish":
        trend = "bullish"
    elif ma["alignment"] == "bearish":
        trend = "bearish"
    else:
        trend = "neutral"
    if boll_pct_b is None:
        momentum = "neutral"
    elif boll_pct_b >= 0.8:
        momentum = "overbought"
    elif boll_pct_b <= 0.2:
        momentum = "oversold"
    else:
        momentum = "neutral"
    return {
        "trend": trend,
        "momentum": momentum,
        "volume": volume["state"],
        "volatility": boll["state"],
    }


def _bias(factors: Mapping[str, Any], close: float) -> Dict[str, Any]:
    """把因子折算成预测 OHLC 可直接使用的一组**有界**调整量。

    设计目标是抑制「动量 + 推理倾向」的线性外推过冲（walk-forward 显示该外推
    使收盘 MAPE 劣于「照抄昨日」），同时不抹掉清晰趋势：

    - ``mean_reversion_pct``：只在超买/超卖、触轨、量价背离、贴近前高/前低时
      给出反向拉力（%），中性时恒为 0；
    - ``drift_damping``：外推衰减系数（0.2~0.55），结构性收敛后由因子小幅调制，
      背离/收口/超买超卖时进一步降低（见下方实证注释）；
    - ``wick_scale``：影线缩放（0.7~1.35），由布林带宽、收口/开口与 ATR 决定；
    - ``confidence_delta``：多因子共振时提升、背离时压低的置信度修正（-0.2~0.2）；
    - ``support`` / ``resistance``：近期前低 / 前高，供区间约束使用。
    """
    ma, boll = factors["ma"], factors["bollinger"]
    volume, candle, trend = factors["volume"], factors["candle"], factors["trend"]
    signals = factors["signals"]
    pct_b = boll.get("pct_b")
    dev20 = ma.get("ma20_deviation_pct")
    atr_pct = trend.get("atr_pct")

    # 1. 均值回归拉力：以 ATR% 为尺，只在极端位置给出，避免把趋势票硬拉回头
    scale = _clamp(atr_pct or 1.5, 0.5, 6.0) / 100.0  # 转成小数比例
    pull = 0.0
    if pct_b is not None:
        if pct_b >= 0.9:
            pull -= 0.18
        elif pct_b <= 0.1:
            pull += 0.18
        elif pct_b >= 0.8:
            pull -= 0.08
        elif pct_b <= 0.2:
            pull += 0.08
    if dev20 is not None:
        # 相对 MA20 偏离超过 1 个 ATR 才追加回归（dev20 与 atr_pct 同为 %）
        if atr_pct and atr_pct > 0:
            excess = (abs(dev20) - atr_pct) / atr_pct
            if excess > 0:
                pull += -math.copysign(min(0.16, 0.06 * excess), dev20)
    if boll.get("touched") == "upper":
        pull -= 0.06
    elif boll.get("touched") == "lower":
        pull += 0.06
    if signals["near_swing_high"]:
        pull -= 0.05
    elif signals["near_swing_low"]:
        pull += 0.05
    if volume["divergence"] == "price_up_volume_down":
        pull -= 0.08
    elif volume["divergence"] == "price_down_volume_up":
        pull += 0.08
    # 清晰排列时削弱回归，避免与趋势对抗
    if ma["alignment"] in ("bullish", "bearish"):
        pull *= 0.55
    mean_reversion_pct = round(_clamp(pull * scale * 100, -1.2, 1.2), 4)

    # 2. 漂移衰减：结构性收敛 + 因子小幅调制。
    # walk-forward A/B（8 只真实日线 / 5080 步）实证：「动量 + 推理倾向」的
    # 方向外推方向命中率≈50%（等同抛硬币），线性放大只会让收盘 MAPE 劣于
    # 「照抄昨日」；且「趋势/量能共振时放开外推」的对照组反而更差。因此基准
    # 直接收敛到 0.35，因子只做 ±0.1 量级的条件调制，不再放开到 1.0。
    damping = 0.35
    if ma["alignment"] == "consolidating":
        damping -= 0.06
    if volume["divergence"] != "none":
        damping -= 0.08
    if boll["state"] == "squeeze":
        damping -= 0.04
    if pct_b is not None and (pct_b >= 0.85 or pct_b <= 0.15):
        damping -= 0.05
    if volume["state"] == "shrink":
        damping -= 0.03
    if ma["alignment"] in ("bullish", "bearish") and volume["state"] == "surge" \
            and volume["divergence"] == "none":
        damping += 0.08
    if boll["state"] == "expansion" and ma["alignment"] != "consolidating":
        damping += 0.04
    drift_damping = round(_clamp(damping, 0.2, 0.55), 3)

    # 3. 影线缩放：开口放大、收口收窄；波动率过高时不再继续扩张
    wick_scale = 1.0
    if boll["state"] == "expansion":
        wick_scale += 0.22
    elif boll["state"] == "squeeze":
        wick_scale -= 0.20
    if atr_pct is not None:
        if atr_pct > 4.5:
            wick_scale -= 0.12
        elif atr_pct < 1.0:
            wick_scale += 0.08
    wick_scale = round(_clamp(wick_scale, 0.7, 1.35), 3)

    # 4. 置信度修正：趋势/量能/波动三者状态一致时加分，背离时减分
    delta = 0.0
    if ma["alignment"] == "bullish" and volume["state"] == "surge":
        delta += 0.06
    elif ma["alignment"] == "bearish" and volume["state"] == "surge":
        delta -= 0.04
    if volume["divergence"] != "none":
        delta -= 0.12
    if boll["state"] == "squeeze":
        delta -= 0.06
    if pct_b is not None and (pct_b >= 0.9 or pct_b <= 0.1):
        delta -= 0.05
    confidence_delta = round(_clamp(delta, -0.2, 0.2), 3)

    return {
        "mean_reversion_pct": mean_reversion_pct,
        "drift_damping": drift_damping,
        "wick_scale": wick_scale,
        "confidence_delta": confidence_delta,
        "support": candle["swing_low"],
        "resistance": candle["swing_high"],
    }
