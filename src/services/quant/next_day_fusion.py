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

import os
from typing import Any, Dict, Optional, Sequence


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:
        return default
    return max(minimum, min(maximum, value))


# 融合权重：保守起步，回测后再分 regime 拟合（见 docs/CHANGELOG 或后续报告）。
FUSION_MARKET_WEIGHT = 0.6
FUSION_NEWS_WEIGHT = 0.4
# ATR 修正系数：combined_support × λ × ATR% 即最终收益修正幅度。
FUSION_ATR_LAMBDA = 0.3
# 无新闻/无波动时的最小 ATR 保护，避免修正幅度退化为 0。
MIN_ATR_PCT = 0.5

# ── 方案 D：面板 ↔ 引擎「相互辅助」融合参数（可用环境变量覆盖，便于回测调教）────
#: 同向时的面板权重（0=全取引擎，1=全取面板）。
PANEL_ENGINE_PANEL_WEIGHT = _env_float(
    "JIAYI_FUSION_PANEL_WEIGHT", 0.6, minimum=0.0, maximum=1.0
)
#: 背离判定阈值（|面板收 − 引擎收| / 前收，百分比）。超过即视为「口径背离」。
PANEL_ENGINE_DIVERGENCE_TOL_PCT = _env_float(
    "JIAYI_FUSION_DIVERGENCE_TOL_PCT", 1.0, minimum=0.0, maximum=20.0
)
#: 背离时以面板为基准向引擎回拉的比例（0=完全不回拉，1=完全取引擎）。
PANEL_ENGINE_PULL_LAMBDA = _env_float(
    "JIAYI_FUSION_PULL_LAMBDA", 0.3, minimum=0.0, maximum=1.0
)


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


