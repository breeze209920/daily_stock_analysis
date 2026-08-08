# -*- coding: utf-8 -*-
"""
做T动态分析与未来涨跌预测融合模块（Kronos 驱动版）

职责：
将 Kronos 预测结果摘要（时序预测）与 实时技术盘口指标（VWAP/RSI/量比/振幅/均线）
融合，输出可执行的做T决策：方向（正T/反T/观望）、关键价位（低吸/高抛/目标/止损）、
可行性评分与风控红线。

设计原则：
1. 空间门槛优先——预测日内振幅不足 2.5% 直接禁止做T，避免手续费磨损。
2. 预测动能（胜率/跳空/方向）与 实时盘口（VWAP 偏离/RSI/量比/振幅）双向校验，
   方向一致才给高评分。
3. 置信度/离散度门控——预测不可靠时整体降权，宁可观望。
4. 所有关键价位均为确定性计算（VWAP ± 比例），可直接落地执行，不依赖大模型自由发挥。
"""

from typing import Dict, Any, Optional


def _f(x: Any, default: float = 0.0) -> float:
    try:
        value = float(x)
    except (TypeError, ValueError):
        return default
    return value if value == value else default  # NaN → default


def _round2(x: float) -> float:
    return round(x, 2)


def _ma_alignment(ma5: float, ma10: float, ma20: float) -> str:
    """均线排列判断：多头 / 空头 / 粘合 / 无序"""
    if ma5 > ma10 > ma20 > 0:
        return "多头排列"
    if 0 < ma5 < ma10 < ma20:
        return "空头排列"
    if ma5 > 0 and ma10 > 0 and ma20 > 0:
        spread = max(ma5, ma10, ma20) - min(ma5, ma10, ma20)
        if spread <= max(ma20 * 0.005, 0.01):
            return "均线粘合"
    return "无序排列"


