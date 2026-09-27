# -*- coding: utf-8 -*-
"""3/5/7 日预测的离线走查验证器。

该验证器使用确定性引擎逐窗口回放：

- 输入截至某个交易日的历史 K 线；
- 生成未来 7 日三情景路径；
- 分别验证未来 3/5/7 日收盘方向、MAPE、偏差和 86% 区间覆盖率。

它不依赖 PyTorch，因此可在没有 Kronos ML 依赖的环境中作为基础回归基线。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

import numpy as np
import pandas as pd

from src.core.kline_predictor import KLinePredictor


def _direction_from_return(value_pct: float, neutral_band_pct: float = 0.5) -> str:
    if value_pct > neutral_band_pct:
        return "up"
    if value_pct < -neutral_band_pct:
        return "down"
    return "range"


def _metric(values: Iterable[float]) -> Optional[float]:
    clean = [float(value) for value in values if np.isfinite(value)]
    if not clean:
        return None
    return round(float(np.mean(clean)), 4)


def _aggregate_rows(rows: list[Dict[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return {}
    directional = [row for row in rows if row["predicted_return_pct"] != 0]
    return {
        "samples": len(rows),
        "direction_accuracy": _metric(
            [100.0 if row["direction_hit"] else 0.0 for row in directional]
        ),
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
) -> Dict[str, Any]:
    """对单只股票执行确定性引擎的周期走查回放。"""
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
            paths = KLinePredictor(rr_threshold=1.5).project_paths(
                history,
                pred_len=max_horizon,
                apply_price_limit=False,
                stock_code=code,
                stock_name=stock_name,
            )
        except Exception:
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
        for horizon in horizons:
            h = int(horizon)
            if h > len(base):
                continue
            actual_close = float(frame["close"].iloc[cutoff + h - 1])
            predicted_close = float(base["close"].iloc[h - 1])
            predicted_return = (predicted_close / anchor - 1.0) * 100.0
            actual_return = (actual_close / anchor - 1.0) * 100.0
            predicted_direction = _direction_from_return(predicted_return, neutral_band_pct)
            actual_direction = _direction_from_return(actual_return, neutral_band_pct)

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
                    "direction_hit": predicted_direction == actual_direction,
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

    return {
        "success": True,
        "stock_code": stock_code,
        "stock_name": stock_name or stock_code,
        "windows": len(available_cutoffs),
        "skipped_windows": skipped,
        "history_bars": len(frame),
        "horizons": horizon_metrics,
        "contexts": context_metrics,
    }
