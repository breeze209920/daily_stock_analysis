# -*- coding: utf-8 -*-
"""
Kronos 多维度预测剧本引擎（Prediction Scenario）
==================================================

在模型预测之上融合专业市场见解，生成结构化“预测剧本”：

- key_levels：确定性支撑 / 压力位（近期高低点、MA20、预测区间上沿/下沿）
- scenarios：基准 / 乐观 / 悲观 三情景，各自目标价与触发条件、概率
- advice：方向偏好（偏多/偏空/震荡）与操作倾向（正T/反T/观望）
- reliability：可靠期限、共识度、市场状态与解读提示

设计约束：
- 纯确定性逻辑（pandas/numpy），不依赖 torch，可离线单测。
- 输入与 ForecastService.forecast_klines 的输出对齐，字段缺失时降级。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.utils.data_processing import safe_float


_SENTIMENT_BASE = {
    "up": 0.30,
    "down": 0.30,
    "range": 0.25,
}


def _support_resistance(df: pd.DataFrame, last_close: float) -> Dict[str, List[float]]:
    """从历史 K 线提取确定性支撑 / 压力位。"""
    supports: List[float] = []
    resistances: List[float] = []
    if df is not None and not df.empty and last_close > 0:
        closes = df["close"].tail(60)
        lows = df["low"].tail(60) if "low" in df.columns else closes
        highs = df["high"].tail(60) if "high" in df.columns else closes
        if len(lows) >= 10:
            supports.append(round(float(np.nanquantile(lows, 0.05)), 2))
            supports.append(round(float(lows.tail(20).min()), 2))
            resistances.append(round(float(np.nanquantile(highs, 0.95)), 2))
            resistances.append(round(float(highs.tail(20).max()), 2))
        ma20 = closes.rolling(20).mean().iloc[-1]
        if np.isfinite(ma20) and ma20 > 0:
            if ma20 < last_close:
                supports.append(round(float(ma20), 2))
            else:
                resistances.append(round(float(ma20), 2))
    # 去重排序
    return {
        "support": sorted(set(s for s in supports if s > 0), reverse=True)[:3],
        "resistance": sorted(set(r for r in resistances if r > 0))[:3],
    }


def _pred_bounds(predicted_data: List[Dict[str, Any]], last_close: float) -> Dict[str, float]:
    """预测区间上沿/下沿（优先 95% 带宽末端，退化到点路径极值）。"""
    highs: List[float] = []
    lows: List[float] = []
    for bar in predicted_data:
        up95 = safe_float(bar.get("upper_bound_95"), 0.0)
        lo95 = safe_float(bar.get("lower_bound_95"), 0.0)
        close = safe_float(bar.get("close"), 0.0)
        if up95 > 0:
            highs.append(up95)
        if lo95 > 0:
            lows.append(lo95)
        if close > 0:
            highs.append(close)
            lows.append(close)
    if not highs:
        return {"pred_high": last_close, "pred_low": last_close}
    return {
        "pred_high": round(float(np.max(highs)), 2),
        "pred_low": round(float(np.min(lows)), 2),
    }


def _scenarios(
    summary: Dict[str, Any],
    key_levels: Dict[str, List[float]],
    prob_up: Optional[float],
    consensus: Optional[float],
    last_close: float,
) -> List[Dict[str, Any]]:
    """三情景构建：基准（点路径）+ 乐观（上沿）+ 悲观（下沿）。"""
    base_close = safe_float(summary.get("pred_final_close"), last_close)
    pred_high = safe_float(summary.get("pred_max_close"), key_levels["pred_high"])
    pred_low = safe_float(summary.get("pred_min_close"), key_levels["pred_low"])
    direction = str(summary.get("direction") or "range")

    up_prob = prob_up if prob_up is not None else _SENTIMENT_BASE.get(direction, 0.25)
    down_prob = 1.0 - up_prob
    base_prob = max(0.2, min(0.5, 1.0 - up_prob - down_prob))
    up_prob = max(0.05, up_prob - base_prob / 2)
    down_prob = max(0.05, down_prob - base_prob / 2)
    # 归一化
    total = base_prob + up_prob + down_prob
    base_prob, up_prob, down_prob = base_prob / total, up_prob / total, down_prob / total

    consensus_note = ""
    if consensus is not None:
        if consensus >= 70:
            consensus_note = "多因子共识强"
        elif consensus >= 50:
            consensus_note = "多因子共识中性"
        else:
            consensus_note = "多因子共识分歧"

    scenarios = [
        {
            "tag": "base",
            "label": "基准情景",
            "prob": round(base_prob * 100, 0),
            "target": round(base_close, 2),
            "desc": f"沿预测中点路径运行，终值约 {base_close:.2f}（{summary.get('pred_change_pct', '--')}%）。",
        },
        {
            "tag": "bull",
            "label": "乐观情景",
            "prob": round(up_prob * 100, 0),
            "target": round(max(pred_high, base_close), 2),
            "desc": f"放量突破压力位后向上拓展，目标 {max(pred_high, base_close):.2f}（预测上沿）。",
        },
        {
            "tag": "bear",
            "label": "悲观情景",
            "prob": round(down_prob * 100, 0),
            "target": round(min(pred_low, base_close), 2),
            "desc": f"跌破支撑后向下寻底，目标 {min(pred_low, base_close):.2f}（预测下沿）。",
        },
    ]
    if consensus_note:
        scenarios.append({"tag": "note", "label": "共识解读", "prob": None, "target": None, "desc": consensus_note})
    return scenarios


# 情景建议是否输出可执行交易动作（低吸 / 高抛 / 减仓 / 接回等）。
# 2026-10-07 置 False：1 日回测显示次日方向 / 动作无预测力，故情景卡不再给出交易动作建议。
# bias（偏多 / 偏空 / 震荡）作为情景形态描述仍保留，结构化字段 advice 不删除。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原文案。
INCLUDE_SCENARIO_TRADING_ACTION = False


def _advice(
    direction: str,
    consensus: Optional[float],
    profit_ratio: Optional[float],
    last_close: float,
    pred_high: float,
    pred_low: float,
    action_label: Optional[str] = None,
) -> Dict[str, Any]:
    """方向偏好与操作倾向（与做T融合同口径）。"""
    direction = direction if direction in ("up", "down", "range") else "range"
    score = consensus if consensus is not None else 50.0
    if action_label == "逢低买入":
        bias = "偏多"
        action = "逢低买入：等待回踩支撑确认后分批低吸"
    elif action_label == "逢高抛出":
        bias = "偏空"
        action = "逢高抛出：反弹至预测上沿或压力位优先减仓"
    elif action_label == "震荡观望":
        bias = "震荡"
        action = "观望：等待次日开盘量价和关键价位确认"
    elif direction == "up":
        bias = "偏多"
        action = "正T偏好：回踩支撑低吸，反弹预测上沿高抛"
    elif direction == "down":
        bias = "偏空"
        action = "反T偏好：冲高预测上沿先高抛，回落接回"
    else:
        bias = "震荡"
        action = "观望：区间操作，高抛低吸不做趋势仓"

    # 交易动作文案已于 2026-10-07 下线（见 INCLUDE_SCENARIO_TRADING_ACTION）
    if not INCLUDE_SCENARIO_TRADING_ACTION:
        action = "观望：次日方向 / 动作经回测无预测力，本情景仅供研究参考"

    reason_parts = (
        [f"预测方向{bias}"]
        if INCLUDE_SCENARIO_TRADING_ACTION
        else ["次日方向 / 动作经回测无预测力"]
    )
    if consensus is not None:
        reason_parts.append(f"共识评分 {consensus:.0f}")
    if profit_ratio is not None and profit_ratio >= 1.2:
        reason_parts.append(f"期望盈亏比 {profit_ratio:.2f}（盈亏比尚可）")
    elif profit_ratio is not None and profit_ratio < 0.8:
        reason_parts.append(f"期望盈亏比仅 {profit_ratio:.2f}（风险大于机会）")
    reason_parts.append(f"参考区间 {pred_low:.2f} ~ {pred_high:.2f}")

    return {
        "bias": bias,
        "action": action,
        "score": round(score, 1),
        "reason": "；".join(reason_parts),
        "range": {"low": round(pred_low, 2), "high": round(pred_high, 2)},
    }


def build_prediction_scenario(
    *,
    df: Optional[pd.DataFrame],
    predicted_data: List[Dict[str, Any]],
    summary: Dict[str, Any],
    quality: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    构建多维度预测剧本。

    Args:
        df: 历史日线 DataFrame（可为 None，降级为仅用预测区间）
        predicted_data: forecast_klines 的 predicted_data 列表
        summary: forecast_klines 的 summary 字典
        quality: forecast_klines 的 quality 字典（可选）

    Returns:
        dict: key_levels / scenarios / advice / reliability
    """
    last_close = safe_float(summary.get("last_close"), 0.0)
    if last_close <= 0 and df is not None and not df.empty:
        last_close = float(df["close"].iloc[-1])

    # 1. 确定性关键价位
    levels_sr = _support_resistance(df, last_close)
    pred_b = _pred_bounds(predicted_data, last_close)
    key_levels = {
        "support": levels_sr["support"],
        "resistance": levels_sr["resistance"],
        "pred_high": pred_b["pred_high"],
        "pred_low": pred_b["pred_low"],
        "vwap_est": round((pred_b["pred_high"] + pred_b["pred_low"] + last_close) / 3, 2),
    }

    # 2. 上行概率（预测段整体均值）
    probs = [safe_float(b.get("prob_up"), 0.0) for b in predicted_data if b.get("prob_up") is not None]
    prob_up = round(float(np.mean(probs)), 3) if probs else None

    # 3. 可靠性信息
    consensus = None
    if quality:
        consensus = quality.get("consensus_score")
        if consensus is None:
            consensus = quality.get("adjusted_confidence")
    reliable_horizon = int(quality.get("reliable_horizon") or 0) if quality else 0

    # 4. 三情景
    scenarios = _scenarios(
        summary=summary,
        key_levels=key_levels,
        prob_up=prob_up,
        consensus=consensus,
        last_close=last_close,
    )

    # 5. 建议倾向
    advice = _advice(
        direction=str(summary.get("next_day_direction") or summary.get("direction") or "range"),
        consensus=consensus,
        profit_ratio=summary.get("expected_profit_ratio"),
        last_close=last_close,
        pred_high=key_levels["pred_high"],
        pred_low=key_levels["pred_low"],
        action_label=summary.get("next_day_action_label"),
    )

    reliability = {
        "reliable_horizon": reliable_horizon,
        "consensus_score": round(consensus, 1) if consensus is not None else None,
        "market_regime": (quality or {}).get("market_regime"),
        "regime_risk_level": (quality or {}).get("regime_risk_level"),
        "data_source": (quality or {}).get("data_source"),
        "note": "可靠期限内方向信号可信度较高；超过可靠期限不确定性显著放大，仅作区间参考。",
    }

    return {
        "key_levels": key_levels,
        "scenarios": scenarios,
        "advice": advice,
        "reliability": reliability,
    }
