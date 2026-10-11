# -*- coding: utf-8 -*-
"""次日四价融合：Kronos 原始首根 bar + 多维市场支持 + 新闻动态。

设计原则（2026-10-10 与用户对齐）：

1. Kronos 原始首根 bar 是**价格先验**，不做路径收缩、不做全局 shrink、不锚定开盘；
2. 多维市场分只做**方向支持修正**，且必须排除「预测面」以避免与 Kronos 重复计分；
3. 新闻动态按净影响（-1..1）参与，无新闻时按 0 处理并记录覆盖情况；
4. 修正幅度以 ATR% 为量纲，权重 λ 为**临时保守值**，等三个交易日样本回测后再分 regime 拟合；
5. 融合只改展示口径，`model_raw_*` / `calibrated_*` / `raw_*` 全部保留作为对照与回滚。

⚠️ 重要（勿删）：本模块是融合方案的核心入口；旧的校准链路（service.py 的
`_calibrate_prediction_path` / `NEXT_DAY_*` 与快照 `calibrated_*`）必须保留并列，
不得删除或改写历史语义。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

# 融合权重：保守起步，回测后再分 regime 拟合（见 docs/CHANGELOG 或后续报告）。
FUSION_MARKET_WEIGHT = 0.6
FUSION_NEWS_WEIGHT = 0.4
# ATR 修正系数：combined_support × λ × ATR% 即最终收益修正幅度。
FUSION_ATR_LAMBDA = 0.3
# 无新闻/无波动时的最小 ATR 保护，避免修正幅度退化为 0。
MIN_ATR_PCT = 0.5


def _num(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN guard


def compute_market_support(dimensions: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从非预测维度合成方向支持分：>0 支持上涨，<0 支持下跌，范围 [-1, 1]。

    只取 technical / capital / fundamental 三个维度，**排除 prediction**：
    prediction 维度本身就是 Kronos 输出，若纳入会造成同一信号重复计分。
    """
    dims = dimensions or {}
    scores = []
    used = []
    for key in ("technical", "capital", "fundamental"):
        score = _num((dims.get(key) or {}).get("score"))
        if score is not None:
            scores.append(score)
            used.append(key)
    if not scores:
        return {"support": 0.0, "avg_score": None, "used": used, "coverage": 0.0}
    avg = sum(scores) / len(scores)
    support = max(-1.0, min(1.0, (avg - 50.0) / 50.0))
    return {
        "source": "jiayi_dimensions",
        "support": round(support, 4),
        "avg_score": round(avg, 2),
        "used": used,
        "coverage": round(len(scores) / 3.0, 3),
    }


def compute_comprehensive_support(
    comprehensive: Optional[Dict[str, Any]],
    baseline_score: float = 50.0,
) -> Dict[str, Any]:
    """把「多维综合研判统一合同」映射为方向支持分（带覆盖/置信门控）。

    ⚠️ 重要：只消费 `comprehensive_analysis_service` 产出的合同，不重算底层指标。
    - `overall.score`（0-100）→ 相对 `baseline_score` 的方向支持 [-1,1]
      （快照侧装配的合同绝对水平不可比，默认按当日候选池均值中心化，
      避免缺维造成的系统性偏空）
    - `overall.coverage` / `overall.confidence` → 门控权重
    - `recommendation.hard_vetoes` → 交给 `fuse_next_day` 做上行上限（不是线性扣分）
    """
    payload = comprehensive or {}
    overall = payload.get("overall") if isinstance(payload.get("overall"), dict) else {}
    score = _num(overall.get("score"))
    coverage = _num(overall.get("coverage")) or 0.0
    confidence = str(overall.get("confidence") or "low").strip().lower()
    recommendation = payload.get("recommendation") if isinstance(payload.get("recommendation"), dict) else {}
    hard_vetoes = [str(x) for x in (recommendation.get("hard_vetoes") or [])]
    if score is None:
        return {
            "source": "comprehensive", "used": False, "support": 0.0, "gated_support": 0.0,
            "score": None, "coverage": round(coverage, 4), "confidence": confidence,
            "gate": 0.0, "hard_vetoes": hard_vetoes,
        }
    baseline = float(baseline_score) if baseline_score is not None else 50.0
    base = max(-1.0, min(1.0, (score - baseline) / 50.0))
    if confidence == "low" or coverage < 0.45:
        gate = 0.0
    elif confidence == "high" and coverage >= 0.85:
        gate = 1.0
    else:
        gate = max(0.0, min(1.0, coverage))
    return {
        "source": "comprehensive",
        "used": gate > 0,
        "support": round(base, 4),
        "gated_support": round(base * gate, 4),
            "score": round(score, 2),
            "baseline_score": round(baseline, 2),
        "coverage": round(coverage, 4),
        "confidence": confidence,
        "gate": round(gate, 4),
        "hard_vetoes": hard_vetoes,
    }