def fuse_panel_engine(
    *,
    panel: Optional[Dict[str, Any]],
    engine: Optional[Dict[str, Any]],
    prev_close: Optional[float],
    limit_rate: Optional[float] = None,
    panel_weight: Optional[float] = None,
    divergence_tol_pct: Optional[float] = None,
    pull_lambda: Optional[float] = None,
) -> Dict[str, Any]:
    """方案 D：Kronos 面板 ↔ 本地引擎四价的「相互辅助」融合（单一权威实现）。

    为什么需要它：两套模型口径独立（面板=Kronos 大模型；引擎=本地确定性引擎，锚定前收），
    各自的四价都不必相同。方案 D 让二者**互相辅助**，而不是二选一：

    1. **一致性判定**：两档收盘相对前收的涨跌方向是否同号，且
       ``|面板收 − 引擎收| / 前收`` 是否 ≤ ``divergence_tol_pct``；
    2. **同向且背离小（aligned）** → 按 ``panel_weight`` 加权平均（双方共同决定，逐价融合）；
    3. **背离超阈值（divergent）** → 以**面板为基准**向引擎回拉 ``pull_lambda``
       （``fused = panel − λ·(panel − engine)``），保留高保真面板信息、由引擎做防错护栏；
    4. 无论走哪支：重排 ``low ≤ open/close ≤ high``，并按该股板块涨跌停
       ``[prev_close·(1−L), prev_close·(1+L)]`` 裁剪，避免出现物理上不可能的价位。

    返回 ``ok=False``（``reason="missing_panel_or_engine"``）表示两档缺一，调用方不应展示该行。
    输出字段：
      - ``fused_open/high/low/close``  相互辅助四价
      - ``mode``                       ``aligned_weighted`` | ``divergent_panel_pull``
      - ``consistency``                ``aligned`` | ``divergent``
      - ``divergence_pct``             收盘背离（百分比，带符号）
      - ``panel_close_dev_pct`` / ``engine_close_dev_pct``  两档相对前收的涨跌幅
      - ``per_price_diff``             逐列 |面板−引擎|
      - ``panel_weight`` / ``pull_lambda`` / ``divergence_tol_pct``  本次使用的参数
      - ``clipped``                    是否触发涨跌停裁剪
      - ``base_source``                ``panel_engine_fusion``
    """
    p_open = _num((panel or {}).get("open"))
    p_high = _num((panel or {}).get("high"))
    p_low = _num((panel or {}).get("low"))
    p_close = _num((panel or {}).get("close"))
    e_open = _num((engine or {}).get("open"))
    e_high = _num((engine or {}).get("high"))
    e_low = _num((engine or {}).get("low"))
    e_close = _num((engine or {}).get("close"))
    if None in (p_open, p_high, p_low, p_close, e_open, e_high, e_low, e_close):
        return {"ok": False, "reason": "missing_panel_or_engine", "base_source": "none"}

    w = PANEL_ENGINE_PANEL_WEIGHT if panel_weight is None else float(panel_weight)
    w = max(0.0, min(1.0, w))
    tol = PANEL_ENGINE_DIVERGENCE_TOL_PCT if divergence_tol_pct is None else float(divergence_tol_pct)
    lam = PANEL_ENGINE_PULL_LAMBDA if pull_lambda is None else float(pull_lambda)
    lam = max(0.0, min(1.0, lam))

    base = _num(prev_close) or p_close
    panel_dev = (p_close / base - 1.0) * 100.0 if base else 0.0
    engine_dev = (e_close / base - 1.0) * 100.0 if base else 0.0
    divergence_pct = (p_close - e_close) / base * 100.0 if base else 0.0

    same_direction = (panel_dev >= 0) == (engine_dev >= 0)
    aligned = same_direction and abs(divergence_pct) <= tol
    if aligned:
        mode = "aligned_weighted"
        fused_open = w * p_open + (1.0 - w) * e_open
        fused_high = w * p_high + (1.0 - w) * e_high
        fused_low = w * p_low + (1.0 - w) * e_low
        fused_close = w * p_close + (1.0 - w) * e_close
    else:
        mode = "divergent_panel_pull"
        fused_open = p_open - lam * (p_open - e_open)
        fused_high = p_high - lam * (p_high - e_high)
        fused_low = p_low - lam * (p_low - e_low)
        fused_close = p_close - lam * (p_close - e_close)

    # 重排四价，保证 low ≤ open/close ≤ high
    fused_high = max(fused_high, fused_open, fused_close)
    fused_low = min(fused_low, fused_open, fused_close)

    # 涨跌停裁剪（物理上限），裁剪后再次保持四价有序
    clipped = False
    if limit_rate and float(limit_rate) > 0 and base:
        upper = base * (1.0 + float(limit_rate))
        lower = base * (1.0 - float(limit_rate))

        def _clip(v: float) -> float:
            return min(max(v, lower), upper)

        before = (fused_open, fused_high, fused_low, fused_close)
        fused_open, fused_high, fused_low, fused_close = (_clip(v) for v in before)
        fused_high = max(fused_high, fused_open, fused_close)
        fused_low = min(fused_low, fused_open, fused_close)
        clipped = any(
            abs(a - b) > 1e-9
            for a, b in zip(before, (fused_open, fused_high, fused_low, fused_close), strict=False)
        )

    return {
        "ok": True,
        "fused_open": round(fused_open, 3),
        "fused_high": round(fused_high, 3),
        "fused_low": round(fused_low, 3),
        "fused_close": round(fused_close, 3),
        "mode": mode,
        "consistency": "aligned" if aligned else "divergent",
        "divergence_pct": round(divergence_pct, 3),
        "panel_close_dev_pct": round(panel_dev, 3),
        "engine_close_dev_pct": round(engine_dev, 3),
        "per_price_diff": {
            "open": round(abs(p_open - e_open), 3),
            "high": round(abs(p_high - e_high), 3),
            "low": round(abs(p_low - e_low), 3),
            "close": round(abs(p_close - e_close), 3),
        },
        "panel_weight": round(w, 4),
        "pull_lambda": round(lam, 4),
        "divergence_tol_pct": round(tol, 4),
        "prev_close": round(base, 4) if base else None,
        "limit_rate": float(limit_rate) if limit_rate else None,
        "clipped": clipped,
        "base_source": "panel_engine_fusion",
    }