def fuse_taot_signals(
    kronos_summary: Dict[str, Any],
    realtime_technical: Dict[str, Any],
    market_sentiment: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    融合时序预测与日内技术面，生成可执行的做T方案。

    Args:
        kronos_summary: Kronos 预测统计字典，期望字段：
            next_day_gap_pct / max_intraday_amplitude_pct / up_ratio / direction /
            confidence / dispersion_pct / pred_max_close / pred_min_close / last_close
        realtime_technical: 实时/最新技术面字典，期望字段：
            current_price / vwap / rsi / volume_ratio / intraday_amplitude_pct /
            change_pct / ma5 / ma10 / ma20 / market_phase
        market_sentiment: 大盘/板块情绪（可选，期望 phase/score 等字段）。

    Returns:
        做T方案字典：taot_score / direction / suggestion / reason / key_levels /
        metrics_used / risk_threshold
    """
    # ── 1. 提取预测指标 ──────────────────────────────────────────────
    next_day_gap = _f(kronos_summary.get("next_day_gap_pct"), 0.0)
    pred_amp = _f(kronos_summary.get("max_intraday_amplitude_pct"), 0.0)
    up_ratio = _f(kronos_summary.get("up_ratio"), 50.0)
    direction = str(kronos_summary.get("direction") or "unknown")
    confidence = _f(kronos_summary.get("confidence"), 50.0)
    dispersion = _f(kronos_summary.get("dispersion_pct"), 0.0)
    last_close = _f(kronos_summary.get("last_close"), 0.0)
    pred_max = _f(kronos_summary.get("pred_max_close"), 0.0)
    pred_min = _f(kronos_summary.get("pred_min_close"), 0.0)

    # ── 2. 提取技术指标（缺失时降级默认，不影响主流程）───────────────
    price = _f(realtime_technical.get("current_price"), last_close)
    vwap = _f(realtime_technical.get("vwap"), 0.0)
    rsi = _f(realtime_technical.get("rsi"), 50.0)
    volume_ratio = _f(realtime_technical.get("volume_ratio"), 0.0)
    actual_amp = _f(realtime_technical.get("intraday_amplitude_pct"), 0.0)
    change_pct = _f(realtime_technical.get("change_pct"), 0.0)
    ma5 = _f(realtime_technical.get("ma5"), 0.0)
    ma10 = _f(realtime_technical.get("ma10"), 0.0)
    ma20 = _f(realtime_technical.get("ma20"), 0.0)

    if price <= 0:
        price = last_close
    # VWAP 缺失时用 OHLC 估计，仍缺失则退回现价（偏离 0，融合保持中性）
    if vwap <= 0:
        vwap = price
    effective_amp = max(pred_amp, actual_amp)

    # ── 3. 空间门槛（做T必要条件）────────────────────────────────────
    if 0 < effective_amp < 2.5:
        return {
            "taot_score": 0,
            "direction": "none",
            "suggestion": "严禁做T",
            "reasons": [
                f"预测日内振幅仅 {pred_amp:.2f}%（实况 {actual_amp:.2f}%）",
                "空间不足以覆盖手续费与滑点",
            ],
            "reason": (
                f"预测日内振幅仅 {pred_amp:.2f}%（实况 {actual_amp:.2f}%），"
                "空间不足以覆盖手续费与滑点，禁止做T。"
            ),
            "key_levels": _build_levels(
                direction="none", price=price, vwap=vwap, amp=effective_amp,
            ),
            "metrics_used": _metrics_used(
                kronos_summary=kronos_summary,
                realtime_technical=realtime_technical,
                price=price, vwap=vwap, rsi=rsi, effective_amp=effective_amp,
            ),
            "risk_threshold": "N/A",
        }

    # ── 4. 综合评分（基准 50）────────────────────────────────────────
    score = 50.0
    reasons: list[str] = []

    # 4.1 预测动能
    if up_ratio > 60:
        score += 12
        reasons.append(f"预测胜率 {up_ratio:.0f}% 偏多")
    elif up_ratio < 40:
        score -= 12
        reasons.append(f"预测胜率 {up_ratio:.0f}% 偏空")
    else:
        reasons.append(f"预测多空分歧（胜率 {up_ratio:.0f}%）")

    if next_day_gap > 1.0:
        score += 8
        reasons.append(f"预计次日高开 {next_day_gap:.2f}%，可持仓至尾盘")
    elif next_day_gap < -1.0:
        score -= 8
        reasons.append(f"预计次日低开 {next_day_gap:.2f}%，日内尽早平仓")

    # 4.2 当前价在预测区间内的位置（区间上沿→反T胜率高，下沿→正T胜率高）
    if pred_max > pred_min > 0 and last_close > 0:
        range_pct = (pred_max - pred_min) / last_close * 100
        mid = (pred_max + pred_min) / 2
        if range_pct >= 3:
            if price >= pred_max * 0.99:
                score -= 10
                reasons.append("现价已至预测上沿，冲高回落风险大")
            elif price <= pred_min * 1.01:
                score += 10
                reasons.append("现价贴近预测下沿，低吸性价比高")
            elif price > mid:
                score -= 4
                reasons.append("现价位于预测区间中上部")
            else:
                score += 4
                reasons.append("现价位于预测区间中下部")

    # 4.3 实时盘口偏离
    vwap_dev = (price - vwap) / vwap * 100 if vwap > 0 else 0.0
    if vwap_dev < -1.5 and rsi < 35:
        score += 15
        reasons.append(f"低于均价 {vwap_dev:.2f}% 且 RSI={rsi:.0f} 超跌，反弹概率高")
    elif vwap_dev > 1.5 and rsi > 65:
        score -= 15
        reasons.append(f"高于均价 {vwap_dev:.2f}% 且 RSI={rsi:.0f} 超买，回落概率高")
    elif vwap_dev < -0.8:
        score += 6
        reasons.append(f"低于均价 {vwap_dev:.2f}%，正T倾向")
    elif vwap_dev > 0.8:
        score -= 6
        reasons.append(f"高于均价 {vwap_dev:.2f}%，反T倾向")

    # 4.4 量能配合（无量不做T）
    if volume_ratio >= 2.0:
        score += 8
        reasons.append(f"量比 {volume_ratio:.1f} 放量，波动可交易")
    elif volume_ratio >= 1.5:
        score += 5
        reasons.append(f"量比 {volume_ratio:.1f} 温和放量")
    elif 0 < volume_ratio < 0.6:
        score -= 8
        reasons.append(f"量比 {volume_ratio:.1f} 萎缩，空间难打开")

    # 4.5 趋势结构（均线排列）
    alignment = _ma_alignment(ma5, ma10, ma20)
    if alignment == "多头排列":
        score += 6
        reasons.append("均线多头排列，正T顺势")
    elif alignment == "空头排列":
        score -= 6
        reasons.append("均线空头排列，只做反T不接飞刀")
    elif alignment == "均线粘合":
        reasons.append("均线粘合，方向未明")

    # 4.6 实况振幅修正
    if 0 < actual_amp < 1.0:
        score -= 10
        reasons.append(f"实况振幅仅 {actual_amp:.2f}%，空间不足")
    elif actual_amp >= 4.0:
        score += 5
        reasons.append(f"实况振幅 {actual_amp:.2f}%，波动活跃")

    # 4.7 预测可靠性门控（置信度/离散度降权）
    reliability_note = None
    if confidence > 0 and confidence < 50:
        score *= 0.9
        reliability_note = f"置信度仅 {confidence:.0f}%，整体降权"
    if dispersion > 8:
        score *= 0.95
        reliability_note = (reliability_note + "；" if reliability_note else "") + \
            f"样本离散度 {dispersion:.1f}%，不确定性大"
    if reliability_note:
        reasons.append(reliability_note)

    score = max(0.0, min(100.0, score))

    # ── 5. 结论生成 ──────────────────────────────────────────────────
    if score >= 65:
        direction_label = "正T (先低吸后高抛)"
        suggestion = "适合做正T"
        reason = "预测动能与盘口位置共振偏多，先低吸后高抛，尾盘视次日跳空决定是否留仓。"
    elif score <= 35:
        direction_label = "反T (先高抛后低吸)"
        suggestion = "适合做反T"
        reason = "预测动能与盘口位置共振偏空，冲高先高抛，回落至均价附近再接回。"
    else:
        direction_label = "观望"
        suggestion = "观望为主"
        reason = "预测动能与技术面分歧或信号微弱，做T胜率/赔率均不理想，管住双手。"
    if direction in ("up", "down"):
        reason += f"（Kronos 方向判定：{direction}）"

    key_levels = _build_levels(direction=direction_label, price=price, vwap=vwap, amp=effective_amp)

    return {
        "taot_score": round(score, 1),
        "direction": direction_label,
        "suggestion": suggestion,
        "reason": reason,
        "reasons": reasons,
        "key_levels": key_levels,
        "metrics_used": _metrics_used(
            kronos_summary=kronos_summary,
            realtime_technical=realtime_technical,
            price=price, vwap=vwap, rsi=rsi, effective_amp=effective_amp,
        ),
        "risk_threshold": key_levels["stop_loss"],
    }


def _build_levels(
    direction: str,
    price: float,
    vwap: float,
    amp: float,
) -> Dict[str, float]:
    """
    确定性关键价位计算：
      - 正T：低吸=现价下方 1%，接回=均价，目标=均价上方 min(1.5%, 振幅/4)，止损=低吸-1.5%
      - 反T：高抛=现价上方 1%，接回=均价下方 1.5%，目标=接回位，止损=高抛+2%
      - 观望/none：仅给均价与观察位，不给执行价
    """
    amp = max(amp, 2.5)
    if direction.startswith("正T"):
        entry_low = _round2(price * 0.99)
        entry_high = _round2(vwap)
        target = _round2(vwap * (1 + min(0.015, amp / 4 / 100)))
        stop = _round2(entry_low * 0.985)
        return {
            "vwap": _round2(vwap),
            "entry_low": entry_low,
            "entry_high": entry_high,
            "target_price": target,
            "stop_loss": stop,
        }
    if direction.startswith("反T"):
        buy_back = _round2(vwap * 0.985)
        sell_high = _round2(price * 1.01)
        target = _round2(buy_back)
        stop = _round2(sell_high * 1.02)
        return {
            "vwap": _round2(vwap),
            "entry_low": None,
            "entry_high": None,
            "sell_high": sell_high,
            "buy_back": buy_back,
            "target_price": target,
            "stop_loss": stop,
        }
    return {
        "vwap": _round2(vwap),
        "entry_low": _round2(min(price, vwap) * 0.99),
        "entry_high": _round2(max(price, vwap) * 1.01),
        "target_price": _round2(vwap),
        "stop_loss": _round2(price * 0.97),
    }


def _metrics_used(
    kronos_summary: Dict[str, Any],
    realtime_technical: Dict[str, Any],
    price: float,
    vwap: float,
    rsi: float,
    effective_amp: float,
) -> Dict[str, Any]:
    """汇总本次融合使用的全部指标（供大模型与前端展示）。"""
    return {
        "pred_up_ratio": _f(kronos_summary.get("up_ratio"), 50.0),
        "pred_direction": str(kronos_summary.get("direction") or "unknown"),
        "pred_next_day_gap_pct": _f(kronos_summary.get("next_day_gap_pct"), 0.0),
        "pred_intraday_amplitude_pct": _f(kronos_summary.get("max_intraday_amplitude_pct"), 0.0),
        "pred_confidence": _f(kronos_summary.get("confidence"), 50.0),
        "pred_dispersion_pct": _f(kronos_summary.get("dispersion_pct"), 0.0),
        "realtime_price": price,
        "realtime_vwap": vwap,
        "realtime_rsi": rsi,
        "realtime_volume_ratio": _f(realtime_technical.get("volume_ratio"), 0.0),
        "realtime_intraday_amplitude_pct": _f(
            realtime_technical.get("intraday_amplitude_pct"), 0.0
        ),
        "realtime_change_pct": _f(realtime_technical.get("change_pct"), 0.0),
        "effective_amplitude_pct": effective_amp,
        "market_phase": str(realtime_technical.get("market_phase") or "unknown"),
    }
