# -*- coding: utf-8 -*-
"""独立的下一交易日 OHLC 预测（纯技术面，不依赖 LLM / 数据源 / 数据库）。

组合方式刻意沿用仓库既有实现，避免口径分叉：

- 信号打分：``src.core.kline_predictor.KLinePredictor.evaluate_signal``
  （均线结构、MACD/KDJ/布林、量能、形态、周线共振、权重校准都已在其中）；
- 四价重构：``src.services.ohlc_forecast.build_ohlc_forecast``
  （ATR 波幅、开盘缺口、影线、涨跌停约束与四价自洽都在其中）；
- 强度打分：``src.quant_lab.strength``（趋势 / 动量 / 量能 / 波动四维加权）。

本模块只负责把它们编排成一份**可校验、可复现**的预测记录。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import pandas as pd

from src.core.kline_predictor import KLinePredictor
from src.quant_lab.data import frame_to_records
from src.quant_lab.strength import composite, dimension_scores, load_weights, normalize_weights
from src.services.ohlc_forecast import build_ohlc_forecast

METHOD = "quant-lab-ohlc-v1"


def signal_snapshot(frame: pd.DataFrame, code: str = "") -> Dict[str, Any]:
    """抽取 K 线预测器的信号快照；数据不足时返回不可用。"""
    if frame is None or len(frame) < 30:
        return {"available": False, "reason": "日线不足 30 根"}
    try:
        signal = KLinePredictor().evaluate_signal(frame, stock_code=code)
    except Exception as exc:  # noqa: BLE001 - 单标的信号失败不应中断回测
        return {"available": False, "reason": f"信号计算失败: {exc}"}

    weekly = signal.get("weekly") or {}
    return {
        "available": True,
        "score": signal.get("score"),
        "action": signal.get("action"),
        "action_score": signal.get("action_score"),
        "bias": signal.get("bias"),
        "confidence": signal.get("confidence"),
        "weekly_trend": weekly.get("trend") if isinstance(weekly, dict) else None,
        "reason": signal.get("reason"),
    }


def forecast_next(
    frame: pd.DataFrame,
    code: str = "",
    *,
    weights: Optional[Dict[str, Any]] = None,
    price_limit_pct: Optional[float] = None,
    direction_mode: str = "on",
) -> Dict[str, Any]:
    """生成下一交易日 OHLC 预测 + 信号快照 + 强度打分。"""
    if frame is None or len(frame) < 2:
        return {"available": False, "code": code, "reason": "日线不足 2 根"}

    signal = signal_snapshot(frame, code=code)
    reasoning = {
        "score": signal.get("score"),
        "action": signal.get("action"),
        "weekly_trend": signal.get("weekly_trend"),
    }
    forecast = build_ohlc_forecast(
        frame_to_records(frame),
        reasoning,
        code=code,
        price_limit_pct=price_limit_pct,
        direction_mode=direction_mode,
    )
    if not forecast.get("available"):
        return {"available": False, "code": code, "reason": forecast.get("reason")}

    effective_weights = normalize_weights(weights or load_weights())
    dims = dimension_scores(frame)
    strength = composite(dims["dimensions"], effective_weights)
    strength.update(
        {
            "available": dims["available"],
            "dimensions": dims["dimensions"],
            "inputs": dims.get("inputs") or {},
            # 与 src.services.ohlc_factors 的 dimension_hints 打通：四维强度分数
            # 与五类因子的状态提示可逐维对照，便于 walk-forward 复盘。
            "factor_hints": (forecast.get("factors") or {}).get("dimension_hints"),
        }
    )

    return {
        "available": True,
        "code": code,
        "as_of": forecast.get("as_of"),
        "target": forecast.get("target"),
        "prev_close": forecast.get("prev_close"),
        "forecast": {
            "open": forecast.get("open"),
            "high": forecast.get("high"),
            "low": forecast.get("low"),
            "close": forecast.get("close"),
        },
        "change_pct": forecast.get("change_pct"),
        "range_pct": forecast.get("range_pct"),
        "limit_pct": forecast.get("limit_pct"),
        "valid": forecast.get("valid"),
        "issues": forecast.get("issues") or [],
        "confidence": forecast.get("confidence"),
        "inputs": forecast.get("inputs") or {},
        # 技术因子快照与调整量：walk-forward 复盘时可逐日核对「为什么收敛这么多」。
        "factors": forecast.get("factors"),
        "factor_adjustment": forecast.get("factor_adjustment"),
        # 独立方向信号层：与四价精度解耦，供 walk-forward 逐日复盘状态校准效果。
        "direction": forecast.get("direction"),
        "signal": signal,
        "strength": strength,
        "method": METHOD,
    }
