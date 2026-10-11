# -*- coding: utf-8 -*-
"""3/5/7 日预测的离线走查验证器。

该验证器使用确定性引擎逐窗口回放：

- 输入截至某个交易日的历史 K 线；
- 生成未来 7 日三情景路径；
- 分别验证未来 3/5/7 日收盘方向、MAPE、偏差和 86% 区间覆盖率。

它不依赖 PyTorch，因此可在没有 Kronos ML 依赖的环境中作为基础回归基线。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, Optional

import numpy as np
import pandas as pd

from src.core.kline_predictor import KLinePredictor

logger = logging.getLogger(__name__)


def _direction_hit(
    predicted_return: float,
    actual_return: float,
    neutral_band_pct: float,
) -> Optional[bool]:
    """判断预测方向是否判对，口径与 evaluation.py 的次日方向对齐。

    两条规则：

    1. 只在「实际确实发生了有意义位移」时可判方向：实际位移落在中性带内返回 None，
       由聚合层从分母中剔除（不可判方向的样本不应计为错误）；
    2. 预测侧**不施加**中性带，直接比对涨跌符号。

    修复前两侧都套中性带、再比对三分类标签：确定性引擎的预测被强烈收缩向 0，
    1 日预测有 67.7% 落在 ±0.5% 内被标成 range，与实际 up/down 相比必然记错，
    使该指标退化为「模型敢不敢预测」而不是「方向对不对」。
    480 窗口实测：三分类口径 34.17%，纯符号口径 51.90%
    （与 200 只验收脚本的 52.24% 一致）。2026-10-07。
    """
    if not np.isfinite(actual_return) or abs(actual_return) <= neutral_band_pct:
        return None
    if not np.isfinite(predicted_return):
        return None
    return bool((predicted_return > 0) == (actual_return > 0))


def _metric(values: Iterable[float]) -> Optional[float]:
    clean = [float(value) for value in values if np.isfinite(value)]
    if not clean:
        return None
    return round(float(np.mean(clean)), 4)


def _aggregate_rows(rows: list[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return {}
    # 分母只含「可判方向」的样本。旧实现以 predicted_return != 0 为分母，
    # 把预测落在中性带内（模型几乎没给出位移）的样本也算进分母，指标随之失真。
    hits = [
        100.0 if row["direction_hit"] else 0.0
        for row in rows
        if row["direction_hit"] is not None
    ]
    return {
        "samples": len(rows),
        "direction_samples": len(hits),
        "direction_accuracy": _metric(hits),
        "mae": _metric(row["absolute_error"] for row in rows),
        "mape_pct": _metric(row["absolute_pct_error"] for row in rows),
        "bias_pct": _metric(row["bias_pct"] for row in rows),
        "coverage_86": _metric(
            [100.0 if row["covered_86"] else 0.0 for row in rows]
        ),
    }


def _context_for_history(history: pd.DataFrame) -> tuple[str, str]:
    closes = pd.to_numeric(history["close"], errors="coerce").dropna()
    returns = closes.pct_change().dropna().tail(20)
    vol_pct = float(returns.std() * 100.0) if len(returns) >= 5 else 2.0
    if vol_pct < 1.5:
        vol_bucket = "low_vol"
    elif vol_pct < 3.0:
        vol_bucket = "mid_vol"
    else:
        vol_bucket = "high_vol"

    if len(closes) >= 20:
        ma5 = float(closes.tail(5).mean())
        ma20 = float(closes.tail(20).mean())
        return20 = (float(closes.iloc[-1]) / float(closes.iloc[-21]) - 1.0) * 100.0
        if ma5 > ma20 and return20 > 1.0:
            trend_bucket = "up"
        elif ma5 < ma20 and return20 < -1.0:
            trend_bucket = "down"
        else:
            trend_bucket = "range"
    else:
        trend_bucket = "range"
    return vol_bucket, trend_bucket


# 预测器签名：给定截至某日的历史帧，返回与 KLinePredictor.project_paths 同形状的三情景路径
PredictorFn = Callable[[pd.DataFrame, int, str, Optional[str]], Dict[str, Any]]


def _deterministic_paths(
    history: pd.DataFrame,
    pred_len: int,
    stock_code: str,
    stock_name: Optional[str] = None,
) -> Dict[str, Any]:
    """确定性规则引擎路径（默认预测器）：纯 numpy/pandas，不依赖 PyTorch。"""
    return KLinePredictor(rr_threshold=1.5).project_paths(
        history,
        pred_len=pred_len,
        apply_price_limit=False,
        stock_code=stock_code,
        stock_name=stock_name,
    )


def make_kronos_predictor(
    *,
    model_type: str = "kronos-mini",
    lookback: int = 400,
    sample_count: int = 3,
    temperature: float = 0.5,
    top_p: float = 0.9,
) -> PredictorFn:
    """构造 Kronos 预测器，返回与 project_paths 同形状的 base/optimistic/pessimistic。

    使用与线上完全相同的点预测与区间构造（``_build_confidence_bands``）：

    - ``base.close`` = 模型点预测；
    - ``optimistic/pessimistic`` = 生产 86% 区间的上/下界。

    这样推导出的 confidence_factor / band_multiplier / bias_correction_pct 测的是
    「消费方真正使用的那个模型」，而不是确定性引擎这个代理。
    2026-10-07 实测 1d 差异：方向准确率 Kronos 53.96% vs 确定性引擎 48.72%；
    coverage_86 83.54% vs 71.99%；bias_pct −0.2578% vs −0.0886%。

    单窗口成本约 4.3s（对比确定性引擎约 0.02s），因此调用方须限制窗口数与股票数。
    """

    def _predictor(
        history: pd.DataFrame,
        pred_len: int,
        stock_code: str,
        stock_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        # 延迟 import：未装 torch 的环境仍可只用确定性预测器
        from src.services.kronos.evaluation import _build_real_predictor
        from src.services.kronos.service import (
            _make_trading_timestamps,
            resolve_market_for_timestamps,
        )

        market = resolve_market_for_timestamps(stock_code)
        predict = _build_real_predictor(
            model_type=model_type,
            temperature=temperature,
            top_p=top_p,
            sample_count=sample_count,
            market=market,
        )
        window = history.tail(int(lookback)).reset_index(drop=True)
        if "timestamps" not in window.columns:
            window = window.rename(columns={"date": "timestamps"})
        window["timestamps"] = pd.to_datetime(window["timestamps"])
        y_timestamp = _make_trading_timestamps(
            pd.Timestamp(window["timestamps"].iloc[-1]), pred_len, market=market
        )
        pred = predict(window, y_timestamp)
        if pred is None or pred.empty:
            return {"base": pd.DataFrame(), "optimistic": None, "pessimistic": None}
        close = pred["close"].to_numpy()
        upper = pred["upper_bound"].to_numpy() if "upper_bound" in pred.columns else close
        lower = pred["lower_bound"].to_numpy() if "lower_bound" in pred.columns else close
        return {
            "base": pd.DataFrame({"close": close}),
            "optimistic": pd.DataFrame({"close": upper}),
            "pessimistic": pd.DataFrame({"close": lower}),
        }

    return _predictor


def backtest_horizon_history(
    df: pd.DataFrame,
    *,
    horizons: tuple[int, ...] = (3, 5, 7),
    min_history: int = 60,
    stride: int = 3,
    max_windows: int = 60,
    neutral_band_pct: float = 0.5,
    stock_code: str = "",
    stock_name: Optional[str] = None,
    predictor: Optional[PredictorFn] = None,
    include_records: bool = False,
) -> Dict[str, Any]:
    """对单只股票执行周期走查回放。

    ``predictor`` 缺省为确定性规则引擎（快，但只是代理模型）；
    传入 :func:`make_kronos_predictor` 则改为标定线上真正使用的 Kronos 模型，
    聚合与载荷逻辑不变。
    """
    if df is None or df.empty or "close" not in df.columns:
        return {"success": False, "error": "history is empty", "horizons": {}}

    frame = df.copy()
    date_col = "timestamps" if "timestamps" in frame.columns else "date" if "date" in frame.columns else None
    if date_col is not None:
        frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
        frame = frame.dropna(subset=[date_col]).sort_values(date_col).reset_index(drop=True)
    frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
    frame = frame.dropna(subset=["close"]).reset_index(drop=True)

    max_horizon = max(int(h) for h in horizons)
    if len(frame) < min_history + max_horizon:
        return {
            "success": False,
            "error": "insufficient history",
            "required": min_history + max_horizon,
            "actual": len(frame),
            "horizons": {},
        }

    available_cutoffs = list(
        range(min_history, len(frame) - max_horizon + 1, max(1, int(stride)))
    )
    if max_windows > 0:
        available_cutoffs = available_cutoffs[-max_windows:]

    samples: Dict[int, list[Dict[str, Any]]] = {int(h): [] for h in horizons}
    skipped = 0
    for cutoff in available_cutoffs:
        history = frame.iloc[:cutoff].copy()
        code = stock_code or f"history-{len(history)}"
        try:
            paths = (predictor or _deterministic_paths)(
                history,
                max_horizon,
                code,
                stock_name,
            )
        except Exception as exc:  # noqa: BLE001 - 单窗口失败不阻断整体走查
            # 不可静默：此前这里是裸 except，把 kline_predictor 的 ValueError 完全藏住，
            # 使标定长期产出全空而无人察觉（2026-10-07 排查确认）。
            # 每只股票只记首次，避免刷屏。
            if skipped == 0:
                logger.warning(
                    "[horizon_validation] 窗口预测失败 stock=%s cutoff=%d：%s: %s",
                    code, cutoff, type(exc).__name__, exc,
                )
            skipped += 1
            continue

        vol_bucket, trend_bucket = _context_for_history(history)
        base = paths.get("base")
        optimistic = paths.get("optimistic")
        pessimistic = paths.get("pessimistic")
        if base is None or base.empty:
            skipped += 1
            continue

        anchor = float(history["close"].iloc[-1])
        # 记录窗口截止日与位置：分析方向/覆盖率的时间效应时必须能按窗口归组
        as_of = ""
        if date_col is not None and date_col in history.columns:
            as_of = str(pd.Timestamp(history[date_col].iloc[-1]).date())
        for horizon in horizons:
            h = int(horizon)
            if h > len(base):
                continue
            actual_close = float(frame["close"].iloc[cutoff + h - 1])
            predicted_close = float(base["close"].iloc[h - 1])
            predicted_return = (predicted_close / anchor - 1.0) * 100.0
            actual_return = (actual_close / anchor - 1.0) * 100.0
            direction_hit = _direction_hit(predicted_return, actual_return, neutral_band_pct)

            upper = (
                float(optimistic["close"].iloc[h - 1])
                if optimistic is not None and h <= len(optimistic)
                else predicted_close
            )
            lower = (
                float(pessimistic["close"].iloc[h - 1])
                if pessimistic is not None and h <= len(pessimistic)
                else predicted_close
            )
            upper, lower = max(upper, predicted_close), min(lower, predicted_close)
            samples[h].append(
                {
                    "predicted_close": predicted_close,
                    "actual_close": actual_close,
                    "predicted_return_pct": predicted_return,
                    "actual_return_pct": actual_return,
                    "cutoff_index": int(cutoff),
                    "as_of": as_of,
                    "direction_hit": direction_hit,
                    "absolute_error": abs(predicted_close - actual_close),
                    "absolute_pct_error": abs(predicted_close - actual_close) / actual_close * 100.0
                    if actual_close > 0
                    else np.nan,
                    "bias_pct": (predicted_close - actual_close) / actual_close * 100.0
                    if actual_close > 0
                    else np.nan,
                    "covered_86": lower <= actual_close <= upper,
                    "vol_bucket": vol_bucket,
                    "trend_bucket": trend_bucket,
                }
            )

    horizon_metrics: Dict[str, Dict[str, Any]] = {}
    context_metrics: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for horizon in horizons:
        h = int(horizon)
        rows = samples[h]
        horizon_metrics[f"{h}d"] = _aggregate_rows(rows)
        grouped: Dict[str, list[Dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(f"{row['vol_bucket']}|{row['trend_bucket']}", []).append(row)
        context_metrics[f"{h}d"] = {
            key: _aggregate_rows(context_rows)
            for key, context_rows in sorted(grouped.items())
        }

    payload = {
        "success": True,
        "stock_code": stock_code,
        "stock_name": stock_name or stock_code,
        "windows": len(available_cutoffs),
        "skipped_windows": skipped,
        "history_bars": len(frame),
        "horizons": horizon_metrics,
        "contexts": context_metrics,
    }
    if include_records:
        # 原始逐窗口记录：聚合结果无法事后归因（时间效应 / 横截面差异 / 抽样噪声），
        # 排查「同一配置换一批股票结论就变」这类问题时必须留下明细。
        payload["records"] = [
            {"stock_code": stock_code, "stock_name": stock_name or stock_code, "horizon": h, **row}
            for h in sorted(samples)
            for row in samples[h]
        ]
    return payload
