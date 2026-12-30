# -*- coding: utf-8 -*-
"""滚动前推（walk-forward）验证：逐日只用「当日及以前」的数据预测，再用真实次日行情核对。

流程（不偷看未来）：

    for t = min_history .. N-2:
        window = bars[:t+1]
        pred   = forecast_next(window)
        actual = bars[t+1]
        verify = verify_forecast(pred, actual)
        记录 → 汇总 → 生成权重提案

同时给出朴素基线「次日 OHLC = 当日 OHLC」，用于判断预测是否真的优于照抄昨天。
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

import pandas as pd

from src.quant_lab.feedback import propose_weights
from src.quant_lab.predictor import forecast_next
from src.quant_lab.strength import load_weights, normalize_weights
from src.services.ohlc_forecast import summarize_deviation, verify_forecast

MIN_HISTORY_DEFAULT = 60


def _bar_dict(row: pd.Series) -> Dict[str, float]:
    return {
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
    }


def _naive_forecast(row: pd.Series) -> Dict[str, float]:
    payload = _bar_dict(row)
    payload["prev_close"] = payload["close"]
    return payload


def _input_frame_error(frame: pd.DataFrame) -> Optional[str]:
    """校验公开入口的日线顺序契约，不静默排序或丢弃输入行。"""
    required = {"date", "open", "high", "low", "close"}
    missing = sorted(required.difference(frame.columns))
    if missing:
        return f"日线缺少必要列：{', '.join(missing)}"

    try:
        parsed = pd.to_datetime(frame["date"], errors="coerce")
    except (TypeError, ValueError):
        return "日线日期无法解析"
    if parsed.isna().any():
        return "日线包含无法解析的日期"

    trade_dates = parsed.dt.strftime("%Y-%m-%d")
    if trade_dates.duplicated().any():
        return "日线包含重复交易日"
    if not trade_dates.is_monotonic_increasing:
        return "日线必须按交易日期升序排列"
    return None


def run_walkforward(
    frame: pd.DataFrame,
    code: str = "",
    *,
    min_history: int = MIN_HISTORY_DEFAULT,
    max_steps: Optional[int] = None,
    weights: Optional[Mapping[str, Any]] = None,
    price_limit_pct: Optional[float] = None,
    learning_rate: float = 0.35,
    direction_mode: str = "on",
) -> Dict[str, Any]:
    """执行滚动前推验证并返回汇总（不落盘、不改权重）。"""
    total_bars = len(frame) if frame is not None else 0
    min_history = max(30, int(min_history))
    if total_bars < min_history + 2:
        return {
            "available": False,
            "code": code,
            "reason": f"日线不足（需要 >= {min_history + 2} 根，实际 {total_bars} 根）",
            "bars": total_bars,
        }

    input_error = _input_frame_error(frame)
    if input_error:
        return {
            "available": False,
            "code": code,
            "reason": input_error,
            "bars": total_bars,
        }

    start_index = min_history - 1
    if max_steps is not None and max_steps > 0:
        start_index = max(start_index, total_bars - 1 - int(max_steps))

    before_weights = normalize_weights(dict(weights or load_weights()))
    records: List[Dict[str, Any]] = []
    verifications: List[Dict[str, Any]] = []
    naive_verifications: List[Dict[str, Any]] = []
    samples: List[Dict[str, Any]] = []

    for index in range(start_index, total_bars - 1):
        window = frame.iloc[: index + 1].reset_index(drop=True)
        actual_row = frame.iloc[index + 1]

        prediction = forecast_next(
            window,
            code=code,
            weights=before_weights,
            price_limit_pct=price_limit_pct,
            direction_mode=direction_mode,
        )
        if not prediction.get("available"):
            continue

        predicted = dict(prediction["forecast"])
        predicted["prev_close"] = prediction.get("prev_close")
        # 方向优先走独立信号层；naive 基线不带 direction，等价于「恒定看跌」，
        # 与 summary.direction_diagnostics 的基线口径一致。
        predicted["direction"] = prediction.get("direction")
        actual = _bar_dict(actual_row)
        verify = verify_forecast(predicted, actual)
        naive_verify = verify_forecast(_naive_forecast(frame.iloc[index]), actual)

        prev_close = prediction.get("prev_close") or 0.0
        next_return_pct = (
            (actual["close"] / float(prev_close) - 1.0) * 100.0 if float(prev_close) > 0 else None
        )

        record = {
            "date": prediction.get("as_of") or str(window.iloc[-1].get("date") or ""),
            "next_date": str(actual_row.get("date") or ""),
            "prev_close": round(float(prev_close), 2) if prev_close else None,
            "predicted": predicted,
            "actual": actual,
            "next_return_pct": round(next_return_pct, 3) if next_return_pct is not None else None,
            "deviation": verify,
            "strength": {
                "score": prediction["strength"].get("score"),
                "band": prediction["strength"].get("band"),
                "dimensions": prediction["strength"].get("dimensions"),
            },
            "signal_action": (prediction.get("signal") or {}).get("action"),
            "direction": prediction.get("direction"),
        }
        records.append(record)
        verifications.append(verify)
        naive_verifications.append(naive_verify)

        if verify.get("available") and next_return_pct is not None:
            samples.append(
                {
                    "scores": prediction["strength"].get("dimensions") or {},
                    "next_return_pct": next_return_pct,
                    "direction_ok": verify.get("direction_ok"),
                    "close_abs_dev_pct": (verify.get("fields") or {}).get("close", {}).get("abs_dev_pct"),
                }
            )

    if not records:
        return {
            "available": False,
            "code": code,
            "reason": "没有可校验的预测（窗口内信号或四价不可用）",
            "bars": total_bars,
        }

    proposal = propose_weights(samples, before_weights, learning_rate=learning_rate)
    latest = forecast_next(
        frame, code=code, weights=before_weights, price_limit_pct=price_limit_pct,
        direction_mode=direction_mode,
    )

    return {
        "available": True,
        "code": code,
        "bars": total_bars,
        "steps": len(records),
        "min_history": min_history,
        "start_date": records[0].get("date"),
        "end_date": records[-1].get("next_date"),
        "summary": summarize_deviation(verifications),
        "naive_summary": summarize_deviation(naive_verifications),
        "samples": len(samples),
        "weights": proposal,
        "latest_forecast": latest,
        "records": records,
    }
