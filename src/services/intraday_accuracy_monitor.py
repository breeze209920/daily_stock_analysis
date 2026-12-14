# -*- coding: utf-8 -*-
"""实时预测效果校验、参数/权重迭代与持续监控（实时动态板块迭代第二层）。

对应需求
    · 持续对比预测值与实际 OHLC 数据的偏差，迭代优化模型参数与因子权重；
    · 明确区分「回测有效」与「实盘有效」的验证标准；
    · 建立实盘效果的持续监控体系（延迟 <1s、稳定性 99.9%、无数据丢失/计算异常）。

诚实口径（与 docs/intraday-quant-standard.md 一致）
    回测有效 ≠ 实盘有效。回测是**无未来函数的 walk-forward 离线重放**，只证明
    「在历史分布上参数没过拟合到离谱」；实盘有效必须由**线上留痕**
    （src/services/intraday_four_price_ledger.py 的 checkpoint 台账）在足够交易日后
    独立判定，且要求延迟 / 可用性 / 数据完整性达标、实盘误差与回测误差落在容忍带内。
    两者任一不达标都不允许把因子权重放大到实盘（ML 信号同理，见 §10.11）。

所有阈值集中在 ``ValidationStandards``，可通过环境变量/配置覆盖，便于迭代。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

PRICE_KEYS = ("open", "high", "low", "close", "last")


@dataclass(frozen=True)
class ValidationStandards:
    """预设量化验收指标（2026-12-13 实时动态板块迭代，可按实盘积累再调）。"""

    latency_p99_ms: float = 1000.0          # 实时预测延迟 < 1 秒（p99）
    availability_pct: float = 99.9         # 实盘运行稳定性
    data_loss_pct_max: float = 0.1         # 无数据丢失（缺失行情/留痕占比上限）
    compute_error_pct_max: float = 0.1     # 计算异常占比上限
    # 阶段一门槛（2026-12-13）：基于线上 41 个交易日 / 1231 条 v1 留痕基线校准，
    # 要求相对基线有可验证改善；随 v2 样本积累再滚动收紧（理论目标见文档）。
    # 基线：close MAPE 2.19% / 高低 MAPE 2.34% / 包络 76% / 1% 容差命中 52.97%
    high_low_mape_pct_max: float = 2.2     # 日内高/低点预测 MAPE
    high_low_cover_pct_min: float = 80.0   # 高/低包络率（预测高≥实际高、预测低≤实际低）
    close_mape_pct_max: float = 2.0        # 最新价/收盘预测 MAPE
    last_hit_pct_min: float = 55.0         # 最新价偏差 ≤ last_hit_tolerance_pct 的命中率
    last_hit_tolerance_pct: float = 1.0
    direction_hit_pct_min: float = 60.0    # 方向命中率（相对恒定基线的边际要求见下）
    baseline_margin_pct_min: float = 0.0   # 相对「照抄昨收」基线需有非负边际
    backtest_min_samples: int = 500        # 回测有效最小样本
    live_min_trading_days: int = 20        # 实盘有效最小交易日数
    live_mape_drift_pp_max: float = 0.8    # 实盘 vs 回测 MAPE 偏差容忍（百分点）
    calibration_min_samples: int = 200     # 权重/参数迭代最小样本
    calibration_step: float = 0.05         # 单步迭代幅度（防止一次调飞）
    stability_min_samples: int = 100       # 稳定性判定最小样本（不足则「未观测」，非不达标）


STANDARDS = ValidationStandards()


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _pos(value: Any) -> Optional[float]:
    out = _num(value)
    return out if (out is not None and out > 0) else None


def _mean(values: Sequence[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * min(1.0, max(0.0, q))
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _ape(pred: Optional[float], actual: Optional[float]) -> Optional[float]:
    p, a = _pos(pred), _pos(actual)
    if p is None or a is None:
        return None
    return abs(p - a) / a * 100.0


def _signed_dev(pred: Optional[float], actual: Optional[float]) -> Optional[float]:
    p, a = _pos(pred), _pos(actual)
    if p is None or a is None:
        return None
    return (p - a) / a * 100.0


def evaluate_prediction(
    predicted: Mapping[str, Any], actual: Mapping[str, Any],
    *, prev_close: Optional[float] = None, standards: ValidationStandards = STANDARDS,
) -> Dict[str, Any]:
    """单样本逐价位偏差（预测 vs 实际 OHLC），不含任何未来信息。"""
    by_key: Dict[str, Dict[str, Optional[float]]] = {}
    for key in PRICE_KEYS:
        p, a = _num(predicted.get(key)), _num(actual.get(key))
        by_key[key] = {
            "predicted": p, "actual": a,
            "ape_pct": _ape(p, a), "dev_pct": _signed_dev(p, a),
        }
    apes = [v["ape_pct"] for v in by_key.values() if v["ape_pct"] is not None]
    high_p, high_a = by_key["high"]["predicted"], by_key["high"]["actual"]
    low_p, low_a = by_key["low"]["predicted"], by_key["low"]["actual"]
    last_p, last_a = by_key["last"]["predicted"], by_key["last"]["actual"]
    close_p, close_a = by_key["close"]["predicted"], by_key["close"]["actual"]
    envelope = None
    if None not in (high_p, high_a, low_p, low_a):
        envelope = bool(high_p >= high_a and low_p <= low_a)
    last_ape = _ape(last_p or close_p, last_a or close_a)
    # 方向：预测收盘相对前收的方向 vs 实际收盘相对前收的方向
    direction_hit = None
    pc = _pos(prev_close) or _pos(actual.get("prev_close"))
    if pc is not None and close_p is not None and close_a is not None:
        direction_hit = bool((close_p - pc) * (close_a - pc) >= 0
                             or (close_p == pc and close_a == pc))
    return {
        "by_price": by_key,
        "mape_pct": round(_mean(apes), 4) if apes else None,
        "high_ape_pct": by_key["high"]["ape_pct"],
        "low_ape_pct": by_key["low"]["ape_pct"],
        "close_ape_pct": by_key["close"]["ape_pct"] or last_ape,
        "last_ape_pct": last_ape,
        "last_hit": (None if last_ape is None else last_ape <= standards.last_hit_tolerance_pct),
        "envelope_ok": envelope,
        "direction_hit": direction_hit,
        "baseline_ape_pct": (_ape(pc, close_a) if pc is not None else None),
    }


def aggregate(samples: Sequence[Mapping[str, Any]],
              standards: ValidationStandards = STANDARDS) -> Dict[str, Any]:
    """汇总一组 ``evaluate_prediction`` 结果（回测或实盘留痕通用）。"""
    if not samples:
        return {"samples": 0, "standards_met": False, "reason": "无样本"}
    def _collect(key: str) -> List[float]:
        return [float(s[key]) for s in samples if s.get(key) is not None]
    mape = _collect("mape_pct")
    hl = _collect("high_ape_pct") + _collect("low_ape_pct")
    close = _collect("close_ape_pct")
    cover = [bool(s["envelope_ok"]) for s in samples if s.get("envelope_ok") is not None]
    hits = [bool(s["last_hit"]) for s in samples if s.get("last_hit") is not None]
    dirs = [bool(s["direction_hit"]) for s in samples if s.get("direction_hit") is not None]
    base = _collect("baseline_ape_pct")
    over = _collect("high_ape_pct")
    lowr = _collect("low_ape_pct")
    out = {
        "samples": len(samples),
        "mape_pct": round(_mean(mape), 4) if mape else None,
        "high_low_mape_pct": round(_mean(hl), 4) if hl else None,
        "close_mape_pct": round(_mean(close), 4) if close else None,
        "envelope_pct": round(sum(cover) / len(cover) * 100, 2) if cover else None,
        "last_hit_pct": round(sum(hits) / len(hits) * 100, 2) if hits else None,
        "direction_hit_pct": round(sum(dirs) / len(dirs) * 100, 2) if dirs else None,
        "baseline_mape_pct": round(_mean(base), 4) if base else None,
        "high_bias_pct": round(_mean(over), 4) if over else None,
        "low_bias_pct": round(_mean(lowr), 4) if lowr else None,
    }
    out["baseline_margin_pct"] = (
        round(out["baseline_mape_pct"] - out["mape_pct"], 4)
        if out["baseline_mape_pct"] is not None and out["mape_pct"] is not None else None)
    out["standards_met"] = bool(
        (out["high_low_mape_pct"] is None or out["high_low_mape_pct"] <= standards.high_low_mape_pct_max)
        and (out["envelope_pct"] is None or out["envelope_pct"] >= standards.high_low_cover_pct_min)
        and (out["close_mape_pct"] is None or out["close_mape_pct"] <= standards.close_mape_pct_max)
        and (out["last_hit_pct"] is None or out["last_hit_pct"] >= standards.last_hit_pct_min)
        and (out["direction_hit_pct"] is None or out["direction_hit_pct"] >= standards.direction_hit_pct_min)
        and (out["baseline_margin_pct"] is None
             or out["baseline_margin_pct"] >= standards.baseline_margin_pct_min))
    return out


def calibrate(
    samples: Sequence[Mapping[str, Any]], *,
    current: Optional[Mapping[str, float]] = None,
    standards: ValidationStandards = STANDARDS,
) -> Dict[str, Any]:
    """基于历史偏差**单步有界**迭代参数与因子权重（闭环，不过拟合）。

    迭代规则（可解释、可回滚）：
      · ``extent_scale``：高/低系统性低估（预测高 < 实际高、预测低 > 实际低）时上调，
        系统性高估时下调；用包络率与 high/low 偏差共同决定，步长 ≤ calibration_step；
      · ``close_drift_scale``：收盘偏差均值（有符号）持续偏向一侧时反向微调；
      · ``weights``：只对样本足够、且误差与该因子贡献明显相关的维度做 ±step 收缩，
        其余权重保持不变（岭式收缩到 1.0，避免权重漂移）。
    样本不足时返回 ``applied=False``，绝不拿小样本调参。
    """
    base = dict(current or {})
    if len(samples) < standards.calibration_min_samples:
        return {
            "applied": False, "reason": "样本不足 %d < %d，保持现有参数" % (
                len(samples), standards.calibration_min_samples),
            "parameters": {
                "extent_scale": round(float(base.get("extent_scale", 1.0)), 3),
                "close_drift_scale": round(float(base.get("close_drift_scale", 1.0)), 3),
            },
            "weights": {k: v for k, v in base.items() if k.startswith("w_")},
        }
    hi_dev, lo_dev, close_dev = [], [], []
    for s in samples:
        bp = s.get("by_price") or {}
        for key, bucket in (("high", hi_dev), ("low", lo_dev), ("close", close_dev)):
            dev = _num((bp.get(key) or {}).get("dev_pct"))
            if dev is not None:
                bucket.append(dev)
    aggr = aggregate(samples, standards)
    step = standards.calibration_step
    extent = float(base.get("extent_scale", 1.0))
    envelope = aggr.get("envelope_pct")
    # 包络率是主信号：低于目标说明高低点给窄了，按缺口比例微调（单步 ≤ step）
    hl_mape = aggr.get("high_low_mape_pct")
    tradeoff = None
    if envelope is not None:
        gap = (standards.high_low_cover_pct_min - envelope) / 100.0
        if gap > 0 and (hl_mape is None or hl_mape <= standards.high_low_mape_pct_max):
            extent += max(0.0, min(step, gap))
        elif gap > 0 and hl_mape is not None:
            # 包络不足但区间整体已偏宽：两个目标冲突，单步全局缩放必然顾此失彼
            # （影子回放显示 +4% extent 可 +2.48pp 包络但 +5.15pp 高低 MAPE）。
            # 此时保持参数不动，等待按 regime / 板块分层校准，而不是全局硬调。
            tradeoff = "包络不足与区间偏宽并存，全局缩放会造成多目标冲突；本轮参数不动，建议分层校准"
        elif envelope >= standards.high_low_cover_pct_min + 8.0 and \
                (hl_mape or 0) > standards.high_low_mape_pct_max:
            extent -= step / 2
    # 方向性偏差：高点系统性低估（dev<0）且低点系统性高估（dev>0）→ 波动空间给窄；
    # 反之给宽。用**有符号**偏差，避免与上面包络信号互相抵消时误判为 0。
    hi_signed, lo_signed = _mean(hi_dev), _mean(lo_dev)
    if hi_signed is not None and lo_signed is not None:
        narrow = (max(0.0, -hi_signed) + max(0.0, lo_signed)) / 2.0
        wide = (max(0.0, hi_signed) + max(0.0, -lo_signed)) / 2.0
        directional = max(-step, min(step, (narrow - wide) / 10.0))
        # 包络率未达标时**不允许缩小**波动空间：历史 v1 数据里「区间整体偏宽」
        # 与「24% 的波动日没包住」并存，缩小会显著恶化包络率（影子回放已验证）。
        if envelope is not None and envelope < standards.high_low_cover_pct_min:
            directional = max(0.0, directional)
        extent += directional
    if envelope is not None and envelope < standards.high_low_cover_pct_min:
        extent = max(float(base.get("extent_scale", 1.0)), extent)
    extent = max(0.70, min(1.60, extent))
    drift = float(base.get("close_drift_scale", 1.0))
    cdev = _mean(close_dev)
    if cdev is not None:
        drift += max(-step, min(step, -cdev / 5.0))  # 系统性高估 → 缩小漂移
    drift = max(0.5, min(1.5, drift))
    # 权重：只做向 1.0 的收缩，不做放大（实盘放大须单独通过 live_effective 门槛）
    weights = {}
    for key, value in base.items():
        if key.startswith("w_"):
            weights[key] = round(float(value) + (1.0 - float(value)) * step, 3)
    return {
        "applied": True,
        "samples": len(samples),
        "aggregate": aggr,
        "parameters": {"extent_scale": round(extent, 3), "close_drift_scale": round(drift, 3)},
        "weights": weights,
        "tradeoff": tradeoff,
        "reason": (tradeoff or "单步有界迭代（步长 %.3f）；权重只收缩不放大，实盘放大需 live_effective" % step),
    }


LAYER_SCALE_GRID: Sequence[float] = (1.0, 1.05, 1.10, 1.15, 1.20, 1.30, 1.40, 1.60)


def _layer_metrics(
    rows: Sequence[Mapping[str, Any]], scale: float,
    standards: ValidationStandards = STANDARDS,
) -> Dict[str, Any]:
    """按给定 extent_scale 回放一组留痕，返回门槛导向指标。

    与 ``next_day_live_monitor._dynamic_four_price`` 的 ``extent *= extent_scale``
    同口径：``scale`` 是**相对台账真实预测延伸空间的外扩比例**，即
    ``high + remaining_extent * (scale - 1)``。因此 ``scale=1.0`` 严格等于台账
    真实预测（与 ``accuracy()`` / walk-forward 回测口径一致，不另造基线）；
    max/min 兜底保证已实现极值一侧绝不缩小。无 ``remaining_extent`` 的行不缩放。
    """
    cover, n, apes, hi_dev, lo_dev, both_pos, both_neg, pairs = 0, 0, [], [], [], 0, 0, 0
    for r in rows:
        last = _pos(r.get("last"))
        ph, pl = _pos(r.get("dyn_high")), _pos(r.get("dyn_low"))
        ah, al = _pos(r.get("actual_high")), _pos(r.get("actual_low"))
        if None in (last, ph, pl, ah, al):
            continue
        extent = _pos(r.get("remaining_extent"))
        extra = extent * (scale - 1.0) if extent else 0.0
        h = max(ph, ph + extra)
        low = min(pl, pl - extra)
        n += 1
        cover += int(h >= ah and low <= al)
        apes += [abs(h - ah) / ah * 100.0, abs(low - al) / al * 100.0]
        hd, ld = (h - ah) / ah * 100.0, (low - al) / al * 100.0
        hi_dev.append(hd)
        lo_dev.append(ld)
        pairs += 1
        both_pos += int(hd > 0 and ld > 0)
        both_neg += int(hd < 0 and ld < 0)
    if not n:
        return {"n": 0}
    cover_pct = cover / n * 100.0
    hl_mape = _mean(apes)
    # 门槛导向 loss：两个验收目标「包络率 ≥ min」「高低 MAPE ≤ max」的缺口之和。
    # 缩放同时影响两者，故能自然暴露「包络不足 vs 区间偏宽」的多目标冲突。
    loss = max(0.0, standards.high_low_cover_pct_min - cover_pct) + \
        max(0.0, (hl_mape or 0.0) - standards.high_low_mape_pct_max)
    return {
        "n": n, "cover_pct": round(cover_pct, 3),
        "high_low_mape_pct": round(hl_mape, 4) if hl_mape is not None else None,
        "loss": round(loss, 4),
        "hi_signed_pct": round(_mean(hi_dev) or 0.0, 4),
        "lo_signed_pct": round(_mean(lo_dev) or 0.0, 4),
        "both_positive_pct": round(both_pos / pairs * 100.0, 2) if pairs else None,
        "both_negative_pct": round(both_neg / pairs * 100.0, 2) if pairs else None,
    }


def _regime_hint(metrics: Mapping[str, Any]) -> str:
    hi, lo = metrics.get("hi_signed_pct") or 0.0, metrics.get("lo_signed_pct") or 0.0
    both_pos = metrics.get("both_positive_pct") or 0.0
    if abs(hi) < 0.5 and abs(lo) < 0.5:
        return "已收敛：区间中枢与宽度基本无偏，无需调参"
    if both_pos >= 30.0 or (hi > 0 and lo > 0) or (hi < 0 and lo < 0):
        return "中枢平移主导：宜校准 close/中枢漂移，缩放无效"
    if hi > 0 and lo < 0:
        return "区间平均偏宽但尾部未包住：全局缩放互斥，宜条件化放大或分层处理"
    return "区间平均偏窄：可评估有界放大"


def _apply_overall_guard(
    adopted: Dict[str, float], overall: Mapping[str, Any], min_gain: float,
) -> tuple[Dict[str, float], Dict[str, float], Optional[str]]:
    """整体护栏：合并全部 OOS 后 loss 未改善则回退所有层（防挑好看层调参）。"""
    if not adopted:
        return adopted, {}, None
    gain = -((overall.get("delta") or {}).get("loss") or 0.0)
    if gain >= min_gain:
        return adopted, {}, None
    return {}, dict(adopted), (
        "单层 OOS 通过但整体 OOS loss 未改善（%+.3f，需 ≤ -%.3f），"
        "按整体护栏回退全部层" % (-gain, min_gain))


def layered_calibration(
    rows: Sequence[Mapping[str, Any]], *,
    standards: ValidationStandards = STANDARDS,
    min_fit: int = 50, min_oos: int = 20, min_gain: float = 0.5,
    grid: Sequence[float] = LAYER_SCALE_GRID,
) -> Dict[str, Any]:
    """分层参数迭代：**按检查点分层 + 时间切分样本外验证**的有界网格搜索。

    动机：全局 ``extent_scale`` 在「包络不足」与「区间整体偏宽」并存时必然顾此失彼
    （见 ``calibrate`` 的 tradeoff 与影子回放）。各检查点的预测难度差异极大
    （早盘波动未展开 / 尾盘极值基本已实现），因此按 checkpoint 分层单独搜索。

    防过拟合护栏（缺一不可）：
      · 拟合只用切分日之前的留痕，OOS 只用之后的留痕（**无未来函数**）；
      · 每层拟合/OOS 最小样本数门槛，网格被硬限制在 ``[1.0, 1.60]``；
      · 只有 OOS loss 改善 ≥ ``min_gain`` 的层才采纳，其余一律退回 1.0；
      · 输出 ``overall`` 全量 OOS 回放，验证整体确实改善（而非单挑好看的层）。
    """
    usable = [r for r in rows if str(r.get("trade_date") or "") and str(r.get("checkpoint") or "")]
    dates = sorted({str(r["trade_date"]) for r in usable})
    out: Dict[str, Any] = {
        "applied": False,
        "method": "checkpoint_layered_grid + time_split_oos_no_lookahead",
        "grid": list(grid), "min_fit": min_fit, "min_oos": min_oos, "min_gain": min_gain,
        "samples": len(usable), "trading_days": len(dates),
        "layers": [], "adopted": {}, "overall": None,
        "reason": "样本不足，保持全局参数",
    }
    if len(dates) < 6 or len(usable) < min_fit * 2:
        return out
    cut = dates[int(len(dates) * 0.66)]
    fit = [r for r in usable if str(r["trade_date"]) < cut]
    oos = [r for r in usable if str(r["trade_date"]) >= cut]
    out.update({
        "cut_date": cut, "fit_samples": len(fit), "oos_samples": len(oos),
        "fit_dates": len({str(r["trade_date"]) for r in fit}),
        "oos_dates": len({str(r["trade_date"]) for r in oos}),
    })
    by_fit: Dict[str, List[Mapping[str, Any]]] = {}
    by_oos: Dict[str, List[Mapping[str, Any]]] = {}
    for r in fit:
        by_fit.setdefault(str(r["checkpoint"]), []).append(r)
    for r in oos:
        by_oos.setdefault(str(r["checkpoint"]), []).append(r)

    adopted: Dict[str, float] = {}
    for key in sorted(set(by_fit) | set(by_oos)):
        f, o = by_fit.get(key, []), by_oos.get(key, [])
        base = _layer_metrics(f + o, 1.0, standards)
        layer: Dict[str, Any] = {
            "key": key, "n": len(f) + len(o), "n_fit": len(f), "n_oos": len(o),
            "baseline": base, "regime_hint": _regime_hint(base), "adopted": False,
        }
        if len(f) >= min_fit and len(o) >= min_oos:
            best = min(grid, key=lambda s: (_layer_metrics(f, s, standards).get("loss") or 0.0))
            f_base, f_best = _layer_metrics(f, 1.0, standards), _layer_metrics(f, best, standards)
            o_base, o_best = _layer_metrics(o, 1.0, standards), _layer_metrics(o, best, standards)
            gain = (o_base.get("loss") or 0.0) - (o_best.get("loss") or 0.0)
            layer.update({
                "best_scale": best,
                "fit_loss": {"baseline": f_base.get("loss"), "adjusted": f_best.get("loss")},
                "oos_loss": {"baseline": o_base.get("loss"), "adjusted": o_best.get("loss")},
                "oos_gain": round(gain, 4),
                "oos_metrics": {"baseline": o_base, "adjusted": o_best},
                "adopted": bool(best != 1.0 and gain >= min_gain),
            })
            if layer["adopted"]:
                adopted[key] = float(best)
        out["layers"].append(layer)

    def _apply(seq: Sequence[Mapping[str, Any]], scales: Mapping[str, float]) -> Dict[str, Any]:
        if not scales:
            return _layer_metrics(seq, 1.0, standards)
        parts = [_layer_metrics([r for r in seq if str(r["checkpoint"]) == k], s, standards)
                 for k, s in scales.items()]
        rest = [r for r in seq if str(r["checkpoint"]) not in scales]
        parts.append(_layer_metrics(rest, 1.0, standards))
        n = sum(p.get("n") or 0 for p in parts)
        if not n:
            return {"n": 0}
        w = lambda field: sum((p.get(field) or 0.0) * (p.get("n") or 0) for p in parts) / n  # noqa: E731
        cover_pct, mape = w("cover_pct"), w("high_low_mape_pct")
        # 在合并后的整体指标上重算门槛缺口，而不是把各层 loss 平均（缺口非可加量）
        loss = max(0.0, standards.high_low_cover_pct_min - cover_pct) + \
            max(0.0, mape - standards.high_low_mape_pct_max)
        return {"n": n, "cover_pct": round(cover_pct, 3),
                "high_low_mape_pct": round(mape, 4), "loss": round(loss, 4)}

    oos_base, oos_adj = _apply(oos, {}), _apply(oos, adopted)
    out["overall"] = {
        "samples": oos_adj.get("n") or 0, "baseline": oos_base, "adjusted": oos_adj,
        "delta": {
            "cover_pp": round((oos_adj.get("cover_pct") or 0) - (oos_base.get("cover_pct") or 0), 3),
            "high_low_mape_pp": round((oos_adj.get("high_low_mape_pct") or 0)
                                      - (oos_base.get("high_low_mape_pct") or 0), 4),
            "loss": round((oos_adj.get("loss") or 0) - (oos_base.get("loss") or 0), 4),
        },
    }
    # 整体护栏：即使单层 OOS 改善，若合并全部 OOS 后 loss 未改善（单挑好看层的
    # 数据挖掘偏差），一律整体回退，绝不放任部分层调参进入实盘。
    adopted, rejected, rejection = _apply_overall_guard(adopted, out["overall"], min_gain)
    if rejected:
        out["rejected_layers"] = rejected
        out["rejection_reason"] = rejection
    out["adopted"] = adopted
    out["applied"] = bool(adopted)
    out["reason"] = (
        "分层 OOS 验证通过 %d 层：%s" % (len(adopted), adopted) if adopted else
        (out.get("rejection_reason") or
         "无任一层通过时间切分 OOS 验证（全局缩放冲突源于分层异质，不可硬调参数）；"
         "保持全局参数，按 regime_hint 转向中枢校准/条件化放大"))
    return out


def monitor_status(
    *, latencies_ms: Sequence[float], requests: int, failures: int = 0,
    missing_quotes: int = 0, compute_errors: int = 0, trading_days: int = 0,
    live_aggregate: Optional[Mapping[str, Any]] = None,
    backtest_aggregate: Optional[Mapping[str, Any]] = None,
    stability_scope: Optional[Mapping[str, Any]] = None,
    standards: ValidationStandards = STANDARDS,
) -> Dict[str, Any]:
    """实盘持续监控：延迟 / 稳定性 / 数据丢失 / 计算异常 / 回测-实盘偏差。

    ``stability_scope`` 可显式给出**当前链路口径**的稳定性指标
    （``rows`` / ``data_loss_pct`` / ``compute_error_pct`` / ``availability_pct``），
    用于把「历史 v1 基线留痕」与「v2 上线后新留痕」分开归因：门槛完全不变，
    只是不让迭代前已存在的上游缺行情行污染当前链路的判定。样本不足时按
    三态返回 ``None``（未观测），绝不因样本少就判达标。未传时沿用既有口径。
    """
    lat = [float(v) for v in latencies_ms if v is not None and math.isfinite(float(v))]
    p50, p95, p99 = _percentile(lat, 0.5), _percentile(lat, 0.95), _percentile(lat, 0.99)
    total = max(1, int(requests))
    availability = round((1 - failures / total) * 100, 4)
    loss_pct = round(missing_quotes / total * 100, 4)
    err_pct = round(compute_errors / total * 100, 4)
    # 三态：无延迟样本（例如尚未积累 v2 留痕）时是 None「未观测」，不是 False「不达标」
    latency_ok = (p99 <= standards.latency_p99_ms) if p99 is not None else None
    scope = dict(stability_scope or {})
    scope_samples = int(scope.get("rows") or 0)
    if scope:
        s_avail = _num(scope.get("availability_pct"))
        s_loss = _num(scope.get("data_loss_pct"))
        s_err = _num(scope.get("compute_error_pct"))
        if scope_samples < standards.stability_min_samples:
            stable_ok = None                 # 样本不足：未观测
        else:
            stable_ok = bool(
                (s_avail if s_avail is not None else availability) >= standards.availability_pct
                and (s_loss if s_loss is not None else loss_pct) <= standards.data_loss_pct_max
                and (s_err if s_err is not None else err_pct) <= standards.compute_error_pct_max)
    else:
        stable_ok = (availability >= standards.availability_pct
                     and loss_pct <= standards.data_loss_pct_max
                     and err_pct <= standards.compute_error_pct_max)

    bt = dict(backtest_aggregate or {})
    live = dict(live_aggregate or {})
    backtest_effective = bool(
        bt.get("samples", 0) >= standards.backtest_min_samples and bt.get("standards_met"))
    drift_pp = (round(live["mape_pct"] - bt["mape_pct"], 4)
                if live.get("mape_pct") is not None and bt.get("mape_pct") is not None else None)
    within_drift = drift_pp is None or abs(drift_pp) <= standards.live_mape_drift_pp_max
    live_effective = bool(
        backtest_effective and (latency_ok is True) and (stable_ok is True)
        and trading_days >= standards.live_min_trading_days
        and live.get("samples", 0) >= standards.backtest_min_samples
        and live.get("standards_met") and within_drift)
    return {
        "latency": {
            "p50_ms": round(p50, 2) if p50 is not None else None,
            "p95_ms": round(p95, 2) if p95 is not None else None,
            "p99_ms": round(p99, 2) if p99 is not None else None,
            "budget_ms": standards.latency_p99_ms, "ok": latency_ok,
        },
        "stability": {
            "requests": total, "availability_pct": availability,
            "data_loss_pct": loss_pct, "compute_error_pct": err_pct,
            "target_availability_pct": standards.availability_pct, "ok": stable_ok,
            # 口径分离：历史基线与当前链路分开归因，门槛不变
            "scope": "current_link_v2" if scope else "historical_baseline",
            "scope_samples": scope_samples if scope else None,
            "scope_min_samples": standards.stability_min_samples if scope else None,
            "scope_data_loss_pct": _num(scope.get("data_loss_pct")) if scope else None,
            "scope_compute_error_pct": _num(scope.get("compute_error_pct")) if scope else None,
            "baseline_data_loss_pct": loss_pct if scope else None,
        },
        "validation": {
            "backtest_effective": backtest_effective,
            "live_effective": live_effective,
            "backtest_samples": bt.get("samples", 0),
            "live_samples": live.get("samples", 0),
            "live_trading_days": trading_days,
            "mape_drift_pp": drift_pp,
            "within_drift": within_drift,
            "allow_live_weight_amplification": live_effective,
        },
        "standards": validation_standards(standards),
    }


def validation_standards(standards: ValidationStandards = STANDARDS) -> Dict[str, Any]:
    """把「回测有效 / 实盘有效」的**不同**判定标准显式输出（供 API / 文档 / 监控页）。"""
    return {
        "backtest_effective": {
            "min_samples": standards.backtest_min_samples,
            "walk_forward_no_lookahead": True,
            "high_low_mape_pct_max": standards.high_low_mape_pct_max,
            "high_low_cover_pct_min": standards.high_low_cover_pct_min,
            "close_mape_pct_max": standards.close_mape_pct_max,
            "last_hit_pct_min": standards.last_hit_pct_min,
            "direction_hit_pct_min": standards.direction_hit_pct_min,
            "baseline_margin_pct_min": standards.baseline_margin_pct_min,
            "note": "只用该检查点之前可见的信息重放；相对「照抄昨收」基线需有非负边际",
        },
        "live_effective": {
            "requires_backtest_effective": True,
            "min_trading_days": standards.live_min_trading_days,
            "min_samples": standards.backtest_min_samples,
            "latency_p99_ms_max": standards.latency_p99_ms,
            "availability_pct_min": standards.availability_pct,
            "data_loss_pct_max": standards.data_loss_pct_max,
            "compute_error_pct_max": standards.compute_error_pct_max,
            "stability_min_samples": standards.stability_min_samples,
            "mape_drift_pp_max": standards.live_mape_drift_pp_max,
            "note": "由线上 checkpoint 留痕独立判定；与回测偏差超容忍带即判 regime 漂移，不放大权重",
        },
        "separate_criteria": True,
    }


def walk_forward_check(
    rows: Sequence[Mapping[str, Any]], *,
    standards: ValidationStandards = STANDARDS,
) -> Dict[str, Any]:
    """无未来函数的 walk-forward 重放：每行只含「当时可见的预测」与「事后实际值」。

    ``rows`` 元素形如 ``{"predicted": {...}, "actual": {...}, "prev_close": ...}``；
    校验函数不读取行外任何未来信息，因此可用于回测有效判定，也可用于实盘留痕复核。
    """
    evaluated = [evaluate_prediction(r.get("predicted") or {}, r.get("actual") or {},
                                    prev_close=_num(r.get("prev_close")), standards=standards)
                 for r in rows]
    return aggregate(evaluated, standards)
