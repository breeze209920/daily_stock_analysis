# -*- coding: utf-8 -*-
"""
Kronos 降级预测（确定性引擎为主链路，兼作系统默认兜底）
=====================================================

预测来源分层（AI 辅助优先，本系统引擎兜底）：
- Tier 1  Kronos：AI 大模型时序外推（`src/services/kronos/service.py`，需 torch）
- Tier 2  本系统引擎：KLinePredictor v3.0（对称多空信号 + 三情景价格外推），**系统默认兜底**

当 Tier 1 不可用（依赖缺失/推理失败）时，本模块保证预测链路永不中断：
- `engine_forecast`    → Tier 2，model_type="engine-v3"，engine_tier="engine"
- `deterministic_forecast` 只用 Tier 2；引擎失败即返回失败，不再向下降级

> 2026-10-30：原 Tier 3「最简兜底」（EWMA 随机游走）不再作为隐式失败回退，
> 本地引擎（Tier 2）成为系统默认兜底。`fallback_forecast` 仍作为显式 `random`
> 基线可选；只有显式配置随机口径或启用动态路由时才进入预测链路，不代表默认引擎降级。

输出与 ForecastService.forecast_klines 的响应契约对齐，并新增
engine_tier / degraded_reason 字段供前端标注预测来源。

设计约束：
- 纯 pandas/numpy 实现，不 import torch，可离线单测。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.utils.data_processing import safe_float

logger = logging.getLogger(__name__)

# Tier 2：本系统量化引擎标识
DETERMINISTIC_MODEL_TAG = "engine-v3"
# 历史 Tier 3 档位标识（仅兼容旧数据/测试；业务链路已不再产生该档）
FALLBACK_MODEL_TAG = "fallback-v1"


def _load_service_helpers() -> Dict[str, Any]:
    """加载 Kronos service 的纯 pandas 工具函数（不触发 torch 导入）。"""
    from data_provider.base import DataFetcherManager
    from src.services.kronos.quality import analyze_prediction_quality
    from src.services.kronos.service import (
        _build_confidence_bands,
        _build_next_day_forecast,
        _build_summary,
        _detect_turn_points,
        _ewma_volatility,
        _make_trading_timestamps,
        _prepare_history_df,
        _prob_up_series,
        _recent_intraday_amplitude_pct,
        _theoretical_sigma_rel,
        _tick_size_for,
        resolve_market_for_timestamps,
    )

    return {
        "bands": _build_confidence_bands,
        "summary": _build_summary,
        "next_day": _build_next_day_forecast,
        "recent_amplitude": _recent_intraday_amplitude_pct,
        "turn_points": _detect_turn_points,
        "ewma_vol": _ewma_volatility,
        "timestamps": _make_trading_timestamps,
        "history": _prepare_history_df,
        "prob_up": _prob_up_series,
        "sigma_rel": _theoretical_sigma_rel,
        "market": resolve_market_for_timestamps,
        "tick_size": _tick_size_for,
        "quality": analyze_prediction_quality,
        "manager": DataFetcherManager,
    }


def _prepare_inputs(
    stock_code: str,
    lookback: int,
    helpers: Dict[str, Any],
    preset_df: Optional[pd.DataFrame] = None,
):
    """拉取并清洗历史日线，返回 (df, data_source, stock_name)。

    ``preset_df``：盘后全量批量的同批预取结果，命中时省掉一次单只 DuckDB 查询；
    是否可用仍由 ``_prepare_history_df`` 的 freshness 判定把关。
    """
    manager = helpers["manager"]()
    # 确定性降级也是"预测"路径：盘中需要注入当日实时 bar，避免锚点过期。
    df, data_source = helpers["history"](
        stock_code,
        lookback=lookback,
        manager=manager,
        require_intraday=True,
        preset_df=preset_df,
    )
    if df is None or df.empty:
        return None, data_source, None
    try:
        stock_name: Optional[str] = manager.get_stock_name(stock_code)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("股票名获取失败（按 None 处理）")
        stock_name = None
    return df, data_source, stock_name


def engine_signal_from_df(df: Optional[pd.DataFrame]) -> Optional[Dict[str, Any]]:
    """从已完成清洗的历史日线计算引擎信号快照，避免重复拉取同一批数据。"""
    if df is None or len(df) < 60:
        return None
    try:
        from src.core.kline_predictor import KLinePredictor

        res = KLinePredictor(rr_threshold=1.5).evaluate_signal(df)
        metrics = res.get("metrics") or {}
        flags = int(metrics.get("climax_flags") or 0)
        flag_parts: List[str] = []
        if metrics.get("climax_accel"):
            flag_parts.append("MACD加速")
        if metrics.get("climax_near_high"):
            flag_parts.append("贴20日高点")
        ret3 = safe_float(metrics.get("climax_ret3_pct"))
        if ret3 > 3.0:
            flag_parts.append(f"3日急涨{ret3:.1f}%")
        if metrics.get("climax_pctb"):
            flag_parts.append("%B高位")
        action_cn = {
            "strong_buy": "强买",
            "buy": "买入",
            "hold": "持有",
            "watch": "观望",
            "reduce": "减仓",
            "sell": "卖出",
            "strong_sell": "强卖",
        }.get(res.get("action"), "持有")
        return {
            "score": round(safe_float(res.get("score"), 50.0), 1),
            "action": res.get("action"),
            "action_cn": action_cn,
            "bias": res.get("bias", "中性"),
            "confidence": round(safe_float(res.get("confidence"), 50.0), 1),
            "climax_flags": flags,
            "climax_detail": "、".join(flag_parts) or "无",
            "weekly_trend": (res.get("weekly") or {}).get("trend", ""),
        }
    except Exception as exc:  # noqa: BLE001 - 快照失败不阻断主链路
        logger.debug("[engine] 信号快照计算失败: %s", exc)
        return None


def engine_signal_snapshot(stock_code: str, lookback: int = 120) -> Optional[Dict[str, Any]]:
    """拉取历史日线并计算引擎 v3.x 信号快照。

    供独立调用方使用；Kronos 主链路会直接复用预测时已经取好的日线，
    通过 :func:`engine_signal_from_df` 省去第二次数据源请求。
    """
    try:
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        df, _source = manager.get_daily_data(stock_code, days=lookback)
        return engine_signal_from_df(df)
    except Exception as exc:  # noqa: BLE001 - 快照失败不阻断主链路
        logger.debug("[engine] 信号快照计算失败 %s: %s", stock_code, exc)
        return None


def _format_output(
    stock_code: str,
    stock_name: Optional[str],
    df: pd.DataFrame,
    base_df: pd.DataFrame,
    upper_df: Optional[pd.DataFrame],
    lower_df: Optional[pd.DataFrame],
    data_source: str,
    model_type: str,
    engine_tier: str,
    degraded_reason: str,
    ai_judgment: str,
    helpers: Dict[str, Any],
    pred_len: int,
    apply_price_limit: bool = True,
    daily_max_pcts: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """将引擎/兜底路径格式化为与 Kronos 一致的响应结构。"""
    last_close = float(df["close"].iloc[-1])
    limit_rate: Optional[float] = None
    if apply_price_limit:
        try:
            from src.services.kronos.service import resolve_price_limit_rate

            limit_rate = resolve_price_limit_rate(stock_code, stock_name)
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("涨跌停上限获取失败（按 None 处理）")
            limit_rate = None

    # 向量化构造历史序列：原先 `df.iterrows()` 每行都要新建 Series（线上实测约占
    # 单只引擎预测 CPU 的 1/3，5.4k 只夜间批量约 12 分钟）。itertuples 逐行只做
    # 元组取值，口径（日期格式、四位小数、volume 缺省 0）与原实现一致。
    volume_values = df["volume"].tolist() if "volume" in df.columns else [0.0] * len(df)
    historical_data: List[Dict[str, Any]] = [
        {
            "date": ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10],
            "open": round(float(open_value), 4),
            "high": round(float(high_value), 4),
            "low": round(float(low_value), 4),
            "close": round(float(close_value), 4),
            "volume": round(float(volume_value or 0), 2),
        }
        for (ts, open_value, high_value, low_value, close_value), volume_value
        in zip(
            df[["timestamps", "open", "high", "low", "close"]].itertuples(index=False, name=None),
            volume_values,
            strict=True,
        )
    ]

    ewma_volatility = helpers["ewma_vol"](df["close"])
    dispersion_pct = ewma_volatility * 100.0 * 0.5
    summary = helpers["summary"](last_close, base_df, dispersion_pct=dispersion_pct)

    # 预测质量校验
    quality: Optional[Dict[str, Any]] = None
    reliable_horizon = pred_len
    try:
        report = helpers["quality"](
            df=df,
            kronos_direction=summary.get("direction", "range"),
            kronos_confidence=summary.get("confidence", 50),
            pred_len=pred_len,
            dispersion_pct=dispersion_pct,
            ewma_vol=ewma_volatility,
        )
        quality = {
            "consensus_score": report.consensus_score,
            "consensus_detail": report.consensus_detail,
            "market_regime": report.market_regime,
            "regime_risk_level": report.regime_risk_level,
            "data_anomalies": report.data_anomalies,
            "data_quality_score": report.data_quality_score,
            "reliable_horizon": report.reliable_horizon,
            "adjusted_confidence": report.adjusted_confidence,
        }
        reliable_horizon = max(1, int(report.reliable_horizon or pred_len))
        quality["data_source"] = data_source
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("[deterministic] 质量校验失败: %s", exc)

    band_multiplier = 1.0
    try:
        from src.services.kronos.band_calibration import get_multiplier
        from src.services.kronos.horizon_intelligence import adaptive_band_scale

        band_multiplier = float(get_multiplier(stock_code))
        band_multiplier *= adaptive_band_scale(
            pred_len=pred_len,
            confidence=float(summary.get("confidence") or 50.0),
            dispersion_pct=dispersion_pct,
            consensus_score=(quality or {}).get("consensus_score"),
            stock_code=stock_code,
            volatility_pct=ewma_volatility * 100.0,
            trend=str(summary.get("direction") or "range"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[deterministic] 区间缩放读取失败: %s", exc)

    # 时间戳 + 置信区间 + 路径增强
    market = helpers["market"](stock_code)
    timestamps = helpers["timestamps"](df["timestamps"].iloc[-1], pred_len, market=market)
    if daily_max_pcts is None or len(daily_max_pcts) != len(timestamps):
        try:
            from src.core.kline_predictor import KLinePredictor

            daily_max_pcts = KLinePredictor._daily_price_limit_caps(
                stock_code=stock_code,
                stock_name=stock_name,
                target_dates=timestamps,
                ewma_vol=ewma_volatility,
                apply_price_limit=apply_price_limit,
            )
        except Exception:  # noqa: BLE001 - use model-only guardrail if calendar/rule lookup fails
            logger.debug("[deterministic] 逐日区间护栏解析失败", exc_info=True)
            daily_max_pcts = [max(3.0, ewma_volatility * 300.0)] * len(timestamps)

    # enrich_summary / 次日台账只接收首个目标日的真实交易所规则；无涨跌幅限制时为 None。
    if apply_price_limit and len(timestamps) > 0:
        try:
            from src.services.ohlc_forecast import price_limit_pct_for

            first_limit_pct = price_limit_pct_for(
                stock_code, name=stock_name, as_of=timestamps[0]
            )
            limit_rate = first_limit_pct / 100.0 if first_limit_pct is not None else None
        except Exception:  # noqa: BLE001 - retain the known board fallback on lookup failure
            logger.debug("[deterministic] 首日交易所规则解析失败，沿用板块回退值", exc_info=True)

    pred_closes_arr = base_df["close"].to_numpy(dtype=float)
    turn_points = helpers["turn_points"](pred_closes_arr, last_close)
    prob_up_list = helpers["prob_up"](
        None,
        pred_closes_arr,
        last_close,
        up_ratio=float(summary.get("up_ratio", 50.0)),
        # 与逐根置信区间同一口径的 σ（分数单位，故离散度的百分数要 /100）
        sigma_rel=helpers["sigma_rel"](ewma_volatility, dispersion_pct / 100.0),
    )

    predicted_data: List[Dict[str, Any]] = []
    cumulative_lower = last_close
    cumulative_upper = last_close
    for idx, ts in enumerate(timestamps):
        date_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)
        close_price = float(base_df["close"].iloc[idx])
        cap_pct = max(0.0, float(daily_max_pcts[idx])) if idx < len(daily_max_pcts) else 30.0
        cumulative_lower *= max(0.0, 1.0 - cap_pct / 100.0)
        cumulative_upper *= 1.0 + cap_pct / 100.0

        def _bands(**kwargs):
            """兼容旧测试替身与旧调用方：不支持 width_multiplier 时自动退化。"""
            try:
                return helpers["bands"](**kwargs)
            except TypeError as exc:
                if "width_multiplier" not in str(exc):
                    raise
                kwargs.pop("width_multiplier", None)
                return helpers["bands"](**kwargs)

        # 置信边界：优先用乐观/悲观路径（Tier 2），否则 EWMA 理论边界
        if upper_df is not None and lower_df is not None:
            upper_bound = max(float(base_df["close"].iloc[idx]), float(upper_df["close"].iloc[idx]))
            lower_bound = min(float(base_df["close"].iloc[idx]), float(lower_df["close"].iloc[idx]))
        else:
            upper_bound, lower_bound, _, _ = _bands(
                point_close=close_price,
                days_ahead=idx + 1,
                ewma_vol=ewma_volatility,
                sample_std_pct=dispersion_pct / 100.0,
                width_multiplier=band_multiplier,
            )
        _, _, upper_bound_95, lower_bound_95 = _bands(
            point_close=close_price,
            days_ahead=idx + 1,
            ewma_vol=ewma_volatility,
            sample_std_pct=dispersion_pct / 100.0,
            width_multiplier=band_multiplier,
        )
        # 累乘每个目标日的实际交易所规则/模型护栏，不把首日规则错误套用到整条路径。
        lower_bound = max(lower_bound, cumulative_lower)
        upper_bound = min(upper_bound, cumulative_upper)
        lower_bound_95 = max(lower_bound_95, cumulative_lower)
        upper_bound_95 = min(upper_bound_95, cumulative_upper)
        upper_bound = max(upper_bound, close_price)
        upper_bound_95 = max(upper_bound_95, upper_bound)
        lower_bound = min(lower_bound, close_price)
        lower_bound_95 = min(lower_bound_95, lower_bound)

        predicted_data.append(
            {
                "date": date_str,
                "open": round(float(base_df["open"].iloc[idx]), 4),
                "high": round(float(base_df["high"].iloc[idx]), 4),
                "low": round(float(base_df["low"].iloc[idx]), 4),
                "close": round(close_price, 4),
                "volume": round(float(base_df["volume"].iloc[idx]), 2),
                "upper_bound": upper_bound,
                "lower_bound": lower_bound,
                "upper_bound_95": upper_bound_95,
                "lower_bound_95": lower_bound_95,
                "sample_std_pct": round(dispersion_pct, 3),
                "prob_up": prob_up_list[idx] if idx < len(prob_up_list) else None,
                "turn_point": turn_points[idx] if idx < len(turn_points) else None,
                "reliable_horizon": idx < reliable_horizon,
            }
        )

    summary["pred_max_idx"] = int(np.nanargmax(pred_closes_arr))
    summary["pred_min_idx"] = int(np.nanargmin(pred_closes_arr))
    summary["reliable_horizon"] = reliable_horizon
    summary["data_source"] = data_source
    try:
        from src.services.kronos.horizon_intelligence import enrich_summary

        summary = enrich_summary(
            summary=summary,
            pred_df=base_df,
            last_close=last_close,
            samples_close=None,
            sample_count=None,
            quality=quality,
            as_of_date=df["timestamps"].iloc[-1],
            market=market,
            stock_code=stock_code,
            stock_name=stock_name,
            volatility_pct=ewma_volatility * 100.0,
            limit_rate=limit_rate,
            apply_price_limit=apply_price_limit,
        )
        if quality is not None:
            quality["raw_adjusted_confidence"] = quality.get("adjusted_confidence")
            quality["adjusted_confidence"] = summary.get("confidence")
            quality["confidence_components"] = summary.get("confidence_components")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[deterministic] 周期智能增强失败: %s", exc)
    if helpers.get("next_day") is not None:
        next_day_summary = helpers["next_day"](
            last_close=last_close,
            pred_df=base_df,
            samples_close=None,
            ewma_vol=ewma_volatility,
            dispersion_pct=dispersion_pct,
            consensus_score=(quality or {}).get("consensus_score"),
            data_quality_score=(quality or {}).get("data_quality_score"),
            regime_risk_level=(quality or {}).get("regime_risk_level"),
            tick_size=helpers["tick_size"](stock_code),
            width_multiplier=band_multiplier,
            stock_code=stock_code,
            volatility_pct=ewma_volatility * 100.0,
            limit_rate=limit_rate,
            recent_amplitude_pct=helpers["recent_amplitude"](df),
        )
        summary.update(next_day_summary)

    # 预测剧本（三情景 + 关键价位 + 操作倾向）
    scenario: Optional[Dict[str, Any]] = None
    try:
        from src.services.kronos.scenario import build_prediction_scenario

        scenario = build_prediction_scenario(
            df=df,
            predicted_data=predicted_data,
            summary=summary,
            quality=quality,
        )
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("[deterministic] 预测剧本构建失败: %s", exc)

    return {
        "success": True,
        "stock_code": stock_code,
        "stock_name": stock_name or stock_code,
        "model_type": model_type,
        "engine_tier": engine_tier,
        "degraded_reason": degraded_reason,
        "historical_data": historical_data,
        "predicted_data": predicted_data,
        "summary": summary,
        "quality": quality,
        "as_of_date": df["timestamps"].iloc[-1].strftime("%Y-%m-%d"),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "next_trading_date": (
            timestamps[0].strftime("%Y-%m-%d") if len(timestamps) > 0 else None
        ),
        "data_freshness": summary.get("data_freshness"),
        "scenario": scenario,
        "ai_judgment": ai_judgment,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tier 2：本系统量化引擎（KLinePredictor v3.0 三情景外推）
# ─────────────────────────────────────────────────────────────────────────────
def engine_forecast(
    stock_code: str,
    lookback: int = 400,
    pred_len: int = 5,
    apply_price_limit: bool = True,
    fallback_reason: str = "Kronos 模型依赖缺失（未安装 requirements-ml）。",
    preset_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    Tier 2 引擎预测：KLinePredictor v3.0 信号 + 基准/乐观/悲观三情景外推。

    基准路径作为点预测，乐观/悲观路径作为 86% 置信边界，EWMA 理论边界作 95%。
    """
    try:
        helpers = _load_service_helpers()
        from src.core.kline_predictor import KLinePredictor
    except Exception as exc:  # pragma: no cover - 数据层异常  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.error("[engine] 依赖加载失败: %s", exc)
        return {"success": False, "stock_code": stock_code, "error": str(exc)}

    try:
        df, data_source, stock_name = _prepare_inputs(stock_code, lookback, helpers, preset_df=preset_df)
        if df is None or df.empty:
            return {
                "success": False,
                "stock_code": stock_code,
                "error": f"无法获取 {stock_code} 的历史数据（引擎预测）",
            }
        if len(df) < 30:
            from src.services.kronos.messages import insufficient_history_message

            return {
                "success": False,
                "stock_code": stock_code,
                "error": insufficient_history_message(
                    stock_code, len(df), 30, purpose="量化引擎预测"
                ),
            }

        predictor = KLinePredictor(rr_threshold=1.5)
        target_dates = helpers["timestamps"](
            df["timestamps"].iloc[-1],
            pred_len,
            market=helpers["market"](stock_code),
        )
        paths = predictor.project_paths(
            df,
            pred_len=pred_len,
            apply_price_limit=apply_price_limit,
            stock_code=stock_code,
            stock_name=stock_name,
            target_dates=target_dates,
        )
        base_df = paths["base"]
        if base_df is None or base_df.empty:
            return {
                "success": False,
                "stock_code": stock_code,
                "error": "引擎价格外推失败（指标数据不足）",
            }
        signal = paths["signal"]
        drift_pct = paths.get("drift_pct", 0.0)
        last_close = float(df["close"].iloc[-1])
        pred_change_pct = (float(base_df["close"].iloc[-1]) / last_close - 1.0) * 100.0 if last_close > 0 else 0.0

        action_cn = {
            "strong_buy": "强买",
            "buy": "买入",
            "hold": "持有",
            "watch": "观望",
            "reduce": "减仓",
            "sell": "卖出",
            "strong_sell": "强卖",
        }.get(signal.get("action"), "持有")
        score = safe_float(signal.get("score"), 50.0)
        bias = signal.get("bias", "中性")
        stop_loss = signal.get("stop_loss")
        target_price = signal.get("target_price")
        rr = signal.get("rr_ratio")
        detail = "；".join(signal.get("signal_detail") or []) or "信号不足"

        ai_judgment = (
            f"**核心结论**：{fallback_reason} 本次为本系统量化引擎 v3.0 预测（非 Kronos 大模型）。"
            f"引擎综合评分 {score}（{bias}），信号评级 {action_cn}，"
            f"预测区间涨跌幅 {pred_change_pct:+.2f}%，方向判定 {bias}。\n\n"
            f"**涨跌驱动力**：{detail}；日漂移 {drift_pct:+.2f}%/日，"
            f"止损价 {stop_loss}、目标价 {target_price}、盈亏比 RR={rr}。\n\n"
            f"**潜在风险提示**：引擎预测基于技术指标规则外推，缺少大模型时序语义；"
            f"请安装 requirements-ml.txt 启用 Kronos 以获得更高质量预测。"
        )

        return _format_output(
            stock_code=stock_code,
            stock_name=stock_name,
            df=df,
            base_df=base_df,
            upper_df=paths["optimistic"],
            lower_df=paths["pessimistic"],
            data_source=data_source,
            model_type=DETERMINISTIC_MODEL_TAG,
            engine_tier="engine",
            degraded_reason=fallback_reason,
            ai_judgment=ai_judgment,
            helpers=helpers,
            pred_len=pred_len,
            apply_price_limit=apply_price_limit,
            daily_max_pcts=paths.get("daily_max_pcts"),
        )
    except Exception as exc:
        logger.error("[engine] 预测异常 %s: %s", stock_code, exc, exc_info=True)
        return {
            "success": False,
            "stock_code": stock_code,
            "error": str(exc),
        }


