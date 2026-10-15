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
import threading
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


# ─────────────────────────────────────────────────────────────────────────────
# 市场条件概率（次日收涨概率的第二层）
# ─────────────────────────────────────────────────────────────────────────────
# 为什么要有这一层（2026-10-15 台账实测）：
#   逐日「收涨比例」在这几个交易日里从 0.176 摆到 0.544（差 3.1 倍）——**日间市场状态
#   才是主方差来源**；而个股自身的量（预测涨跌幅/σ）在同一日内只有很弱的判别力
#   （日间相关系数 0.00~0.15）。用「当日实际收涨比例」当先验做上限测算，Brier 可到
#   0.146，而单股口径为 0.218 —— 空间就在市场层。
# 但注意：**「上一交易日的收涨比例」作为先验是反预测的**（实测 Brier 0.281，比单股口径
#   更差，因为这些日子在 上/下/上 之间翻转）。所以先验必须来自真正的次日大盘预报
#   （market_weather_forecast_service 的口径），而不是市场惯性。
_PRIOR_TTL_SECONDS = float(os.getenv("NEXT_DAY_MARKET_PRIOR_TTL_SECONDS", "1800") or 1800)
_prior_cache: Dict[str, Any] = {"at": 0.0, "key": "", "value": None, "warm": 0.0}
_prior_lock = threading.Lock()
_prior_thread: Optional[threading.Thread] = None


def combine_with_market_prior(
    stock_prob: float, market_prior: Optional[float]
) -> float:
    """把「个股自身概率」与「市场先验概率」合成为一个条件概率（对数几率相加）。

    口径：把两个来源都当作对「次日收涨」的独立证据，在 log-odds 空间相加：

        p = sigmoid( logit(prior) + z_stock )，其中 z_stock = Φ⁻¹(p_stock)

    - ``market_prior`` 为空时返回原概率（与旧口径完全一致，可回滚）；
    - 不做参数拟合：实测「个股信号斜率」在含先验时被拟合到 0（不稳定），
      故采用无参数形式；先验本身的增益由台账逐日技巧分决定是否启用。
    """
    p = min(max(float(stock_prob), 0.01), 0.99)
    if market_prior is None:
        return p
    prior = min(max(float(market_prior), 0.01), 0.99)
    z_stock = math.log(p / (1.0 - p))
    z_prior = math.log(prior / (1.0 - prior))
    combined = z_prior + z_stock
    out = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, combined))))
    return min(0.99, max(0.01, out))


def _fetch_market_prior() -> Optional[Dict[str, Any]]:
    """真正去取先验（可能耗时数秒），只由后台预热线程调用。"""
    try:
        from src.services.market_weather_forecast_service import (
            get_market_weather_forecast_service,
        )

        data = get_market_weather_forecast_service().get_next_day_forecast()
        direction = (data or {}).get("direction") or {}
        up = (direction.get("probabilities") or {}).get("up")
        if up is None:
            return None
        return {
            "prob_up": round(float(up), 4),
            "target_trade_date": (data or {}).get("target_trade_date"),
            "composite_score": direction.get("composite_score"),
            "confidence": direction.get("confidence"),
            "source": "market_weather_forecast",
        }
    except Exception:  # noqa: BLE001 - 先验不可用不得影响个股预测
        return None


def market_prior_up(*, use_cache: bool = True) -> Optional[Dict[str, Any]]:
    """取「下一个交易日大盘收涨」的市场先验；**永不阻塞调用方**（fail-open）。

    来源是仓库自己的次日大盘预报（``market_weather_forecast_service``）的
    ``direction.probabilities.up``。注意口径差异：那是**指数级**方向概率，
    用作「全体个股收涨比例」的先验属近似，必须先用台账逐日核对（见
    ``scripts/audit_next_day_probability.py``）再决定是否让它进入概率数值。

    性能约定：大盘预报冷启动要数秒，而本函数在个股预测热路径上被调用，
    因此**只读缓存、必要时丢一个后台线程去预热**——本次取不到就返回 None，
    调用方按「没有先验」处理，绝不阻塞请求。
    """
    global _prior_thread
    import time

    now = time.monotonic()
    cached = _prior_cache["value"]
    if use_cache and cached is not None and now - float(_prior_cache["at"]) < _PRIOR_TTL_SECONDS:
        return cached

    with _prior_lock:
        running = _prior_thread is not None and _prior_thread.is_alive()
        if not running:
            def _worker() -> None:
                try:
                    value = _fetch_market_prior()
                except Exception:  # noqa: BLE001 - 预热线程任何异常都等价于「先验不可用」
                    value = None
                with _prior_lock:
                    _prior_cache.update({
                        "at": time.monotonic(),
                        "key": str((value or {}).get("target_trade_date") or ""),
                        "value": value,
                        "warm": time.monotonic(),
                    })

            _prior_thread = threading.Thread(
                target=_worker, name="next-day-market-prior", daemon=True)
            _prior_thread.start()
    return cached
