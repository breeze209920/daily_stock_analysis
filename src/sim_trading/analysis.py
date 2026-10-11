# -*- coding: utf-8 -*-
"""量化分析视图：技术指标 + 预测概率 + 综合研判。

数据来源
    - 技术指标：``src/utils/indicators.py``（MACD/RSI/ATR/波动率）与本地均线、布林带；
    - 预测：``src/services/trend_forecast_service.py``（未来 3 日趋势与上涨概率，已含大盘情绪折减）；
    - 行情：``pricing.fetch_daily_frame``。

失败降级：任一子项取数失败只标记该项 ``available=False``，不让整个分析接口 500。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import pandas as pd

from src.sim_trading.pricing import fetch_daily_frame, fetch_quote

logger = logging.getLogger(__name__)


def _round(value: Any, digits: int = 3) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:  # NaN
        return None
    return round(result, digits)


def _compute_indicators(frame: pd.DataFrame) -> dict[str, Any]:
    close = pd.to_numeric(frame["close"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    low = pd.to_numeric(frame["low"], errors="coerce")
    volume = pd.to_numeric(frame["volume"], errors="coerce")

    indicators: dict[str, Any] = {}
    for window in (5, 10, 20, 60):
        if len(close) >= window:
            indicators[f"ma{window}"] = _round(close.rolling(window).mean().iloc[-1])

    try:
        from src.utils.indicators import macd, wilder_rsi, atr, annualized_volatility

        if len(close) >= 35:
            dif, dea, hist = macd(close)
            indicators["macd"] = {
                "dif": _round(dif.iloc[-1]),
                "dea": _round(dea.iloc[-1]),
                "hist": _round(hist.iloc[-1]),
            }
        if len(close) >= 15:
            indicators["rsi14"] = _round(wilder_rsi(close, 14).iloc[-1], 2)
        if len(frame) >= 15:
            indicators["atr14"] = _round(atr(high, low, close, 14).iloc[-1])
        if len(close) >= 21:
            indicators["volatility20"] = _round(annualized_volatility(close, 20), 4)
    except Exception as exc:  # noqa: BLE001 - 指标失败不影响主流程
        logger.warning("[sim_trading] 指标计算失败: %s", exc)

    if len(close) >= 20:
        mid = close.rolling(20).mean()
        std = close.rolling(20).std(ddof=0)
        indicators["boll"] = {
            "upper": _round(mid.iloc[-1] + 2 * std.iloc[-1]),
            "mid": _round(mid.iloc[-1]),
            "lower": _round(mid.iloc[-1] - 2 * std.iloc[-1]),
        }
    if len(volume) >= 6:
        avg_volume = float(volume.iloc[-6:-1].mean())
        if avg_volume > 0:
            indicators["volume_ratio"] = _round(float(volume.iloc[-1]) / avg_volume, 2)

    for window, key in ((5, "return5"), (20, "return20")):
        if len(close) > window:
            base = float(close.iloc[-window - 1])
            if base > 0:
                indicators[key] = _round((float(close.iloc[-1]) / base - 1) * 100, 2)
    return indicators


def _fetch_prediction(symbol: str) -> dict[str, Any]:
    try:
        from src.services.trend_forecast_service import get_trend_forecast_service

        raw = get_trend_forecast_service().get_forecast(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[sim_trading] %s 预测失败: %s", symbol, exc)
        return {"available": False, "error": str(exc)[:200]}

    return {
        "available": bool(raw.get("available", True)),
        "up_probability": _round(raw.get("up_probability"), 2),
        "forecast_trend": raw.get("forecast_trend") or "",
        "predicted_change_pct_3d": _round(raw.get("predicted_change_pct_3d"), 2),
        "target_price_3d": _round(raw.get("target_price_3d"), 3),
        "current_price": _round(raw.get("current_price"), 3),
        "reasons": list(raw.get("reasons") or [])[:8],
        "confidence": _round(raw.get("confidence"), 1),
        "confidence_components": dict(raw.get("confidence_components") or {}),
        "horizon_profile": dict(raw.get("horizon_profile") or {}),
        "horizon_forecasts": dict(raw.get("horizon_forecasts") or {}),
        "empirical_calibration": dict(raw.get("empirical_calibration") or {}),
        "interval_width_pct": _round(raw.get("interval_width_pct"), 2),
        "bull_bear_ratio": _round(raw.get("bull_bear_ratio"), 1),
        "data_freshness": dict(raw.get("data_freshness") or {}),
        "as_of_date": raw.get("as_of_date"),
        "generated_at": raw.get("generated_at"),
        "updated_at": raw.get("updated_at") or "",
    }


def _bias_from(indicators: dict[str, Any], prediction: dict[str, Any]) -> tuple[str, int, list[str]]:
    """把指标与预测折算为 (-100, 100) 的多空评分与研判理由。"""
    score = 0
    reasons: list[str] = []

    up_prob = prediction.get("up_probability")
    if up_prob is not None:
        score += int(round((float(up_prob) - 50) * 1.2))
        trend = prediction.get("forecast_trend") or ""
        reasons.append(f"预测模型给出 3 日上涨概率 {float(up_prob):.1f}%（{trend or '中性'}）")

    macd = indicators.get("macd") or {}
    if macd.get("hist") is not None:
        if macd["hist"] > 0:
            score += 12
            reasons.append("MACD 柱状线为正，短期动能偏多")
        elif macd["hist"] < 0:
            score -= 12
            reasons.append("MACD 柱状线为负，短期动能偏空")

    rsi = indicators.get("rsi14")
    if rsi is not None:
        if rsi >= 70:
            score -= 10
            reasons.append(f"RSI={rsi:.1f} 进入超买区，注意回撤风险")
        elif rsi <= 30:
            score += 10
            reasons.append(f"RSI={rsi:.1f} 进入超卖区，存在反弹机会")

    ma5, ma20 = indicators.get("ma5"), indicators.get("ma20")
    if ma5 is not None and ma20 is not None:
        if ma5 > ma20:
            score += 12
            reasons.append("MA5 位于 MA20 上方，短中期均线多头排列")
        else:
            score -= 12
            reasons.append("MA5 位于 MA20 下方，短中期均线空头排列")

    boll = indicators.get("boll") or {}
    last_price = prediction.get("current_price")
    if boll.get("upper") and boll.get("lower") and last_price:
        if float(last_price) > float(boll["upper"]):
            score -= 8
            reasons.append("价格突破布林上轨，短线偏热")
        elif float(last_price) < float(boll["lower"]):
            score += 8
            reasons.append("价格跌破布林下轨，短线偏冷")

    score = max(-100, min(100, score))
    if score >= 35:
        bias = "看多"
    elif score >= 10:
        bias = "偏多"
    elif score <= -35:
        bias = "看空"
    elif score <= -10:
        bias = "偏空"
    else:
        bias = "中性"
    return bias, score, reasons


def analyze_symbol(symbol: str, *, days: int = 180) -> dict[str, Any]:
    code = str(symbol or "").strip()
    if not code:
        raise ValueError("标的代码不能为空")

    frame = fetch_daily_frame(code, days=days)
    if frame.empty:
        return {
            "symbol": code,
            "available": False,
            "error": "取不到日线数据",
            "indicators": {},
            "prediction": {"available": False},
        }

    indicators = _compute_indicators(frame)
    prediction = _fetch_prediction(code)

    quote = fetch_quote(code)
    last_close = _round(frame["close"].iloc[-1])
    price = _round(quote.price) if quote and quote.is_valid else last_close
    change_pct = _round(quote.pct_chg) if quote and quote.is_valid else None
    name = (quote.name if quote and quote.name else code)

    bias, score, reasons = _bias_from(indicators, prediction)
    return {
        "symbol": code,
        "name": name,
        "available": True,
        "price": price,
        "last_close": last_close,
        "change_pct": change_pct,
        "bias": bias,
        "score": score,
        "reasons": reasons,
        "indicators": indicators,
        "prediction": prediction,
        "bars": len(frame),
        "updated_at": frame["date"].iloc[-1].isoformat() if hasattr(frame["date"].iloc[-1], "isoformat") else str(frame["date"].iloc[-1]),
    }