# ─────────────────────────────────────────────────────────────────────────────
# 已停用的 Tier 3：最简兜底（EWMA 波动率随机游走）
#
# 2026-10-30 起不再作为隐式 Tier 3 失败回退：本地引擎（Tier 2）是系统默认兜底。
# 仍可作为显式 random 基线使用；动态路由也是 opt-in，默认不会选择此档。
# ─────────────────────────────────────────────────────────────────────────────
def fallback_forecast(
    stock_code: str,
    lookback: int = 120,
    pred_len: int = 5,
    apply_price_limit: bool = True,
    fallback_reason: str = "Kronos 模型依赖缺失（未安装 requirements-ml）。",
) -> Dict[str, Any]:
    """
    EWMA 波动率随机游走基线（非隐式回退）。

    默认链路由本地引擎承担 Kronos 失败后的兜底；本函数只在显式选择
    ``FORECAST_ENGINE_MODE=random`` 或开启动态预测路由后被选中时使用。
    需要至少 20 条历史数据；无漂移假设（中性），波动率来自 EWMA。

    涨跌停：``apply_price_limit`` 为真时按板块上限（主板 ±10% / 创业板·科创板 ±20% /
    北交所 ±30% / 主板 ST ±5%）裁剪当日开高低收，与 Tier 2 同口径。
    """
    try:
        helpers = _load_service_helpers()
    except Exception as exc:  # pragma: no cover - 数据层异常  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.error("[fallback] 依赖加载失败: %s", exc)
        return {"success": False, "stock_code": stock_code, "error": str(exc)}

    try:
        df, data_source, stock_name = _prepare_inputs(stock_code, lookback, helpers)
        if df is None or df.empty:
            return {
                "success": False,
                "stock_code": stock_code,
                "error": f"无法获取 {stock_code} 的历史数据（兜底预测）",
            }
        if len(df) < 20:
            from src.services.kronos.messages import insufficient_history_message

            return {
                "success": False,
                "stock_code": stock_code,
                "error": insufficient_history_message(
                    stock_code, len(df), 20, purpose="兜底预测"
                ),
            }

        last_close = float(df["close"].iloc[-1])
        ewma_volatility = helpers["ewma_vol"](df["close"])
        noise_pct = max(ewma_volatility * 100.0, 0.3)
        # 无方向假设：漂移取最近 5 日收益均值（clamp ±0.8%/日），避免完全静态
        recent_ret = (last_close / float(df["close"].iloc[-6])) - 1.0 if len(df) >= 6 else 0.0
        drift_pct = max(-0.8, min(0.8, recent_ret * 100.0 / 5.0))

        # 按每根未来 bar 的目标交易日应用涨跌幅规则；无交易所限制时只保留
        # 独立模型护栏，不把固定板块比例误套到上市豁免期或非 A 股路径。
        target_dates = helpers["timestamps"](
            df["timestamps"].iloc[-1], pred_len, market=helpers["market"](stock_code)
        )
        from src.core.kline_predictor import KLinePredictor

        daily_max_pcts = KLinePredictor._daily_price_limit_caps(
            stock_code=stock_code,
            stock_name=stock_name,
            target_dates=target_dates,
            ewma_vol=ewma_volatility,
            apply_price_limit=apply_price_limit,
        )

        import hashlib

        seed = int(hashlib.md5((stock_code + ":fb").encode("utf-8")).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        last_vol = float(df["volume"].iloc[-1]) if "volume" in df.columns else 0.0

        closes: List[float] = []
        opens: List[float] = []
        highs: List[float] = []
        lows: List[float] = []
        volumes: List[float] = []
        prev_close = last_close
        for step_idx in range(pred_len):
            daily_max_pct = daily_max_pcts[step_idx] if step_idx < len(daily_max_pcts) else 30.0
            step_pct = drift_pct + float(rng.normal(0.0, noise_pct))
            ret_pct = max(-daily_max_pct, min(daily_max_pct, step_pct))
            close = prev_close * (1.0 + ret_pct / 100.0)
            gap_pct = float(rng.normal(0.0, noise_pct * 0.3))
            open_price = prev_close * (1.0 + gap_pct / 100.0)
            wiggle = abs(float(rng.normal(0.0, noise_pct * 0.35)))
            high = max(open_price, close) * (1.0 + wiggle / 100.0)
            low = min(open_price, close) * (1.0 - wiggle / 100.0)
            # 开/高/低一并裁到当日涨跌停区间（此前只裁收益，跳空与影线可越过板块上限）
            upper_band = prev_close * (1.0 + daily_max_pct / 100.0)
            lower_band = prev_close * (1.0 - daily_max_pct / 100.0)
            open_price = min(max(open_price, lower_band), upper_band)
            high = min(max(high, lower_band), upper_band)
            low = min(max(low, lower_band), upper_band)
            high = max(high, open_price, close)
            low = min(low, open_price, close)
            volume = last_vol * (0.85 + 0.3 * float(rng.random())) if last_vol > 0 else 0.0
            opens.append(round(open_price, 4))
            highs.append(round(high, 4))
            lows.append(round(max(low, 0.01), 4))
            closes.append(round(close, 4))
            volumes.append(round(volume, 2))
            prev_close = close

        base_df = pd.DataFrame(
            {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes}
        )

        ai_judgment = (
            f"**核心结论**：{fallback_reason} 本系统引擎亦不可用，本次为最简兜底预测"
            f"（EWMA 波动率随机游走，非 Kronos / 非引擎信号）。方向判定中性，"
            f"波动率 {noise_pct:.2f}%/日，结果仅供流程完整性参考。\n\n"
            f"**涨跌驱动力**：无方向信号，按历史波动率中性外推，置信度低。\n\n"
            f"**潜在风险提示**：兜底预测不具备方向研判能力，请勿据此操作；"
            f"请安装 requirements-ml.txt 启用 Kronos 以获得真实预测。"
        )

        return _format_output(
            stock_code=stock_code,
            stock_name=stock_name,
            df=df,
            base_df=base_df,
            upper_df=None,
            lower_df=None,
            data_source=data_source,
            model_type=FALLBACK_MODEL_TAG,
            engine_tier="fallback",
            degraded_reason=fallback_reason,
            ai_judgment=ai_judgment,
            helpers=helpers,
            pred_len=pred_len,
            apply_price_limit=apply_price_limit,
            daily_max_pcts=daily_max_pcts,
        )
    except Exception as exc:
        logger.error("[fallback] 预测异常 %s: %s", stock_code, exc, exc_info=True)
        return {
            "success": False,
            "stock_code": stock_code,
            "error": str(exc),
        }


# ─────────────────────────────────────────────────────────────────────────────
# 统一降级入口：仅 Tier 2（本地引擎 = 系统默认兜底）
# ─────────────────────────────────────────────────────────────────────────────
def deterministic_forecast(
    stock_code: str,
    lookback: int = 400,
    pred_len: int = 5,
    apply_price_limit: bool = True,
    fallback_reason: str = "Kronos 模型依赖缺失（未安装 requirements-ml）。",
    preset_df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    直接走本地引擎（Tier 2），返回与 Kronos 对齐的 dict。

    引擎失败即返回引擎层错误，不再降级到已停用的 Tier 3（最简兜底），
    避免用「EWMA 随机游走」这类无方向能力的预测充数。``preset_df`` 供全量批量复用预取日线。
    """
    result = engine_forecast(
        stock_code=stock_code,
        lookback=lookback,
        pred_len=pred_len,
        apply_price_limit=apply_price_limit,
        fallback_reason=fallback_reason,
        preset_df=preset_df,
    )
    if not result.get("success"):
        logger.warning(
            "[deterministic] 本地引擎预测失败 %s（系统默认兜底，不再降级 Tier3）: %s",
            stock_code, result.get("error"),
        )
    return result
