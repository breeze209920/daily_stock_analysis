# -*- coding: utf-8 -*-
"""
Kronos 预测自评估模块（Walk-Forward Evaluation）
=================================================

对单只股票的历史数据做“滚动回放”式自检，量化当前模型 / 参数在该标的上的
预测能力，识别瓶颈：

- 在历史尾部选取若干预测起点（走查窗口），逐点用模型预测未来 pred_len 根 K 线；
- 与真实走势对比，产出逐 horizon 误差（MAPE/MAE）、方向准确率、
  次日命中率、置信区间覆盖率与系统性偏差；
- 结果进入内存 TTL 缓存，供 API 快速复用，避免重复推理。

设计约束：
- 纯逻辑与指标计算不依赖 torch；`predictor_fn` 可注入（测试用假预测器）。
- 真实调用由 `ForecastService.evaluate_stock` 提供带锁的预测闭包，
  保证与线上 `forecast_klines` 使用完全一致的数据与推理路径。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# 自评估结果内存缓存 TTL（秒）
_EVAL_CACHE_TTL_S = 1800.0

# 判定“方向有意义”的最小实际涨跌幅（%），低于该值视为平盘，不计入方向准确率
_DIRECTION_MIN_CHANGE_PCT = 0.2

# 缓存键版本：2026-12-18 补入 top_p，旧结构键必须自然失效
_CACHE_KEY_VERSION = "v2"

_eval_cache: Dict[tuple, Dict[str, Any]] = {}


def _cache_key(
    stock_code: str,
    model_type: str,
    lookback: int,
    pred_len: int,
    sample_count: int,
    temperature: float,
    max_steps: int,
    eval_stride: int,
    top_p: float = 0.9,
) -> tuple:
    return (
        _CACHE_KEY_VERSION,
        stock_code,
        model_type,
        lookback,
        pred_len,
        sample_count,
        round(float(temperature), 4),
        round(float(top_p), 4),
        max_steps,
        eval_stride,
    )


def get_cached_evaluation(**kwargs: Any) -> Optional[Dict[str, Any]]:
    """返回 TTL 内未过期的缓存评估结果；无缓存返回 None。"""
    try:
        key = _cache_key(
            stock_code=kwargs["stock_code"],
            model_type=kwargs.get("model_type", "kronos-mini"),
            lookback=kwargs.get("lookback", 120),
            pred_len=kwargs.get("pred_len", 5),
            sample_count=kwargs.get("sample_count", 3),
            temperature=kwargs.get("temperature", 0.5),
            max_steps=kwargs.get("max_steps", 10),
            eval_stride=kwargs.get("eval_stride", 2),
            top_p=kwargs.get("top_p", 0.9),
        )
    except KeyError:
        return None

    entry = _eval_cache.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry["ts"] > _EVAL_CACHE_TTL_S:
        _eval_cache.pop(key, None)
        return None
    return entry["result"]


def _store_evaluation(result: Dict[str, Any]) -> None:
    """写入评估缓存，并防止缓存无限膨胀（保留最近 64 条）。"""
    try:
        key = _cache_key(
            stock_code=result["stock_code"],
            model_type=result["model_type"],
            lookback=result["lookback"],
            pred_len=result["pred_len"],
            sample_count=result["sample_count"],
            temperature=result["temperature"],
            max_steps=result["max_steps"],
            eval_stride=result["eval_stride"],
            top_p=result.get("top_p", 0.9),
        )
    except KeyError:
        return
    _eval_cache[key] = {"ts": time.monotonic(), "result": result}
    if len(_eval_cache) > 64:
        oldest = min(_eval_cache, key=lambda k: _eval_cache[k]["ts"])
        _eval_cache.pop(oldest, None)


def _mape(pred: np.ndarray, actual: np.ndarray) -> Optional[float]:
    """平均绝对百分比误差（%），剔除实际值为 0 的样本。"""
    mask = actual != 0
    if not mask.any():
        return None
    return round(float(np.mean(np.abs((pred[mask] - actual[mask]) / actual[mask]) * 100)), 3)


def _mae(pred: np.ndarray, actual: np.ndarray) -> Optional[float]:
    if len(actual) == 0:
        return None
    return round(float(np.mean(np.abs(pred - actual))), 4)


def _bias_pct(pred: np.ndarray, actual: np.ndarray) -> Optional[float]:
    """系统性偏差（%）：正值为系统性高估，负值为系统性低估。"""
    mask = actual != 0
    if not mask.any():
        return None
    return round(float(np.mean((pred[mask] - actual[mask]) / actual[mask]) * 100), 3)


def evaluate_forecast_history(
    stock_code: str,
    *,
    lookback: int = 120,
    pred_len: int = 5,
    model_type: str = "kronos-mini",
    temperature: float = 0.5,
    top_p: float = 0.9,
    sample_count: int = 3,
    max_steps: int = 10,
    eval_stride: int = 2,
    min_lookback: int = 20,
    predictor_fn: Optional[Callable[..., pd.DataFrame]] = None,
    history_df: Optional[pd.DataFrame] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """
    走查式评估：在历史尾部滚动预测并与真实走势对比。

    Args:
        stock_code: 股票代码
        lookback: 单次预测使用的历史 K 线根数
        pred_len: 预测长度（根）
        model_type / temperature / top_p / sample_count: 预测参数
        max_steps: 最多评估的走查步数（步数越多越慢）
        eval_stride: 走查步长（根）；越大覆盖时间越长、算力越省
        min_lookback: 单次预测最少历史根数
        predictor_fn: 预测闭包 `(history_df, y_timestamp) -> DataFrame`，
            返回 DataFrame 需包含 `close` 列，可包含置信区间列
            `upper_bound/lower_bound/upper_bound_95/lower_bound_95`。
            缺省时尝试从 `ForecastService` 构建真实预测闭包。
        history_df: 可选；提供已预处理的日线 DataFrame（含 timestamps 与
            OHLCV 列）时跳过数据拉取，便于离线脚本与单元测试。

    Returns:
        dict: success / stock_code / 参数回显 / evaluated_steps / metrics / horizons / steps
    """
    result_base = {
        "stock_code": stock_code,
        "model_type": model_type,
        "lookback": lookback,
        "pred_len": pred_len,
        "sample_count": sample_count,
        "temperature": round(float(temperature), 4),
        "top_p": round(float(top_p), 4),
        "max_steps": max_steps,
        "eval_stride": eval_stride,
    }

    if use_cache:
        cached = get_cached_evaluation(stock_code=stock_code, model_type=model_type, lookback=lookback,
                                       pred_len=pred_len, sample_count=sample_count, temperature=temperature,
                                       max_steps=max_steps, eval_stride=eval_stride)
        if cached is not None:
            return cached

    # 1. 历史数据（与线上预测同一预处理管线）
    from src.services.kronos.service import _make_trading_timestamps, _prepare_history_df, resolve_market_for_timestamps

    if history_df is None:
        df, _data_source = _prepare_history_df(stock_code, lookback=lookback + pred_len * max_steps + 30)
    else:
        df = history_df.copy()
        if "date" in df.columns:
            df = df.rename(columns={"date": "timestamps"})
        df["timestamps"] = pd.to_datetime(df["timestamps"])
        df = df.sort_values("timestamps").reset_index(drop=True)
    if df is None or df.empty:
        return {**result_base, "success": False, "error": f"无法获取 {stock_code} 的历史数据"}

    market = resolve_market_for_timestamps(stock_code)

    # 2. 真实预测闭包（未注入时）
    if predictor_fn is None:
        predictor_fn = _build_real_predictor(
            model_type=model_type,
            temperature=temperature,
            top_p=top_p,
            sample_count=sample_count,
            market=market,
        )

    # 3. 构造走查窗口：从历史尾部向前取 max_steps 个起点
    #    最后一个起点保证有完整 pred_len 根真实数据可比对
    steps: List[Dict[str, Any]] = []
    horizons: Dict[int, Dict[str, Any]] = {}
    for h in range(1, pred_len + 1):
        horizons[h] = {"pred": [], "actual": [], "covered_86": [], "covered_95": []}

    evaluated = 0
    skipped = 0
    for k in range(max_steps):
        cut = len(df) - pred_len - k * eval_stride
        if cut < min_lookback:
            break
        history = df.iloc[max(0, cut - lookback):cut].reset_index(drop=True)
        actual = df.iloc[cut:cut + pred_len].reset_index(drop=True)
        if len(actual) < pred_len:
            skipped += 1
            continue

        last_close = float(history["close"].iloc[-1])
        last_ts = history["timestamps"].iloc[-1]
        y_timestamp = _make_trading_timestamps(pd.Timestamp(last_ts), pred_len, market=market)

        try:
            pred = predictor_fn(history, y_timestamp)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[KronosEval] 步 %d 预测失败: %s", k, exc)
            skipped += 1
            continue
        if pred is None or len(pred) == 0:
            skipped += 1
            continue

        pred = pred.iloc[:pred_len]
        actual_closes = actual["close"].to_numpy()
        pred_closes = pred["close"].to_numpy()
        if len(pred_closes) != len(actual_closes):
            skipped += 1
            continue

        for h in range(1, pred_len + 1):
            horizons[h]["pred"].append(float(pred_closes[h - 1]))
            horizons[h]["actual"].append(float(actual_closes[h - 1]))
            if all(c in pred.columns for c in ("upper_bound", "lower_bound")):
                up, lo = float(pred["upper_bound"].iloc[h - 1]), float(pred["lower_bound"].iloc[h - 1])
                horizons[h]["covered_86"].append(float(actual_closes[h - 1]) <= max(up, lo) and float(actual_closes[h - 1]) >= min(lo, up))
            if all(c in pred.columns for c in ("upper_bound_95", "lower_bound_95")):
                up95, lo95 = float(pred["upper_bound_95"].iloc[h - 1]), float(pred["lower_bound_95"].iloc[h - 1])
                horizons[h]["covered_95"].append(float(actual_closes[h - 1]) <= max(up95, lo95) and float(actual_closes[h - 1]) >= min(lo95, up95))

        # 次日方向（实际涨跌幅超过阈值才计）
        actual_ret_1 = (actual_closes[0] / last_close - 1) * 100
        pred_ret_1 = (pred_closes[0] / last_close - 1) * 100
        direction_correct: Optional[bool] = None
        if abs(actual_ret_1) >= _DIRECTION_MIN_CHANGE_PCT:
            direction_correct = (actual_ret_1 > 0) == (pred_ret_1 > 0)

        # 策略执行量化：预测期持有收益 / 最大浮盈 / 最大回撤
        actual_return_pct = (float(actual_closes[-1]) / last_close - 1) * 100
        pred_return_pct = (float(pred_closes[-1]) / last_close - 1) * 100
        high_path = actual["high"].to_numpy() if "high" in actual.columns else actual_closes
        low_path = actual["low"].to_numpy() if "low" in actual.columns else actual_closes
        max_run_pct = (float(np.max(high_path)) / last_close - 1) * 100
        max_drawdown_pct = (float(np.min(low_path)) / last_close - 1) * 100

        steps.append(
            {
                "predict_date": str(history["timestamps"].iloc[-1].date()),
                "next_date": str(actual["timestamps"].iloc[0].date()),
                "last_close": round(last_close, 4),
                "pred_close_1": round(float(pred_closes[0]), 4),
                "actual_close_1": round(float(actual_closes[0]), 4),
                "error_pct": round((float(pred_closes[0]) / float(actual_closes[0]) - 1) * 100, 3)
                if actual_closes[0] else None,
                "direction_correct": direction_correct,
                "actual_return_pct": round(actual_return_pct, 3),
                "pred_return_pct": round(pred_return_pct, 3),
                "max_run_pct": round(max_run_pct, 3),
                "max_drawdown_pct": round(max_drawdown_pct, 3),
            }
        )
        evaluated += 1

    if evaluated == 0:
        return {
            **result_base,
            "success": False,
            "error": "历史数据不足，无法完成预测自评估：请扩大评估用的历史区间或减少评估步数后重试",
        }

    # 4. 汇总指标
    horizon_metrics: List[Dict[str, Any]] = []
    for h in range(1, pred_len + 1):
        preds = np.asarray(horizons[h]["pred"])
        actuals = np.asarray(horizons[h]["actual"])
        cov86 = horizons[h]["covered_86"]
        cov95 = horizons[h]["covered_95"]
        horizon_metrics.append(
            {
                "horizon": h,
                "mape": _mape(preds, actuals),
                "mae": _mae(preds, actuals),
                "bias_pct": _bias_pct(preds, actuals),
                "coverage_86": round(float(np.mean(cov86)) * 100, 1) if cov86 else None,
                "coverage_95": round(float(np.mean(cov95)) * 100, 1) if cov95 else None,
            }
        )

    direction_pool = [st["direction_correct"] for st in steps if st["direction_correct"] is not None]
    next_day_hits = [st for st in steps if st["error_pct"] is not None and abs(st["error_pct"]) <= 1.0]

    # 反向偏离率（预测精准性专项 2026-08-16）：
    # 「预测看多但整段实际大幅下跌」或「预测看空但整段实际大幅上涨」的比例，
    # 用于量化方向信号的系统性反向风险（预测稳涨 → 实际大跌即属此类）。
    # 阈值取 2%（超过摩擦成本 + 噪声区间的显著反向），仅统计预测方向明确的样本。
    pred_up_pool = [st for st in steps if st["pred_return_pct"] is not None and st["pred_return_pct"] > 0.5]
    pred_down_pool = [st for st in steps if st["pred_return_pct"] is not None and st["pred_return_pct"] < -0.5]
    reverse_big = [
        st for st in pred_up_pool
        if st["actual_return_pct"] is not None and st["actual_return_pct"] < -2.0
    ] + [
        st for st in pred_down_pool
        if st["actual_return_pct"] is not None and st["actual_return_pct"] > 2.0
    ]
    reverse_pool = len(pred_up_pool) + len(pred_down_pool)

    metrics = {
        "direction_accuracy": round(float(np.mean(direction_pool)) * 100, 1) if direction_pool else None,
        "next_day_hit_rate": round(len(next_day_hits) / evaluated * 100, 1) if evaluated else None,
        "next_day_mape": horizon_metrics[0]["mape"] if horizon_metrics else None,
        "next_day_mae": horizon_metrics[0]["mae"] if horizon_metrics else None,
        "reverse_deviation_rate": round(len(reverse_big) / reverse_pool * 100, 1) if reverse_pool else None,
        "reverse_deviation_count": len(reverse_big),
        "overall_mape": _mape(
            np.concatenate([np.asarray(horizons[h]["pred"]) for h in horizons]),
            np.concatenate([np.asarray(horizons[h]["actual"]) for h in horizons]),
        ),
        "overall_bias_pct": _bias_pct(
            np.concatenate([np.asarray(horizons[h]["pred"]) for h in horizons]),
            np.concatenate([np.asarray(horizons[h]["actual"]) for h in horizons]),
        ),
    }

    # 策略执行量化汇总（基于走查步的实际持有收益）
    hold_returns = [st["actual_return_pct"] for st in steps if st.get("actual_return_pct") is not None]
    pred_returns = [st["pred_return_pct"] for st in steps if st.get("pred_return_pct") is not None]
    if hold_returns:
        wins = [r for r in hold_returns if r > 0.2]
        losses = [r for r in hold_returns if r < -0.2]
        total_win = float(np.sum(wins))
        total_loss = abs(float(np.sum(losses)))
        metrics["win_rate"] = (
            round(len(wins) / (len(wins) + len(losses)) * 100, 1)
            if (wins or losses) else None
        )
        metrics["avg_gain_pct"] = round(float(np.mean(wins)), 3) if wins else None
        metrics["avg_loss_pct"] = round(float(np.mean(losses)), 3) if losses else None
        metrics["profit_factor"] = round(total_win / total_loss, 3) if total_loss > 0 else None
        metrics["avg_hold_return_pct"] = round(float(np.mean(hold_returns)), 3)
        metrics["avg_pred_return_pct"] = round(float(np.mean(pred_returns)), 3) if pred_returns else None
        metrics["avg_edge_pct"] = (
            round(float(np.mean(pred_returns)) - float(np.mean(hold_returns)), 3)
            if pred_returns else None
        )
        drawdowns = [st["max_drawdown_pct"] for st in steps if st.get("max_drawdown_pct") is not None]
        if drawdowns:
            metrics["max_drawdown_pct"] = round(float(np.min(drawdowns)), 3)

    result = {
        **result_base,
        "success": True,
        "evaluated_steps": evaluated,
        "skipped_steps": skipped,
        "window": {
            "start_date": str(df["timestamps"].iloc[0].date()),
            "end_date": str(df["timestamps"].iloc[-1].date()),
        },
        "metrics": metrics,
        "horizons": horizon_metrics,
        "steps": steps,
    }
    _store_evaluation(result)
    return result


def _build_real_predictor(
    *,
    model_type: str,
    temperature: float,
    top_p: float,
    sample_count: int,
    market: str,
) -> Callable[..., pd.DataFrame]:
    """构建走查评估用的真实预测闭包（延迟 import，避免未装 torch 时模块加载失败）。"""

    def predictor(history_df: pd.DataFrame, y_timestamp) -> pd.DataFrame:
        from src.services.kronos.service import _build_confidence_bands, forecast_service

        if not forecast_service._lazy_load(model_type):
            raise RuntimeError("Kronos 模型依赖未满足，无法自评估")

        feat_cols = ["open", "high", "low", "close"]
        if "volume" in history_df.columns:
            feat_cols.append("volume")
        if "amount" in history_df.columns:
            feat_cols.append("amount")
        x_df = history_df[feat_cols].copy()
        x_ts = history_df["timestamps"]

        with forecast_service._lock:
            if sample_count > 1:
                unc = forecast_service._predictor.predict_with_uncertainty(
                    df=x_df,
                    x_timestamp=x_ts,
                    y_timestamp=pd.Series(y_timestamp),
                    pred_len=len(y_timestamp),
                    T=temperature,
                    top_p=top_p,
                    sample_count=sample_count,
                    verbose=False,
                )
                pred_df = unc["point"].copy()
                samples = unc["samples"]
                ewma_vol = None
                try:
                    from src.services.kronos.service import _ewma_volatility

                    ewma_vol = _ewma_volatility(history_df["close"])
                except Exception:  # noqa: BLE001
                    ewma_vol = 0.02
                bands = []
                for idx, (_ts, row) in enumerate(pred_df.iterrows()):
                    sc = samples[:, idx, 3] if idx < samples.shape[1] else None
                    upper, lower, upper95, lower95 = _build_confidence_bands(
                        point_close=float(row["close"]),
                        days_ahead=idx + 1,
                        ewma_vol=ewma_vol or 0.02,
                        samples_close=sc,
                    )
                    bands.append((upper, lower, upper95, lower95))
                pred_df["upper_bound"] = [b[0] for b in bands]
                pred_df["lower_bound"] = [b[1] for b in bands]
                pred_df["upper_bound_95"] = [b[2] for b in bands]
                pred_df["lower_bound_95"] = [b[3] for b in bands]
            else:
                pred_df = forecast_service._predictor.predict(
                    df=x_df,
                    x_timestamp=x_ts,
                    y_timestamp=pd.Series(y_timestamp),
                    pred_len=len(y_timestamp),
                    T=temperature,
                    top_p=top_p,
                    sample_count=sample_count,
                    verbose=False,
                )
        return pred_df

    return predictor
