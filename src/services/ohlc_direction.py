# -*- coding: utf-8 -*-
"""次日方向信号层：把「方向判断」从「四价精度预测」里独立出来（纯计算）。

为什么要独立
==============
``build_ohlc_forecast`` 的漂移经过 ``drift_damping=0.35`` 收敛，是为**收盘 MAPE**
最优标定的（v1 2.233% → v2 1.388%）。用「为精度收敛过的收盘价反推涨跌方向」
去评估方向能力，本质是口径错配：方向命中率≈51%，且堆技术因子打分在训练段
（2241 步）拿到的优势在样本外（2189 步）几乎全部反转。

实证标定（``data/quant_lab/bars/*.csv`` 8 只 / 5080 步 walk-forward，切分 2025-07-24）
====================================================================================
* 长期基准：次日上涨率 47.09%，「恒定看跌」命中 52.91% —— 单一 51% 的命中率
  其实**低于**不做任何判断的基线；
* 单因子 IC 最高仅 0.032（ret5d），IC 加权组合训练 51.76% / 样本外 50.85%，
  弃权阈值越高样本外越差 → 堆因子做次日方向分类是过拟合，不做；
* 两段**同向稳定**的错配：``signal_score >= 66`` 的高分区间，训练上涨率 46.81%、
  样本外 46.11%，而推理倾向把四价推向看涨，命中仅 47.19% / 46.14%（稳定劣势）；
* 两段**同向稳定**的优势：``near_swing_low`` 贴近前低，命中 55.07% / 55.01%；
  布林低位（%B<=0.23）51.78% / 55.88%、MA20 负偏离 52.95% / 56.26%；
* 对上述高分区做「反向校准」：训练 50.07→51.72%、样本外 52.49→54.41%，
  100% 覆盖、两段同向；仅做弃权则是 73% 覆盖 / 54.59%。

因此本层**只做状态校准 + 置信度分层**，不堆因子打分、不伪造高置信度、不改四价，
并显式输出 ``abstain`` / ``actionable`` 供上层决定是否按方向行动。

输出的 ``probability`` 是**经验频率的有界映射**，不是模型置信度，见 ``evidence``。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Dict, List, Optional

from src.utils.numbers import finite_float as _num

SCHEMA_VERSION = 1

# ── 实证标定常量（改这些值必须重跑 scripts/test_direction_calibration.py 复核） ──
HIGH_SCORE_THRESHOLD = 66.0        # KLinePredictor 评分的高分区下界（训练段 Q3）
LOW_BOLL_PCT_B = 0.23               # 布林 %B 低位（训练段 Q1）
LOW_MA20_DEVIATION_PCT = -2.47      # MA20 偏离低位（训练段 Q1）
BASE_UP_RATE = 0.4709               # 长期次日上涨率（4430 个有效方向日）
HIGH_SCORE_UP_RATE = 0.465         # 高分区两段上涨率均值
LOW_ZONE_HIT_RATE = 0.550          # 低位/超跌状态两段命中率均值
# 高分区校准后的两段命中率均值（(51.72 + 54.41) / 2）
CALIBRATED_HIGH_SCORE_HIT_RATE = 0.5307

# 概率映射上限：方向信号是弱信号，不允许包装成「高确定性」
PROBABILITY_CAP = 0.62
PROBABILITY_FLOOR = 0.38
# 置信度低于此值标记 abstain（默认不触发，保留给更保守的上层策略）
ABSTAIN_CONFIDENCE_FLOOR = 0.40


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def build_direction_signal(
    forecast: Optional[Mapping[str, Any]] = None,
    *,
    mode: str = "on",
) -> Dict[str, Any]:
    """从预测回执生成独立的次日方向信号。

    Args:
        forecast: ``build_ohlc_forecast`` 的完整回执（需含 ``change_pct``、
            ``factors``、``reasoning``、``confidence``）；也可只给最小字段，
            缺失时按中性退化为「四价隐含方向」，不抛错、不伪造。
        mode: ``"on"``（默认）启用状态校准与置信分层；``"off"`` 逐字段退回
            「四价隐含方向」的旧行为，用于 A/B 与回滚。

    Returns:
        含 ``label`` / ``label_cn`` / ``probability`` / ``confidence`` /
        ``abstain`` / ``actionable`` / ``calibration`` / ``evidence`` 的字典。
    """
    data = forecast or {}
    mode = str(mode or "on").strip().lower()
    change = _num(data.get("change_pct")) or 0.0
    if change == 0.0:
        # 校准开启时收盘按 0.15 收缩，微小漂移更容易在分位舍入成 0：回退到未舍入的
        # 生效漂移，避免「模型看涨但四舍五入为平」被误读成看跌。校准关闭时保持旧口径。
        calibration = data.get("price_calibration")
        if isinstance(calibration, Mapping) and calibration.get("mode") == "on":
            change = _num(calibration.get("applied_drift_pct")) or 0.0
    base_label = "up" if change > 0 else "down"
    factors = data.get("factors") or {}
    reasoning = data.get("reasoning") or {}
    signals = (factors.get("signals") or {}) if isinstance(factors, Mapping) else {}
    bollinger = (factors.get("bollinger") or {}) if isinstance(factors, Mapping) else {}
    ma = (factors.get("ma") or {}) if isinstance(factors, Mapping) else {}

    score = _num(reasoning.get("score"))
    pct_b = _num(bollinger.get("pct_b"))
    dev20 = _num(ma.get("ma20_deviation_pct"))
    near_swing_low = bool(signals.get("near_swing_low"))

    low_zone = bool(
        near_swing_low
        or (pct_b is not None and pct_b <= LOW_BOLL_PCT_B)
        or (dev20 is not None and dev20 <= LOW_MA20_DEVIATION_PCT)
    )
    high_score_zone = bool(score is not None and score >= HIGH_SCORE_THRESHOLD)
    # 低位/超跌本身是两段稳定的优势状态，不需要反转校准，避免把一个稳定
    # 子集也一起翻掉（对照 C8 分层：低位组校准后命中反而下降）。
    reversal_risk = bool(mode != "off" and high_score_zone and not low_zone)

    reasons: List[str] = []
    if high_score_zone:
        reasons.append(
            f"推理评分 {score:.0f} 处于高分区（>={HIGH_SCORE_THRESHOLD:.0f}）："
            "两段实证显示看涨外推在此区间系统性失效"
        )
    if low_zone:
        reasons.append("价格处于低位/超跌状态：该状态两段方向命中率稳定在 55% 左右")
    if not reasons:
        reasons.append("无稳定状态证据：沿用四价隐含方向，置信度按中性处理")

    label = "down" if reversal_risk else base_label
    if reversal_risk:
        reasons.append("反向校准：高分区看涨外推已收敛为偏空，避免追涨错配")

    # 经验频率 → 有界概率：弱信号不允许包装成高确定性
    if reversal_risk:
        empirical = CALIBRATED_HIGH_SCORE_HIT_RATE
    elif low_zone:
        empirical = LOW_ZONE_HIT_RATE
    elif high_score_zone:
        empirical = 1.0 - HIGH_SCORE_UP_RATE
    else:
        # 中性区用「恒定看跌」基线略作收缩，不给任何额外优势声明
        empirical = _clamp(1.0 - BASE_UP_RATE, 0.5, PROBABILITY_CAP)
    probability = round(_clamp(0.5 + (empirical - 0.5) * 0.55, PROBABILITY_FLOOR, PROBABILITY_CAP), 3)

    # 置信度：以四价置信度分为底，只做有界修正；状态证据清晰才小幅加分
    base_confidence = _num((data.get("confidence") or {}).get("score")) or 0.45
    delta = 0.0
    if low_zone:
        delta += 0.05
    if reversal_risk:
        delta -= 0.08
    if high_score_zone and low_zone:
        delta -= 0.03
    confidence_score = round(_clamp(base_confidence * 0.55 + 0.25 + delta, 0.30, 0.72), 3)
    if confidence_score >= 0.58:
        confidence_level = "中"
    elif confidence_score >= ABSTAIN_CONFIDENCE_FLOOR:
        confidence_level = "低"
    else:
        confidence_level = "低"

    abstain = bool(mode != "off" and confidence_score < ABSTAIN_CONFIDENCE_FLOOR)
    # 高分区已校准为偏空，但「按方向下单」仍不建议：方向可用、行动不可用
    actionable = bool(not abstain and not reversal_risk and confidence_level != "低")

    return {
        "schema_version": SCHEMA_VERSION,
        "available": True,
        "mode": "off" if mode == "off" else "on",
        "label": "neutral" if abstain else label,
        "label_cn": "观望" if abstain else ("偏多" if label == "up" else "偏空"),
        "base_label": base_label,
        "base_label_cn": "偏多" if base_label == "up" else "偏空",
        "probability": probability,
        "confidence": {"level": confidence_level, "score": confidence_score},
        "abstain": abstain,
        "actionable": actionable,
        "calibration": {
            "applied": bool(reversal_risk or low_zone),
            "state": (
                "high_score_reversal" if reversal_risk
                else ("low_zone" if low_zone else "neutral")
            ),
            "reversal_risk": reversal_risk,
            "low_zone": low_zone,
            "high_score_zone": high_score_zone,
            "score": round(score, 2) if score is not None else None,
            "boll_pct_b": pct_b,
            "ma20_deviation_pct": dev20,
            "reasons": reasons,
        },
        "evidence": {
            "base_up_rate_pct": round(BASE_UP_RATE * 100, 2),
            "always_down_hit_rate_pct": round((1 - BASE_UP_RATE) * 100, 2),
            "empirical_hit_rate_pct": round(empirical * 100, 2),
            "note": "概率为经验频率的有界映射，不是模型置信度；训练段因子优势在样本外普遍反转，故不堆因子打分",
        },
    }
