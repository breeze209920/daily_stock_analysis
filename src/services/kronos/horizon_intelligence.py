# -*- coding: utf-8 -*-
"""周期感知的预测增强层。

本模块不负责重新训练模型，而是在预测路径生成后统一完成四件事：

1. 为 1/3/5/7 日预测提供独立参数档位与区间缩放；
2. 用样本数量、离散度、技术共识和数据质量校准置信度，并输出可解释分量；
3. 生成加权多空强度和逐周期预测摘要；
4. 计算历史数据截止日、有效交易日与新鲜度，支持收盘后自动切换。

所有函数均为纯计算，可独立单测，Kronos 与确定性引擎共用同一口径。
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.core.price_limit import clip_interval_to_price_limits
from src.utils.data_processing import safe_float

logger = logging.getLogger(__name__)  # 审计 H3 第五批：降级留痕


@dataclass(frozen=True)
class HorizonProfile:
    """一个预测周期的默认推理与校准参数。"""

    horizon: int
    label: str
    lookback: int
    temperature: float
    top_p: float
    sample_count: int
    band_scale: float
    confidence_prior: float
    confidence_decay: float


_HORIZON_PROFILES: Dict[int, HorizonProfile] = {
    1: HorizonProfile(
        horizon=1,
        label="次日",
        lookback=120,
        temperature=0.25,
        top_p=0.88,
        sample_count=5,
        band_scale=0.82,
        confidence_prior=60.0,
        confidence_decay=0.96,
    ),
    3: HorizonProfile(
        horizon=3,
        label="3日",
        lookback=180,
        temperature=0.30,
        top_p=0.88,
        sample_count=5,
        band_scale=0.90,
        confidence_prior=58.0,
        confidence_decay=0.93,
    ),
    5: HorizonProfile(
        horizon=5,
        label="5日",
        lookback=240,
        temperature=0.35,
        top_p=0.90,
        sample_count=5,
        band_scale=0.96,
        confidence_prior=55.0,
        confidence_decay=0.90,
    ),
    7: HorizonProfile(
        horizon=7,
        label="7日",
        lookback=300,
        temperature=0.42,
        top_p=0.92,
        sample_count=6,
        band_scale=1.02,
        confidence_prior=52.0,
        confidence_decay=0.87,
    ),
}


def resolve_horizon_profile(pred_len: int) -> HorizonProfile:
    """把任意预测长度映射到最接近的标准周期档位。"""
    horizon = max(1, int(pred_len or 1))
    if horizon in _HORIZON_PROFILES:
        return _HORIZON_PROFILES[horizon]
    if horizon <= 2:
        return _HORIZON_PROFILES[1]
    if horizon <= 4:
        return _HORIZON_PROFILES[3]
    if horizon <= 6:
        return _HORIZON_PROFILES[5]
    return _HORIZON_PROFILES[7]


def recommended_inference_params(pred_len: int) -> Dict[str, Any]:
    """返回前端/API 可复用的推荐参数。"""
    profile = resolve_horizon_profile(pred_len)
    return {
        "predLen": profile.horizon,
        "lookback": profile.lookback,
        "temperature": profile.temperature,
        "topP": profile.top_p,
        "sampleCount": profile.sample_count,
    }


def _finite_positive(value: Any, default: float = 0.0) -> float:
    number = safe_float(value, default)
    if not np.isfinite(number) or number <= 0:
        return default
    return float(number)


def weighted_bull_bear(pred_df: Optional[pd.DataFrame]) -> Dict[str, Any]:
    """计算实体强度与量能加权的多空强度。

    原始 ``阳线数/阴线数`` 保留为离散计数；加权强度用于避免一根放量大阳线
    与一根缩量小阳线被赋予相同权重。
    """
    if pred_df is None or pred_df.empty:
        return {
            "bull_score": 0.0,
            "bear_score": 0.0,
            "neutral_count": 0,
            "bull_bear_ratio": 50.0,
            "weighting_method": "entity_volume",
        }

    volumes = pd.to_numeric(pred_df.get("volume"), errors="coerce")
    avg_volume = float(volumes[volumes > 0].mean()) if isinstance(volumes, pd.Series) and (volumes > 0).any() else 0.0
    bull_score = 0.0
    bear_score = 0.0
    neutral_count = 0

    for _, row in pred_df.iterrows():
        open_price = _finite_positive(row.get("open"))
        close_price = _finite_positive(row.get("close"))
        high = _finite_positive(row.get("high"), max(open_price, close_price))
        low = _finite_positive(row.get("low"), min(open_price, close_price))
        if open_price <= 0 or close_price <= 0:
            neutral_count += 1
            continue

        change = close_price / open_price - 1.0
        if abs(change) < 1e-9:
            neutral_count += 1
            continue

        candle_range = max(high - low, 1e-9)
        body_ratio = min(abs(close_price - open_price) / candle_range, 1.0)
        magnitude = min(abs(change) / 0.05, 1.5)
        volume_weight = 1.0
        volume = _finite_positive(row.get("volume"))
        if avg_volume > 0 and volume > 0:
            volume_weight = min(max(volume / avg_volume, 0.6), 1.8)
        weight = (1.0 + 1.5 * magnitude + 0.5 * body_ratio) * volume_weight

        if close_price > open_price:
            bull_score += weight
        else:
            bear_score += weight

    total = bull_score + bear_score
    ratio = round(bull_score / total * 100.0, 1) if total > 0 else 50.0
    return {
        "bull_score": round(bull_score, 4),
        "bear_score": round(bear_score, 4),
        "neutral_count": neutral_count,
        "bull_bear_ratio": ratio,
        "weighting_method": "entity_volume",
    }


def calibrate_confidence(
    *,
    raw_confidence: float,
    pred_len: int,
    up_ratio: float,
    dispersion_pct: Optional[float],
    sample_count: Optional[int],
    consensus_score: Optional[float],
    data_quality_score: Optional[float],
    direction: str,
    stock_code: str = "",
    volatility_pct: Optional[float] = None,
) -> tuple[float, Dict[str, Any]]:
    """把原始置信度映射为证据校准后的置信度。

    校准不会无条件抬高数值：样本数少、离散度大、技术共识不足或数据质量差时
    会主动降权；只有在多源证据同时改善时才提高有效置信度。
    """
    profile = resolve_horizon_profile(pred_len)
    raw = max(0.0, min(100.0, float(raw_confidence or 0.0)))
    samples = max(1, int(sample_count or 1))
    agreement = max(0.0, min(1.0, abs(float(up_ratio or 50.0) - 50.0) / 50.0))
    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))
    quality = 100.0 if data_quality_score is None else max(0.0, min(100.0, float(data_quality_score)))
    dispersion = max(0.0, float(dispersion_pct or 0.0))

    sample_component = min(samples / max(profile.sample_count, 1), 1.0)
    consensus_component = consensus / 100.0
    quality_component = quality / 100.0
    agreement_component = 0.5 + 0.5 * agreement
    dispersion_component = max(0.0, 1.0 - min(dispersion / 10.0, 1.0))

    evidence = (
        0.28 * sample_component
        + 0.24 * consensus_component
        + 0.20 * quality_component
        + 0.16 * agreement_component
        + 0.12 * dispersion_component
    )
    confidence_weight = max(0.45, min(1.05, 0.45 + 0.60 * evidence))
    calibrated = 50.0 + (raw - 50.0) * confidence_weight
    calibrated += (profile.confidence_prior - 50.0) * 0.12

    if direction == "range":
        calibrated = min(calibrated, 62.0)
    if samples < 3:
        calibrated = min(calibrated, 60.0)
    if dispersion >= 8.0:
        calibrated = min(calibrated, 55.0)
    if quality < 60.0:
        calibrated = min(calibrated, 55.0)
    empirical: Dict[str, Any] = {}
    try:
        from src.services.kronos.horizon_calibration import get_correction

        empirical = get_correction(
            stock_code,
            profile.horizon,
            volatility_pct=volatility_pct,
            trend=direction,
        )
        calibrated *= float(empirical.get("confidence_factor") or 1.0)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        empirical = {}
    calibrated = round(max(0.0, min(calibrated, 100.0)), 1)

    components = {
        "raw_confidence": round(raw, 1),
        "calibrated_confidence": calibrated,
        "evidence_score": round(evidence * 100.0, 1),
        "sample_component": round(sample_component * 100.0, 1),
        "consensus_component": round(consensus, 1),
        "quality_component": round(quality, 1),
        "agreement_component": round(agreement * 100.0, 1),
        "dispersion_component": round(dispersion_component * 100.0, 1),
        "profile": asdict(profile),
        "empirical": empirical,
    }
    return calibrated, components


def adaptive_band_scale(
    *,
    pred_len: int,
    confidence: float,
    dispersion_pct: Optional[float],
    consensus_score: Optional[float],
    stock_code: str = "",
    volatility_pct: Optional[float] = None,
    trend: Optional[str] = None,
) -> float:
    """根据证据强度缩放区间半宽。

    高置信、低离散、技术共识强时收紧区间；反之扩大区间，避免把不确定性
    伪装成精确点位。结果限制在 0.75~1.35。
    """
    profile = resolve_horizon_profile(pred_len)
    scale = profile.band_scale
    confidence = max(0.0, min(100.0, float(confidence or 0.0)))
    dispersion = max(0.0, float(dispersion_pct or 0.0))
    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))

    if confidence >= 65.0 and dispersion <= 4.0 and consensus >= 60.0:
        scale *= 0.94
    elif confidence < 50.0 or dispersion >= 6.0 or consensus < 45.0:
        scale *= 1.16
    try:
        from src.services.kronos.horizon_calibration import get_correction

        correction = get_correction(
            stock_code,
            profile.horizon,
            volatility_pct=volatility_pct,
            trend=trend,
        )
        scale *= float(correction.get("band_multiplier") or 1.0)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        pass
    return round(max(0.75, min(scale, 1.35)), 4)


def _sample_prob_up(samples_close: Optional[np.ndarray], index: int, last_close: float) -> Optional[float]:
    if samples_close is None or last_close <= 0:
        return None
    arr = np.asarray(samples_close, dtype=float)
    if arr.ndim != 2 or index >= arr.shape[1]:
        return None
    values = arr[:, index]
    finite = values[np.isfinite(values) & (values > 0)]
    if not len(finite):
        return None
    return round(float(np.mean(finite >= last_close)) * 100.0, 1)


def _target_date_limit_envelope(
    *,
    last_close: float,
    target_dates,
    stock_code: str,
    stock_name: Optional[str],
    volatility_pct: Optional[float],
    fallback_limit_rate: Optional[float],
    apply_price_limit: bool,
) -> Optional[tuple[float, float]]:
    """按每个预测日累计有效规则；无边界的市场/窗口不伪造交易所上限。"""
    if (
        not apply_price_limit
        or not stock_code
        or last_close <= 0
        or target_dates is None
        or len(target_dates) == 0
    ):
        return None

    try:
        from src.services.kronos.service import _effective_prediction_limit_rate_for_date
    except Exception:  # noqa: BLE001 - the range is left unbounded if rule resolution is unavailable
        logger.debug("周期预测逐日涨跌幅护栏不可用", exc_info=True)
        return None

    dynamic_limit = None
    if volatility_pct is not None:
        try:
            volatility = float(volatility_pct) / 100.0
            if np.isfinite(volatility) and volatility > 0:
                dynamic_limit = max(volatility * 3.0, 0.03)
        except (TypeError, ValueError):
            pass

    lower = upper = float(last_close)
    for target_date in target_dates:
        try:
            if isinstance(target_date, (int, float, np.number)):
                return None
            parsed_target_date = pd.Timestamp(target_date)
            if pd.isna(parsed_target_date):
                return None
        except (TypeError, ValueError, OverflowError):
            logger.debug("周期预测目标日无法解析，跳过估算边界: %r", target_date)
            return None
        try:
            daily_rate = _effective_prediction_limit_rate_for_date(
                stock_code=stock_code,
                stock_name=stock_name,
                target_date=parsed_target_date,
                fallback_limit_rate=fallback_limit_rate,
                dynamic_limit=dynamic_limit,
            )
        except Exception:  # noqa: BLE001 - do not apply a guessed static limit
            logger.debug("周期预测目标日规则解析失败", exc_info=True)
            return None
        if daily_rate is None or daily_rate <= 0:
            return None
        lower *= 1.0 - float(daily_rate)
        upper *= 1.0 + float(daily_rate)
    return max(0.01, lower), upper


def build_horizon_forecasts(
    *,
    last_close: float,
    pred_df: Optional[pd.DataFrame],
    samples_close: Optional[np.ndarray],
    base_confidence: float,
    stock_code: str = "",
    volatility_pct: Optional[float] = None,
    trend: Optional[str] = None,
    limit_rate: Optional[float] = None,
    stock_name: Optional[str] = None,
    apply_price_limit: bool = True,
) -> Dict[str, Dict[str, Any]]:
    """输出 1/3/5/7 日标准周期预测，便于高级模式对比。"""
    if last_close <= 0 or pred_df is None or pred_df.empty:
        return {}

    profiles = [resolve_horizon_profile(h) for h in (1, 3, 5, 7)]
    try:
        from src.services.kronos.horizon_calibration import get_correction

        corrections = {
            profile.horizon: get_correction(
                stock_code,
                profile.horizon,
                volatility_pct=volatility_pct,
                trend=trend,
            )
            for profile in profiles
        }
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        corrections = {}
    forecasts: Dict[str, Dict[str, Any]] = {}
    for profile in profiles:
        horizon = profile.horizon
        if len(pred_df) < horizon:
            continue
        window = pred_df.iloc[:horizon]
        close = _finite_positive(window["close"].iloc[-1], last_close)
        correction = corrections.get(horizon) or {}
        bias_correction_pct = float(correction.get("bias_correction_pct") or 0.0)
        if bias_correction_pct:
            close *= 1.0 + bias_correction_pct / 100.0
        change_pct = round((close / last_close - 1.0) * 100.0, 2) if last_close > 0 else 0.0
        high = _finite_positive(window["high"].max(), close)
        low = _finite_positive(window["low"].min(), close)
        bull_bear = weighted_bull_bear(window)
        interval: Dict[str, Optional[float]] = {"low": None, "high": None}
        if samples_close is not None:
            arr = np.asarray(samples_close, dtype=float)
            if arr.ndim == 2 and horizon - 1 < arr.shape[1]:
                values = arr[:, horizon - 1]
                finite = values[np.isfinite(values) & (values > 0)]
                if len(finite) >= 3:
                    interval = {
                        "low": round(float(np.percentile(finite, 16)) * (1.0 + bias_correction_pct / 100.0), 4),
                        "high": round(float(np.percentile(finite, 84)) * (1.0 + bias_correction_pct / 100.0), 4),
                    }
        if interval["low"] is None or interval["high"] is None:
            interval = {
                "low": round(min(float(window["low"].min()), close), 4),
                "high": round(max(float(window["high"].max()), close), 4),
            }
        band_multiplier = float(correction.get("band_multiplier") or 1.0)
        if band_multiplier != 1.0:
            interval_half_width = max(close - float(interval["low"]), float(interval["high"]) - close, 0.0)
            interval_half_width *= band_multiplier
            interval = {
                "low": round(max(0.01, close - interval_half_width), 4),
                "high": round(close + interval_half_width, 4),
            }
        if stock_code and apply_price_limit:
            envelope = _target_date_limit_envelope(
                last_close=last_close,
                target_dates=list(window.index),
                stock_code=stock_code,
                stock_name=stock_name,
                volatility_pct=volatility_pct,
                fallback_limit_rate=limit_rate,
                apply_price_limit=apply_price_limit,
            )
            if envelope is not None:
                envelope_low, envelope_high = envelope
                close = min(max(close, envelope_low), envelope_high)
                high = min(max(high, envelope_low), envelope_high)
                low = max(min(low, envelope_high), envelope_low)
                change_pct = round((close / last_close - 1.0) * 100.0, 2)
                interval_low = max(float(interval["low"]), envelope_low)
                interval_high = min(float(interval["high"]), envelope_high)
                interval = {
                    "low": round(min(interval_low, close), 4),
                    "high": round(max(interval_high, close), 4),
                }
        elif apply_price_limit:
            # Legacy callers without a code retain the explicit static-rate contract.
            ewma_vol = (
                float(volatility_pct) / 100.0
                if volatility_pct is not None
                else None
            )
            price_floor, price_ceiling = clip_interval_to_price_limits(
                0.01,
                float("inf"),
                prev_close=last_close,
                days_ahead=horizon,
                limit_rate=limit_rate,
                ewma_vol=ewma_vol,
            )
            close = min(max(close, price_floor), price_ceiling)
            high = min(max(high, price_floor), price_ceiling)
            low = max(min(low, price_ceiling), price_floor)
            change_pct = round((close / last_close - 1.0) * 100.0, 2)
            interval_low, interval_high = clip_interval_to_price_limits(
                float(interval["low"]),
                float(interval["high"]),
                prev_close=last_close,
                days_ahead=horizon,
                limit_rate=limit_rate,
                ewma_vol=ewma_vol,
            )
            interval = {
                "low": round(min(interval_low, close), 4),
                "high": round(max(interval_high, close), 4),
            }
        # Bias correction and boundary clipping can move the reported close after
        # the raw path extrema were collected; keep the summary OHLC envelope valid.
        high = max(high, close)
        low = min(low, close)
        confidence = round(
            max(
                0.0,
                min(
                    100.0,
                    float(base_confidence)
                    * (profile.confidence_decay ** max(0, horizon - 1))
                    * float(correction.get("confidence_factor") or 1.0),
                ),
            ),
            1,
        )
        forecasts[f"{horizon}d"] = {
            "horizon": horizon,
            "label": profile.label,
            "pred_close": round(close, 4),
            "change_pct": change_pct,
            "pred_high": round(high, 4),
            "pred_low": round(low, 4),
            "prob_up": _sample_prob_up(samples_close, horizon - 1, last_close),
            "confidence": confidence,
            "bull_bear_ratio": bull_bear["bull_bear_ratio"],
            "interval_low": interval["low"],
            "interval_high": interval["high"],
            "empirical_factor": correction.get("confidence_factor"),
            "bias_correction_pct": correction.get("bias_correction_pct"),
        }
    return forecasts


def build_data_freshness(
    *,
    as_of_date: date | str,
    market: str,
    generated_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """计算数据新鲜度与收盘后切换状态。"""
    source_date = as_of_date
    if isinstance(source_date, pd.Timestamp):
        source_date = source_date.date()
    elif isinstance(source_date, datetime):
        source_date = source_date.date()
    if isinstance(source_date, str):
        try:
            source_date = datetime.strptime(source_date[:10], "%Y-%m-%d").date()
        except ValueError:
            source_date = None

    now = generated_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    shanghai_now = now.astimezone(ZoneInfo("Asia/Shanghai"))

    effective_date: Optional[date] = None
    try:
        from src.core.trading_calendar import get_effective_trading_date

        effective_date = get_effective_trading_date(market or "cn")
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        effective_date = None

    lag_trading_days: Optional[int] = None
    if source_date is not None and effective_date is not None:
        if source_date >= effective_date:
            lag_trading_days = 0
        else:
            lag_trading_days = max(0, len(pd.bdate_range(source_date + pd.Timedelta(days=1), effective_date)))

    market_phase = "postclose" if shanghai_now.hour >= 15 else "intraday" if shanghai_now.hour >= 9 else "premarket"
    # 非交易日不报「盘中」：仅按小时判定会把周末/节假日的 10:00 误标成
    # 「已含当日实时行情」，进而误导预测锚点判定与前端文案。
    try:
        from src.core.trading_calendar import is_market_open as _is_market_open

        if not _is_market_open(market or "cn", shanghai_now.date()):
            market_phase = "postclose"
    except Exception:  # noqa: BLE001 - 日历不可用时保留按时段的粗判
        pass
    return {
        "as_of_date": source_date.isoformat() if source_date else None,
        "effective_trading_date": effective_date.isoformat() if effective_date else None,
        "lag_trading_days": lag_trading_days,
        "is_stale": bool(lag_trading_days is not None and lag_trading_days > 0),
        "market_phase": market_phase,
        "switched_to_next_trading_day": bool(
            source_date is not None and effective_date is not None and effective_date > source_date
        ),
        # 锚点落在「今天」且今天尚未收盘 → 这是用**未完成的当日 bar**去推下一交易日，
        # 结果必然不精确（2026-10-14 11:45 实测：锚点 10-14 盘中价，却在展示 10-15 的预测）。
        # 展示层据此硬性拦截，收盘前不出任何下一交易日预测价。
        "anchor_unfinished_today": bool(
            source_date is not None
            and source_date == shanghai_now.date()
            and market_phase == "intraday"
        ),
        "generated_at": now.isoformat(timespec="seconds"),
    }


def enrich_summary(
    *,
    summary: Dict[str, Any],
    pred_df: Optional[pd.DataFrame],
    last_close: float,
    samples_close: Optional[np.ndarray],
    sample_count: Optional[int],
    quality: Optional[Dict[str, Any]],
    as_of_date: Optional[date | str],
    market: str,
    generated_at: Optional[datetime] = None,
    stock_code: str = "",
    stock_name: Optional[str] = None,
    volatility_pct: Optional[float] = None,
    limit_rate: Optional[float] = None,
    apply_price_limit: bool = True,
) -> Dict[str, Any]:
    """统一给 Kronos/确定性引擎摘要补充周期智能字段。"""
    if not summary:
        return summary
    pred_len = max(1, len(pred_df) if pred_df is not None else 1)
    raw_confidence = safe_float(summary.get("confidence"), 50.0)
    quality = quality or {}
    confidence, components = calibrate_confidence(
        raw_confidence=raw_confidence,
        pred_len=pred_len,
        up_ratio=safe_float(summary.get("up_ratio"), 50.0),
        dispersion_pct=summary.get("dispersion_pct"),
        sample_count=sample_count,
        consensus_score=quality.get("consensus_score"),
        data_quality_score=quality.get("data_quality_score"),
        direction=str(summary.get("direction") or "range"),
        stock_code=stock_code,
        volatility_pct=volatility_pct,
    )
    summary["confidence"] = confidence
    summary["confidence_components"] = components
    summary["horizon_profile"] = components.get("profile")
    summary["horizon_forecasts"] = build_horizon_forecasts(
        last_close=last_close,
        pred_df=pred_df,
        samples_close=samples_close,
        base_confidence=confidence,
        stock_code=stock_code,
        volatility_pct=volatility_pct,
        trend=str(summary.get("direction") or "range"),
        limit_rate=limit_rate,
        stock_name=stock_name,
        apply_price_limit=apply_price_limit,
    )
    summary["empirical_calibration"] = {
        horizon: {
            key: item.get(key)
            for key in (
                "empirical_factor",
                "bias_correction_pct",
            )
        }
        for horizon, item in summary["horizon_forecasts"].items()
    }
    summary.update(weighted_bull_bear(pred_df))
    if as_of_date:
        freshness = build_data_freshness(
            as_of_date=as_of_date,
            market=market,
            generated_at=generated_at,
        )
        summary["data_freshness"] = freshness

    interval_lows = [
        safe_float(item.get("interval_low"), 0.0)
        for item in summary["horizon_forecasts"].values()
        if safe_float(item.get("interval_low"), 0.0) > 0
    ]
    interval_highs = [
        safe_float(item.get("interval_high"), 0.0)
        for item in summary["horizon_forecasts"].values()
        if safe_float(item.get("interval_high"), 0.0) > 0
    ]
    if last_close > 0 and interval_lows and interval_highs:
        summary["interval_width_pct"] = round(
            (max(interval_highs) - min(interval_lows)) / last_close * 100.0,
            2,
        )
    return summary