def normalize_news_impact(news: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把新闻引擎的 -100..100 影响值归一化到 [-1, 1]，并保留覆盖信息。"""
    payload = news or {}
    raw = _num(payload.get("news_impact"))
    if raw is None:
        return {"impact": 0.0, "raw": None, "news_count": 0, "factors": [], "top_news": []}
    impact = max(-1.0, min(1.0, raw / 100.0))
    return {
        "impact": round(impact, 4),
        "raw": round(raw, 2),
        "news_count": int(payload.get("news_count") or 0),
        "factors": list(payload.get("factors") or [])[:5],
        "top_news": list(payload.get("top_news") or [])[:3],
    }


def fuse_next_day(
    *,
    model_raw: Dict[str, Any],
    prev_close: Optional[float],
    atr_pct: Optional[float],
    market_support: float,
    news_impact: float,
    limit_rate: Optional[float] = None,
    vetoes: Sequence[str] = (),
) -> Dict[str, Any]:
    """用市场支持 + 新闻影响修正 Kronos 原始四价，返回融合四价与归因。"""
    raw_open = _num(model_raw.get("open"))
    raw_high = _num(model_raw.get("high"))
    raw_low = _num(model_raw.get("low"))
    raw_close = _num(model_raw.get("close"))
    base = _num(prev_close) or raw_close
    if base is None or raw_close is None:
        return {"ok": False, "reason": "missing_base_or_close"}

    combined = (
        FUSION_MARKET_WEIGHT * max(-1.0, min(1.0, market_support))
        + FUSION_NEWS_WEIGHT * max(-1.0, min(1.0, news_impact))
    )
    atr = max(MIN_ATR_PCT, _num(atr_pct) or MIN_ATR_PCT)
    adjust_pct = combined * FUSION_ATR_LAMBDA * atr
    # 硬风险（veto）不是扣分，而是给上行修正设上限：存在 veto 时不允许上修。
    if vetoes and adjust_pct > 0:
        adjust_pct = 0.0
    if limit_rate:
        cap = float(limit_rate) * 100.0
        adjust_pct = max(-cap, min(cap, adjust_pct))

    fused_close = raw_close * (1.0 + adjust_pct / 100.0)
    fused_open = raw_open if raw_open is not None else base
    fused_high = max(v for v in (raw_high, fused_open, fused_close) if v is not None)
    fused_low = min(v for v in (raw_low, fused_open, fused_close) if v is not None)
    # 融合结果同样受涨跌停约束：越界一律夹回，并重新保持四价有序。
    if limit_rate and base:
        upper = float(base) * (1.0 + float(limit_rate))
        lower = float(base) * (1.0 - float(limit_rate))
        fused_open = min(max(fused_open, lower), upper)
        fused_close = min(max(fused_close, lower), upper)
        fused_high = min(max(fused_high, lower), upper)
        fused_low = min(max(fused_low, lower), upper)
        fused_high = max(fused_high, fused_open, fused_close)
        fused_low = min(fused_low, fused_open, fused_close)

    return {
        "ok": True,
        "combined_support": round(combined, 4),
        "adjust_pct": round(adjust_pct, 3),
        "atr_pct": round(atr, 3),
        "fused_open": round(fused_open, 3),
        "fused_high": round(fused_high, 3),
        "fused_low": round(fused_low, 3),
        "fused_close": round(fused_close, 3),
        "weights": {
            "market": FUSION_MARKET_WEIGHT,
            "news": FUSION_NEWS_WEIGHT,
            "atr_lambda": FUSION_ATR_LAMBDA,
        },
    }
