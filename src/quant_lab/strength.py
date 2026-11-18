# -*- coding: utf-8 -*-
"""标的强度打分模型（Quant Lab 的四维加权实现）。

四个维度都只用 OHLCV 日线，口径可解释、可离线复现：

- ``trend``       趋势结构：均线多头排列、MA20 斜率、MACD 位置；
- ``momentum``    动量：RSI(14)、近 5 日收益、MACD 柱变化；
- ``volume``      量能：当日量 / 前 5 日均量、量能是否站上 20 日均量；
- ``volatility``  波动质量：ATR% 是否处于可交易区间、布林带宽是否极端。

权重不是硬编码行为：默认值仅作冷启动，运行 ``quant_lab`` 的反馈校准后会写入
``data/quant_lab/strength_weights.json``，下次读取即生效。所有更新都有界
（单维 [0.05, 0.60]、四维和为 1），且文件损坏/缺失时逐项回退默认值——不阻断运行。
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils.indicators import atr, macd, rolling_mean, rolling_std, wilder_rsi

DIMENSIONS: Tuple[str, ...] = ("trend", "momentum", "volume", "volatility")

DIMENSION_LABELS: Dict[str, str] = {
    "trend": "趋势结构",
    "momentum": "动量",
    "volume": "量能",
    "volatility": "波动质量",
}

#: 冷启动权重：趋势与动量合计 65%，量能 20%，波动质量只做健康度修正。
DEFAULT_WEIGHTS: Dict[str, float] = {
    "trend": 0.35,
    "momentum": 0.30,
    "volume": 0.20,
    "volatility": 0.15,
}

MIN_WEIGHT = 0.05
MAX_WEIGHT = 0.60

#: 强度档位（从高到低匹配）。
STRENGTH_BANDS: List[Tuple[float, str]] = [
    (80.0, "强势"),
    (65.0, "偏强"),
    (45.0, "中性"),
    (30.0, "偏弱"),
    (0.0, "弱势"),
]

STATE_FILE_NAME = "strength_weights.json"
ENV_STATE_DIR = "QUANT_LAB_STATE_DIR"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _last_valid(values: Any, default: float = float("nan")) -> float:
    """取最后一个非 NaN 值；全 NaN 返回默认值（按位置取值，兼容 Series）。"""
    if values is None:
        return default
    array = np.asarray(values, dtype=float).ravel()
    if array.size == 0:
        return default
    finite = array[~np.isnan(array)]
    return float(finite[-1]) if finite.size else default


def state_dir() -> Path:
    """状态目录：``QUANT_LAB_STATE_DIR`` 优先，默认 ``<repo>/data/quant_lab``。"""
    raw = (os.getenv(ENV_STATE_DIR) or "").strip()
    if raw:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path
    return Path(__file__).resolve().parents[2] / "data" / "quant_lab"


def weights_path(base_dir: Optional[str | Path] = None) -> Path:
    """权重文件路径：``base_dir`` 给目录时拼默认文件名，给文件路径时原样使用。"""
    if base_dir:
        path = Path(base_dir).expanduser()
        return path if path.suffix else path / STATE_FILE_NAME
    return state_dir() / STATE_FILE_NAME


def normalize_weights(raw: Optional[Dict[str, Any]]) -> Dict[str, float]:
    """把任意输入归一成合法权重：逐维回退默认 → 有界 → 和为 1。"""
    data = raw if isinstance(raw, dict) else {}
    weights: Dict[str, float] = {}
    for name in DIMENSIONS:
        try:
            value = float(data.get(name, DEFAULT_WEIGHTS[name]))
        except (TypeError, ValueError):
            value = DEFAULT_WEIGHTS[name]
        if not math.isfinite(value):
            value = DEFAULT_WEIGHTS[name]
        weights[name] = _clamp(value, MIN_WEIGHT, MAX_WEIGHT)

    # 交替「归一 → 截断」直到同时满足边界与总和约束（可行域存在：4×0.05 ≤ 1 ≤ 4×0.60）。
    for _ in range(12):
        total = sum(weights.values())
        if abs(total - 1.0) <= 1e-9:
            break
        scaled = {name: value / total for name, value in weights.items()}
        weights = {name: _clamp(value, MIN_WEIGHT, MAX_WEIGHT) for name, value in scaled.items()}
    total = sum(weights.values())
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {name: round(value / total, 6) for name, value in weights.items()}


def load_state(base_dir: Optional[str | Path] = None) -> Dict[str, Any]:
    """读取完整权重状态；文件缺失/损坏时返回默认状态（fail-open）。"""
    target = weights_path(base_dir)
    payload: Dict[str, Any] = {
        "version": 1,
        "weights": dict(DEFAULT_WEIGHTS),
        "history": [],
        "source": {"path": str(target), "found": False},
    }
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return payload
    if not isinstance(raw, dict):
        return payload
    payload["weights"] = normalize_weights(raw.get("weights"))
    history = raw.get("history")
    payload["history"] = history[-20:] if isinstance(history, list) else []
    payload["updated_at"] = raw.get("updated_at")
    payload["source"] = {"path": str(target), "found": True}
    return payload


def load_weights(base_dir: Optional[str | Path] = None) -> Dict[str, float]:
    """只取权重（供预测/打分入口使用）。"""
    return load_state(base_dir)["weights"]


def save_weights(
    weights: Dict[str, Any],
    base_dir: Optional[str | Path] = None,
    *,
    meta: Optional[Dict[str, Any]] = None,
) -> Path:
    """原子写入权重状态，并在 history 里追加一条可追溯记录。"""
    target = weights_path(base_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    state = load_state(base_dir)
    normalized = normalize_weights(weights)
    history = list(state.get("history") or [])
    history.append(
        {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "weights": normalized,
            "meta": meta or {},
        }
    )
    payload = {
        "version": 1,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "weights": normalized,
        "history": history[-20:],
    }
    fd, temp_name = tempfile.mkstemp(prefix=".strength_weights.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return target


def band_of(score: Optional[float], bands: Optional[List[Tuple[float, str]]] = None) -> str:
    if score is None or not math.isfinite(float(score)):
        return "未知"
    for floor, label in bands or STRENGTH_BANDS:
        if float(score) >= floor:
            return label
    return (bands or STRENGTH_BANDS)[-1][1]


def _neutral() -> Dict[str, float]:
    return {name: 50.0 for name in DIMENSIONS}


def _score_trend(close: np.ndarray, ma5: np.ndarray, ma10: np.ndarray, ma20: np.ndarray,
                 ma60: np.ndarray, dif: np.ndarray, dea: np.ndarray, hist: np.ndarray) -> float:
    score = 50.0
    last_close = _last_valid(close)
    last_ma20 = _last_valid(ma20)
    if math.isnan(last_close) or math.isnan(last_ma20):
        return 50.0

    score += 12.0 if last_close > last_ma20 else -12.0
    score += 8.0 if _last_valid(ma5) > _last_valid(ma10) else -8.0
    score += 8.0 if _last_valid(ma10) > _last_valid(ma20) else -8.0
    ma60_last = _last_valid(ma60)
    if not math.isnan(ma60_last):
        score += 7.0 if last_ma20 > ma60_last else -7.0

    # MA20 斜率（3 日差分）：只在数值可用时参与，避免 ramp-up 期误判。
    if len(ma20) >= 4 and not math.isnan(ma20[-4]) and not math.isnan(ma20[-1]):
        score += 6.0 if ma20[-1] > ma20[-4] else -6.0

    last_hist = _last_valid(hist)
    if not math.isnan(last_hist):
        score += 8.0 if last_hist > 0 else -8.0
    if _last_valid(dif) > _last_valid(dea):
        score += 5.0
    else:
        score -= 5.0
    return round(_clamp(score, 0.0, 100.0), 2)


def _score_momentum(close: np.ndarray, rsi: np.ndarray, hist: np.ndarray) -> float:
    score = 50.0
    last_rsi = _last_valid(rsi)
    if not math.isnan(last_rsi):
        score += _clamp((last_rsi - 50.0) * 0.6, -20.0, 20.0)

    if len(close) >= 6 and close[-6] > 0:
        ret5 = (close[-1] / close[-6] - 1.0) * 100.0
        score += _clamp(ret5 * 4.0, -15.0, 15.0)

    if len(hist) >= 4 and not np.isnan(hist[-4]) and not np.isnan(hist[-1]):
        score += 5.0 if hist[-1] > hist[-4] else -5.0
    return round(_clamp(score, 0.0, 100.0), 2)


def _score_volume(volume: np.ndarray, close: np.ndarray) -> float:
    if volume.size < 6 or float(np.nanmax(volume)) <= 0:
        return 50.0
    base = np.nanmean(volume[-6:-1])
    if base <= 0:
        return 50.0
    ratio = float(volume[-1]) / float(base)
    score = 50.0 + _clamp((ratio - 1.0) * 25.0, -20.0, 20.0)

    vol_ma20 = rolling_mean(volume, 20, min_periods=10)
    last_ma20 = _last_valid(vol_ma20)
    if not math.isnan(last_ma20) and last_ma20 > 0:
        score += 10.0 if volume[-1] >= last_ma20 else -10.0
    return round(_clamp(score, 0.0, 100.0), 2)


def _score_volatility(close: np.ndarray, atr14: np.ndarray, boll_std: np.ndarray,
                      ma20: np.ndarray) -> float:
    last_close = _last_valid(close)
    last_atr = _last_valid(atr14)
    if math.isnan(last_close) or last_close <= 0 or math.isnan(last_atr):
        return 50.0
    atr_pct = last_atr / last_close * 100.0
    # 2.5% 日振幅视为「有波动但不过热」的基准；离基准越远，可交易性越差。
    score = 70.0 - abs(atr_pct - 2.5) * 10.0

    last_ma20 = _last_valid(ma20)
    last_std = _last_valid(boll_std)
    if not math.isnan(last_ma20) and last_ma20 > 0 and not math.isnan(last_std):
        band_width_pct = last_std * 4.0 / last_ma20 * 100.0
        if band_width_pct > 18.0:
            score -= min(20.0, (band_width_pct - 18.0) * 2.0)
        elif band_width_pct < 4.0:
            score -= 8.0
    return round(_clamp(score, 0.0, 100.0), 2)


def dimension_scores(frame: pd.DataFrame) -> Dict[str, Any]:
    """计算四维得分；样本不足 30 根时返回中性值并标记 ``available=False``。"""
    if frame is None or len(frame) < 30:
        return {"available": False, "reason": "日线不足 30 根", "dimensions": _neutral()}

    close = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(frame["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(frame["low"], errors="coerce").to_numpy(dtype=float)
    volume = pd.to_numeric(frame.get("volume", 0.0), errors="coerce").to_numpy(dtype=float)

    ma5 = rolling_mean(close, 5)
    ma10 = rolling_mean(close, 10)
    ma20 = rolling_mean(close, 20)
    ma60 = rolling_mean(close, 60, min_periods=20)
    boll_std = rolling_std(close, 20, ddof=0)
    dif_raw, dea_raw, hist_raw = macd(pd.Series(close))
    dif = np.asarray(dif_raw, dtype=float)
    dea = np.asarray(dea_raw, dtype=float)
    hist = np.asarray(hist_raw, dtype=float)
    rsi = np.asarray(wilder_rsi(pd.Series(close), 14), dtype=float)
    atr14 = np.asarray(atr(high, low, close, 14), dtype=float)

    scores = {
        "trend": _score_trend(close, ma5, ma10, ma20, ma60, dif, dea, hist),
        "momentum": _score_momentum(close, rsi, hist),
        "volume": _score_volume(volume, close),
        "volatility": _score_volatility(close, atr14, boll_std, ma20),
    }
    return {
        "available": True,
        "dimensions": scores,
        "inputs": {
            "close": round(float(close[-1]), 2),
            "rsi14": round(_last_valid(rsi, 50.0), 2),
            "atr_pct": round(_last_valid(atr14, 0.0) / float(close[-1]) * 100.0, 3)
            if close[-1] > 0 else 0.0,
        },
    }


def composite(scores: Dict[str, float], weights: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按权重合成强度总分与档位。"""
    effective = normalize_weights(weights)
    total = 0.0
    contributions: Dict[str, float] = {}
    for name in DIMENSIONS:
        value = float(scores.get(name, 50.0) or 50.0)
        part = value * effective[name]
        contributions[name] = round(part, 3)
        total += part
    total = round(_clamp(total, 0.0, 100.0), 2)
    return {
        "score": total,
        "band": band_of(total),
        "weights": effective,
        "contributions": contributions,
    }
