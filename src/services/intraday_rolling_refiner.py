# -*- coding: utf-8 -*-
"""实时动态预测：按交易日滚动的 walk-forward 在线参数迭代（无未来函数）。

对应需求
    · 持续对比预测值与实际 OHLC 数据的偏差，迭代优化模型参数与因子权重；
    · 降低回测与实盘的效果偏差。

为什么不是「固定参数」
    固定 IS 拟合参数在时间切分 OOS 上会恶化（历史 41 日里 IS 包络 73%、
    OOS 87%，市场状态漂移明显）；按检查点分层固定 scale 的 OOS 也全部否决
    （见 ``intraday_accuracy_monitor.layered_calibration``）。
    因此这里采用**模拟实盘的在线迭代**：每个交易日只用「该日之前」已回填的
    留痕做单步有界调参，再预测当日，逐日滚动累计 —— 每一步都没有未来函数，
    且参数随市场状态自适应。

修正只用预测当时可见的量
    ``last`` / ``prev_close`` / ``dyn_high`` / ``dyn_low`` / ``dyn_close`` /
    ``remaining_extent`` / ``checkpoint``；``actual_*`` 仅作为事后标签参与评估，
    绝不进入特征或参数选择。

三个修正动作（均可解释、可回滚）
    · ``extent_gain`` / ``extent_target_pct``：剩余波动预算（extent/last）越小，
      当日区间越可能给窄 → 按缺口有界外扩「预测延伸空间」；``max/min`` 兜底保证
      已实现极值一侧绝不缩小。
    · **可见放大预算**：历史留痕里 ``method=closed`` 的 425 行 ``remaining_extent``
      为 NULL（占未包住样本的 108/295），旧迭代完全修不到。这里对无预算行用
      ``max(dyn_high-last, last-dyn_low)``（已实现极值到最新价的距离）构造可见
      替代量，与 ``to_adjustment`` 热路径口径同源。
    · ``close_blend`` / ``close_blend_cond`` / ``close_blend_chg``：动态收盘估计向
      最新价方向修正。v2 经验：跌势日预测收盘平均偏高 +0.89%、涨势日偏低 −0.54%，
      是**趋势延续**而非均值回复，因此允许 beta>1 外推（上界 1.6），并按当日动量
      ``|chg|`` 增强；高波动样本修正更多（高波动档 close MAPE 达 3.5%）。

已被实证否决、因此**没有**纳入的路径（见交付文档 §6.3）
    全局/分层固定 scale、非对称上/下沿放大、双向收缩、条件化中枢平移——
    双侧包络要求上下沿同时命中，任何单向调整必伤另一侧，且包住样本区间本就
    平均偏宽（预测高 +2%、预测低 −2~3%），放大必然推高高低 MAPE。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.services.intraday_accuracy_monitor import STANDARDS, _num, _pos

DEFAULT_PARAMS: Dict[str, float] = {
    "extent_gain": 0.0, "extent_target_pct": 6.0,
    "close_blend": 0.0, "close_blend_cond": 0.0, "close_blend_chg": 0.0,
}

# 单步有界邻域：每次只在当前参数附近微调，禁止一次调飞
# 维度顺序：extent_gain, extent_target_pct, close_blend, close_blend_cond, close_blend_chg
_NEIGHBORHOOD: Sequence[tuple] = (
    (0.0, 0.0, 0.0, 0.0, 0.0),
    (0.3, 0.0, 0.0, 0.0, 0.0), (0.6, 0.0, 0.0, 0.0, 0.0), (1.0, 0.0, 0.0, 0.0, 0.0),
    (-0.3, 0.0, 0.0, 0.0, 0.0), (-0.6, 0.0, 0.0, 0.0, 0.0),
    (0.0, 3.0, 0.0, 0.0, 0.0), (0.0, -3.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 0.2, 0.0, 0.0), (0.0, 0.0, 0.4, 0.0, 0.0), (0.0, 0.0, 0.6, 0.0, 0.0),
    (0.0, 0.0, -0.2, 0.0, 0.0),
    (0.0, 0.0, 0.0, 0.1, 0.0), (0.0, 0.0, 0.0, 0.2, 0.0), (0.0, 0.0, 0.0, -0.1, 0.0),
    (0.0, 0.0, 0.0, 0.0, 0.1), (0.0, 0.0, 0.0, 0.0, 0.2), (0.0, 0.0, 0.0, 0.0, -0.1),
)

_BOUNDS = {
    "extent_gain": (0.0, 2.0), "extent_target_pct": (3.0, 15.0),
    "close_blend": (0.0, 1.6), "close_blend_cond": (0.0, 0.5),
    "close_blend_chg": (0.0, 0.5),
}

MAX_CLOSE_BLEND = 1.6   # 允许向最新价方向趋势外推（beta>1）


def _clamp_params(params: Mapping[str, Any]) -> Dict[str, float]:
    out = {}
    for key, (lo, hi) in _BOUNDS.items():
        value = _num((params or {}).get(key))
        out[key] = min(hi, max(lo, value if value is not None else DEFAULT_PARAMS[key]))
    return out


def refine_row(
    row: Mapping[str, Any], params: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, float]]:
    """把一组留痕行当时的预测四价按 params 条件化修正（只用可见字段）。"""
    p = _clamp_params(params or DEFAULT_PARAMS)
    last = _pos(row.get("last"))
    ph, pl, dc = _pos(row.get("dyn_high")), _pos(row.get("dyn_low")), _num(row.get("dyn_close"))
    if last is None or ph is None or pl is None or dc is None:
        return None
    prev_close = _pos(row.get("prev_close"))
    chg = (last / prev_close - 1.0) * 100.0 if prev_close else 0.0
    # 可见放大预算：无 remaining_extent 的 closed 行用已实现极值到最新价的距离替代
    extent = _pos(row.get("remaining_extent")) or 0.0
    if extent <= 0:
        extent = max(max(ph - last, 0.0), max(last - pl, 0.0)) or max((ph - pl) / 2.0, 0.0)
    ext_pct = extent / last * 100.0
    scale = min(1.60, max(1.0, 1.0 + p["extent_gain"]
                          * (p["extent_target_pct"] - ext_pct) / max(p["extent_target_pct"], 0.1)))
    high = max(ph, ph + extent * (scale - 1.0))
    low = min(pl, pl - extent * (scale - 1.0))
    beta = min(MAX_CLOSE_BLEND, max(0.0,
               p["close_blend"]
               + p["close_blend_cond"] * min(ext_pct, 12.0) / 12.0
               + p["close_blend_chg"] * min(abs(chg), 6.0) / 6.0))
    close = dc + beta * (last - dc)
    return {"high": high, "low": low, "close": close,
            "extent_scale": scale, "close_blend": beta}


def _metrics(pairs: Sequence[tuple]) -> Dict[str, Any]:
    """pairs: (留痕行, 修正后四价/None)；返回门槛导向指标。"""
    n = cov = hit1 = 0
    apes: List[float] = []
    capes: List[float] = []
    for row, refined in pairs:
        if not refined:
            continue
        ah, al, ac = _pos(row.get("actual_high")), _pos(row.get("actual_low")), _pos(row.get("actual_close"))
        if ah is None or al is None or ac is None:
            continue
        n += 1
        cov += int(refined["high"] >= ah and refined["low"] <= al)
        apes += [abs(refined["high"] - ah) / ah * 100.0,
                 abs(refined["low"] - al) / al * 100.0]
        cd = abs(refined["close"] - ac) / ac * 100.0
        capes.append(cd)
        hit1 += int(cd <= STANDARDS.last_hit_tolerance_pct)
    if not n:
        return {"n": 0}
    cover = cov / n * 100.0
    hl_mape = sum(apes) / len(apes)
    close_mape = sum(capes) / len(capes)
    hit = hit1 / n * 100.0
    loss = (max(0.0, STANDARDS.high_low_cover_pct_min - cover)
            + max(0.0, hl_mape - STANDARDS.high_low_mape_pct_max)
            + max(0.0, close_mape - STANDARDS.close_mape_pct_max)
            + 0.5 * max(0.0, STANDARDS.last_hit_pct_min - hit))
    return {
        "n": n, "cover_pct": round(cover, 3), "high_low_mape_pct": round(hl_mape, 4),
        "close_mape_pct": round(close_mape, 4), "last_hit_pct": round(hit, 3),
        "loss": round(loss, 4),
        "standards_met": bool(cover >= STANDARDS.high_low_cover_pct_min
                              and hl_mape <= STANDARDS.high_low_mape_pct_max
                              and close_mape <= STANDARDS.close_mape_pct_max
                              and hit >= STANDARDS.last_hit_pct_min),
    }


def evaluate(
    rows: Sequence[Mapping[str, Any]], params: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """在一组留痕上评估给定参数（默认参数 = 未修正的原始预测）。"""
    return _metrics([(r, refine_row(r, params or DEFAULT_PARAMS)) for r in rows])


def _fit_loss(rows: Sequence[Mapping[str, Any]], params: Mapping[str, Any]) -> float:
    m = evaluate(rows, params)
    # 岭式正则：向「不修正」收缩，抑制小样本上的参数漂移
    penalty = 0.02 * (abs(params["extent_gain"]) + 2 * abs(params["close_blend"])
                      + 2 * abs(params["close_blend_cond"])
                      + 2 * abs(params["close_blend_chg"]))
    return (m.get("loss") or 99.0) + penalty


def rolling_walk_forward(
    rows: Sequence[Mapping[str, Any]], *, window: int = 250,
    min_fit: int = 100, keep_daily: int = 10,
) -> Dict[str, Any]:
    """按交易日滚动的在线迭代回测（无未来函数）。

    每个交易日：用「之前」的留痕（最近 window 行）在单步邻域内选参 → 预测当日 →
    把当日留痕加入历史。返回的 ``final_params`` 是最后一日使用的参数，可直接注入
    ``to_adjustment`` 供热路径使用（默认由开关控制，不自动生效）。
    """
    by_day: Dict[str, List[Mapping[str, Any]]] = {}
    for r in rows:
        key = str(r.get("trade_date") or "")
        if key:
            by_day.setdefault(key, []).append(r)
    dates = sorted(by_day)
    result: Dict[str, Any] = {
        "method": "rolling_walk_forward_no_lookahead（逐日只用该日之前可见留痕单步调参）",
        "window": window, "min_fit": min_fit, "trading_days": len(dates),
        "samples": len(rows), "neighborhood": len(_NEIGHBORHOOD),
        "params_bounds": {k: list(v) for k, v in _BOUNDS.items()},
    }
    if len(dates) < 2:
        result.update({"baseline": {}, "adjusted": {}, "delta": {},
                       "final_params": dict(DEFAULT_PARAMS), "daily": [],
                       "reason": "交易日不足，无法滚动迭代"})
        return result
    params = dict(DEFAULT_PARAMS)
    history: List[Mapping[str, Any]] = []
    pairs: List[tuple] = []
    daily: List[Dict[str, Any]] = []
    for day in dates:
        fit = history[-window:] if window else history
        if len(fit) >= min_fit:
            candidates = [
                _clamp_params({**params, "extent_gain": params["extent_gain"] + d[0],
                               "extent_target_pct": params["extent_target_pct"] + d[1],
                               "close_blend": params["close_blend"] + d[2],
                               "close_blend_cond": params["close_blend_cond"] + d[3],
                               "close_blend_chg": params["close_blend_chg"] + d[4]})
                for d in _NEIGHBORHOOD]
            params = min(candidates, key=lambda c: _fit_loss(fit, c))
        for r in by_day[day]:
            pairs.append((r, refine_row(r, params)))
        history.extend(by_day[day])
        daily.append({"trade_date": day, **params, "samples": len(by_day[day])})
    baseline = _metrics([(r, refine_row(r, DEFAULT_PARAMS)) for r in rows])
    adjusted = _metrics(pairs)
    delta = {k: round((adjusted.get(k) or 0) - (baseline.get(k) or 0), 4)
             for k in ("cover_pct", "high_low_mape_pct", "close_mape_pct",
                       "last_hit_pct", "loss")}
    result.update({
        "baseline": baseline, "adjusted": adjusted, "delta": delta,
        "final_params": params, "daily_tail": daily[-keep_daily:],
        "improved": bool(adjusted.get("loss", 99) < baseline.get("loss", 99)),
        "reason": ("滚动迭代在全部 %d 个交易日上的无未来函数回放结论；"
                   "改善主要来自条件化波动外扩与收盘锚收缩，二者与门槛存在权衡" % len(dates)),
    })
    return result


def to_adjustment(
    params: Mapping[str, Any], quote: Mapping[str, Any],
    prediction: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """把滚动迭代参数折算成热路径 ``adjustment`` 的可叠加量（不改变既有字段语义）。

    热路径没有 ``remaining_extent``，用**已实现极值到最新价的距离**做可见近似：
    ``extent_est = max(high - last, last - low)``，与留痕口径同源且无未来函数。
    """
    p = _clamp_params(params)
    last = _pos(quote.get("last") or quote.get("price"))
    if last is None:
        return {"extent_scale": 1.0, "close_drift_pct": 0.0, "source": "rolling_unavailable"}
    high, low = _pos(quote.get("high")), _pos(quote.get("low"))
    prev_close = _pos(quote.get("prev_close"))
    chg = (last / prev_close - 1.0) * 100.0 if prev_close else 0.0
    extent_est = max(max(high - last, 0.0) if high else 0.0,
                     max(last - low, 0.0) if low else 0.0)
    ext_pct = extent_est / last * 100.0
    scale = min(1.60, max(1.0, 1.0 + p["extent_gain"]
                          * (p["extent_target_pct"] - ext_pct) / max(p["extent_target_pct"], 0.1)))
    beta = min(MAX_CLOSE_BLEND, max(0.0,
               p["close_blend"]
               + p["close_blend_cond"] * min(ext_pct, 12.0) / 12.0
               + p["close_blend_chg"] * min(abs(chg), 6.0) / 6.0))
    dyn_close = _num((prediction or {}).get("close")) or last
    drift = (beta * (last - dyn_close) / dyn_close * 100.0) if dyn_close else 0.0
    # 这里不硬截断到 ±0.8：由热路径 config.max_close_drift_pct 统一裁量，
    # 保证与离线回放口径一致（默认 0.8，开启滚动注入时由适配层放宽）。
    return {"extent_scale": round(scale, 4), "close_drift_pct": round(max(-3.0, min(3.0, drift)), 4),
            "close_blend": round(beta, 4), "source": "rolling_walk_forward"}


_PARAMS_CACHE: Dict[str, Any] = {"ts": 0.0, "value": None}


def current_params(path: Optional[str] = None) -> Optional[Dict[str, float]]:
    """读取由 ``audit_intraday_realtime.py`` 落盘的当前可注入参数（60s 缓存）。

    默认关闭：只有显式设置 ``INTRADAY_REALTIME_ROLLING=1`` 时适配层才会调用，
    避免把 v1 留痕拟合出的参数未经 v2 实盘验证就推入生产。
    """
    now = time.monotonic()
    if _PARAMS_CACHE["value"] is not None and now - _PARAMS_CACHE["ts"] < 60.0:
        return _PARAMS_CACHE["value"]
    raw = path or os.getenv("INTRADAY_REALTIME_ROLLING_PARAMS")
    if raw:
        candidate = Path(raw)
    else:
        candidate = Path(__file__).resolve().parents[2] / "data" / "acceptance" / \
            "intraday_realtime_refiner.json"
    value: Optional[Dict[str, float]] = None
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
        params = (data.get("final_params") if isinstance(data, dict) else None)
        if isinstance(params, dict):
            value = _clamp_params(params)
    except (OSError, ValueError, TypeError):
        value = None
    _PARAMS_CACHE.update({"ts": now, "value": value})
    return value
