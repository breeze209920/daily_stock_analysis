# -*- coding: utf-8 -*-
"""
概率校准应用模块（阶段二）
=========================

把「模型置信度映射」校准为「接近实测概率」：
- 校准表由 scripts/calibrate_intraday_probs.py 生成（isotonic 分段线性 / Platt logit）；
- method="layered"（阶段三 v1.9）：按市场 regime_score 分桶维护独立子表，
  引擎/台账透传 regime+regime_score 选层，无匹配层回退 fallback 子表；
- 本模块只做读取与单调映射，未生成校准表时为恒等映射（不影响任何行为）；
- 校准输出截断到 [0.01, 0.99]；加载/解析失败一律回退恒等（fail-open）。
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

_DEFAULT_FILE = "data/intraday_prob_calibration.json"
_cache: Dict[str, Any] = {}


def _resolve_path() -> Path:
    """每次调用解析校准表路径（env 可热更新，如 WebUI 运行时改配置）。"""
    return Path(os.getenv("INTRADAY_PROB_CALIBRATION_FILE", _DEFAULT_FILE))


def _load_calibration() -> Optional[Dict[str, Any]]:
    try:
        path = _resolve_path()
        if not path.exists():
            return None
        mtime = path.stat().st_mtime_ns
        key = str(path)
        if _cache.get("key") == key and _cache.get("mtime") == mtime:
            return _cache.get("payload")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not payload.get("enabled", False):
            return None
        _cache.update({"key": key, "mtime": mtime, "payload": payload})
        return payload
    except Exception:  # noqa: BLE001 - fail-open
        return None


def clear_cache() -> None:
    """清空校准表缓存（测试/热更新用）。"""
    _cache.clear()


def _piecewise_interp(breaks: List[List[float]], prob: float) -> float:
    xs = [float(b[0]) for b in breaks]
    ys = [float(b[1]) for b in breaks]
    if len(xs) < 2:
        return prob
    if prob <= xs[0]:
        return ys[0]
    if prob >= xs[-1]:
        return ys[-1]
    for i in range(len(xs) - 1):
        x0, x1, y0, y1 = xs[i], xs[i + 1], ys[i], ys[i + 1]
        if prob <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (prob - x0) / (x1 - x0)
    return prob


def _platt_apply(coef: float, intercept: float, prob: float) -> float:
    if coef <= 0:
        # 负斜率会反转概率语义（更高模型概率 → 更低实测概率），拒绝应用
        return float(prob)
    p = min(max(prob, 1e-6), 1.0 - 1e-6)
    z = coef * math.log(p / (1.0 - p)) + intercept
    return 1.0 / (1.0 + math.exp(-z))


def _band_apply(bands: Dict[str, float], score: float) -> float:
    """按 score 分档返回校准概率（0-50/50-60/60-70/70-80/80-100）。"""
    if score >= 80:
        key = "80-100"
    elif score >= 70:
        key = "70-80"
    elif score >= 60:
        key = "60-70"
    elif score >= 50:
        key = "50-60"
    else:
        key = "0-50"
    return float(bands.get(key, 0.5))


def _layer_key(regime: Optional[str], regime_score: Optional[float]) -> str:
    """与校准脚本 scripts/calibrate_intraday_probs.py 保持一致的层键口径。"""
    if regime in ("trend_up", "trend_down"):
        return str(regime)
    if regime == "range" and regime_score is not None:
        if regime_score >= 10.0:
            return "range_strong"
        if regime_score >= -10.0:
            return "range_neutral"
        return "range_weak"
    return "unknown"


def _apply_layer(payload: Dict[str, Any], prob: float, score: Optional[float]) -> float:
    """对单个校准子表应用映射（isotonic/platt/band 三选一）。"""
    method = str(payload.get("method", ""))
    out = float(prob)
    if method == "isotonic" and payload.get("map"):
        out = _piecewise_interp(payload["map"], out)
    elif method == "platt" and payload.get("coef") is not None:
        out = _platt_apply(float(payload["coef"]), float(payload.get("intercept", 0.0)), out)
    elif method == "band" and payload.get("bands") and score is not None:
        out = _band_apply(payload["bands"], float(score))
    return out


def calibrate_probability(prob: float, score: Optional[float] = None,
                          regime: Optional[str] = None,
                          regime_score: Optional[float] = None) -> float:
    """把模型原始概率映射为校准后概率（单调不减）。无校准表时恒等。

    score 可选：band 方法按 score 分档校准（更贴近分桶偏差判据）；
    未提供 score 时 band 方法恒等兜底。
    regime/regime_score 可选：layered 校准表按市场环境选层；
    未提供时回退 fallback 子表（兼容旧调用方）。
    """
    payload = _load_calibration()
    if not payload:
        return float(prob)
    try:
        method = str(payload.get("method", ""))
        out = float(prob)
        if method == "layered" and payload.get("layers"):
            key = _layer_key(regime, regime_score)
            layers = payload["layers"]
            sub = layers.get(key) or layers.get("fallback")
            if sub:
                out = _apply_layer(sub, out, score)
        else:
            out = _apply_layer(payload, out, score)
        if not math.isfinite(out):
            return float(prob)
        return min(0.99, max(0.01, out))
    except Exception:  # noqa: BLE001 - fail-open
        return float(prob)
