# -*- coding: utf-8 -*-
"""次日四价预测精度回测（只读台账，验证 v4 点估计校准是否达标）。

为什么单独成脚本：``v4`` 是**末端点估计重标定**，系数从台账「最终展示价 → 实际价」
拟合，必须有独立、可复现的验证，不能只在拟合样本上自证。脚本口径与线上一致：

1. 以台账 ``pred_high/pred_low``（生产最终值，已含 0.7/0.6 收缩、v3 加宽、2.5% 地板）
   作为基准；
2. ``v3`` 基线 = 台账原值（不再反解，避免"把已加宽值反解回基准"这类口径漂移）；
3. ``v4`` = 对基准套 ``apply_point_calibration`` + 涨跌停裁剪 + OHLC 包络；
4. 同时给 **leave-one-day-out**：用其余目标日重新拟合系数，在留出日上验证，
   避免"用同一批数据既拟合又验收"。

为什么只取 ``band_mode`` 留痕完整的行：这是唯一能确认走完「收缩 → v3 加宽 → 地板」
完整链路的样本；没有留痕的历史行来自另一条路径，口径不可比。

用法::

    python scripts/backtest_kronos_ohlc_accuracy.py
    python scripts/backtest_kronos_ohlc_accuracy.py --mode v4 --write-report
    python scripts/backtest_kronos_ohlc_accuracy.py --db data/kronos_next_day_ledger.db

验收门槛（任一不达标则退出码 1）：
    - 低点偏差中位数 |bias| <= 0.5%
    - 低点 MAE <= 3.0%
    - 高点 MAE <= 3.2%
    - 低点可成交率 >= 40%
    - 「低-收 >= 10%」占比 <= 1.0%

注意：可成交率是**边际**口径（实际最低价 <= 预测低点），v4 按中位无偏标定后理论值
接近 50%；单日遇到全市场跳空高开时会显著低于该值，逐日表已单列，不代表校准失效。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.quant.jiayi_composite_score import (
    apply_point_calibration,
    estimate_fill_prob,
)

DEFAULT_DB = ROOT / "data" / "kronos_next_day_ledger.db"
REPORT_PATH = ROOT / ".claude" / "reviews" / "kronos-ohlc-contract-backtest.md"

#: 验收门槛。
THRESHOLDS = {
    "low_bias_median_abs": 0.5,
    "low_mae": 3.0,
    "high_mae": 3.2,
    "fill_rate": 0.40,
    "low_close_10_share": 0.01,
}

#: 单边距离分桶边界，与 ``_POINT_CALIB_TABLES`` 保持一致（leave-one-day-out 重拟合用）。
_BUCKET_EDGES: Tuple[float, ...] = (2.0, 5.0, float("inf"))


#: 生产口径恒等校准：台账四价已是线上最终展示值，不再套离线重标定。
def identity_calibrator(high: float, low: float, anchor: float) -> Tuple[float, float]:
    """生产口径恒等校准：台账四价已是线上最终展示值，不做重标定。"""
    return (high, low)


IDENTITY_CALIBRATOR: Callable[[float, float, float], Tuple[float, float]] = identity_calibrator


def load_rows(db: Path, require_band_trace: bool = True) -> List[Dict[str, Any]]:
    """读取合格台账行。

    ``require_band_trace=True`` 保持历史回测口径（只取 band 留痕完整的 v3 基准样本）。
    ``False`` 用于 ``--production``：纳入无 band 留痕但 ``params_json`` 有配置留痕的
    线上真实 v4 生产样本（六轮深入诊断发现二者是不同生成路径）。
    """
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    band_cond = "AND band_mode IS NOT NULL AND band_width_pre_pct > 0" if require_band_trace else ""
    try:
        rows = [dict(r) for r in conn.execute(
            """
            SELECT stock_code, target_date, band_mode, band_width_pre_pct, anchor_close,
                   pred_open, pred_high, pred_low, pred_close,
                   actual_open, actual_high, actual_low, actual_close, params_json
            FROM next_day_forecasts
            WHERE actual_open IS NOT NULL AND actual_high IS NOT NULL
              AND actual_low IS NOT NULL AND actual_close IS NOT NULL
              AND anchor_close > 0 AND pred_open > 0 AND pred_high > 0
              AND pred_low > 0 AND pred_close > 0 AND pred_high >= pred_low
              %s
              AND LOWER(COALESCE(row_state, '')) != 'provisional'
              AND (actual_quality_reason IS NULL OR actual_quality_reason = '')
              AND LOWER(COALESCE(engine_tier, '')) NOT IN ('listing-prior', 'panel')
            """ % band_cond
        )]
    finally:
        conn.close()
    return rows


def limit_rate(stock_code: str) -> float:
    """按板块取涨跌停幅度：创业板/科创板 20%，北交所 30%，其余 10%。"""
    code = str(stock_code or "")[-6:]
    if code.startswith(("300", "301", "688", "689")):
        return 0.20
    if code.startswith(("8", "4", "920")):
        return 0.30
    return 0.10


def apply_limits_envelope(
    anchor: float, open_px: float, high: float, low: float, close: float, rate: float
) -> Tuple[float, float]:
    """与 ``_finalize_display_prices`` 末段同序：涨跌停裁剪 → OHLC 包络。"""
    high = min(high, anchor * (1.0 + rate))
    low = max(low, anchor * (1.0 - rate))
    high = max(high, open_px, close)
    low = min(low, open_px, close)
    return high, low


def build_records(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    records = []
    for row in rows:
        anchor = float(row["anchor_close"])
        high, low = float(row["pred_high"]), float(row["pred_low"])
        open_px, close = float(row["pred_open"]), float(row["pred_close"])
        rate = limit_rate(str(row.get("stock_code") or ""))
        high, low = apply_limits_envelope(anchor, open_px, high, low, close, rate)
        if not (high > 0 and low > 0 and high >= low):
            continue
        records.append({
            "day": str(row["target_date"])[:10],
            "code": str(row.get("stock_code") or ""),
            "a": anchor, "o": open_px, "h": high, "l": low, "c": close,
            "rate": rate,
            "ah": float(row["actual_high"]), "al": float(row["actual_low"]),
            "ac": float(row["actual_close"]),
        })
    return records


def _bucket_index(distance_pct: float) -> int:
    for i, edge in enumerate(_BUCKET_EDGES):
        if distance_pct < edge:
            return i
    return len(_BUCKET_EDGES) - 1


def fit_tables(records: Sequence[Dict[str, Any]]) -> Dict[str, List[float]]:
    """按单边距离分桶，取 ``(actual-anchor)/(pred-anchor)`` 的中位数。"""
    highs: Dict[int, List[float]] = defaultdict(list)
    lows: Dict[int, List[float]] = defaultdict(list)
    for r in records:
        a = r["a"]
        if abs(r["h"] - a) / a * 100.0 > 0.2:
            highs[_bucket_index(max(0.0, (r["h"] - a) / a * 100.0))].append(
                (r["ah"] - a) / (r["h"] - a))
        if abs(r["l"] - a) / a * 100.0 > 0.2:
            lows[_bucket_index(max(0.0, (a - r["l"]) / a * 100.0))].append(
                (r["al"] - a) / (r["l"] - a))
    size = len(_BUCKET_EDGES)
    return {
        "high": [float(np.median(highs[i])) if highs.get(i) else 1.0 for i in range(size)],
        "low": [float(np.median(lows[i])) if lows.get(i) else 1.0 for i in range(size)],
    }


def make_calibrator(tables: Optional[Dict[str, List[float]]]) -> Callable[[float, float, float], Tuple[float, float]]:
    if tables is None:
        return lambda high, low, anchor: apply_point_calibration(high, low, anchor)

    def _cal(high: float, low: float, anchor: float) -> Tuple[float, float]:
        kh = tables["high"][_bucket_index(max(0.0, (high - anchor) / anchor * 100.0))]
        kl = tables["low"][_bucket_index(max(0.0, (anchor - low) / anchor * 100.0))]
        new_high = anchor + kh * (high - anchor)
        new_low = anchor + kl * (low - anchor)
        return max(new_high, new_low), min(new_high, new_low)

    return _cal


def simulate(
    records: Sequence[Dict[str, Any]],
    calibrator: Optional[Callable[[float, float, float], Tuple[float, float]]],
) -> Dict[str, Any]:
    anchor = np.array([r["a"] for r in records])
    act_h = np.array([r["ah"] for r in records])
    act_l = np.array([r["al"] for r in records])
    pred_c = np.array([r["c"] for r in records])
    pred_h = np.empty(len(records))
    pred_l = np.empty(len(records))
    for i, r in enumerate(records):
        h, low = (r["h"], r["l"]) if calibrator is None else calibrator(r["h"], r["l"], r["a"])
        h, low = apply_limits_envelope(r["a"], r["o"], h, low, r["c"], r["rate"])
        pred_h[i], pred_l[i] = h, low

    dev_h = (pred_h / act_h - 1.0) * 100.0
    dev_l = (pred_l / act_l - 1.0) * 100.0
    fill = act_l <= pred_l * 1.001
    low_to_close = (pred_c / pred_l - 1.0) * 100.0
    pred_move = np.sign(pred_c - anchor)
    act_move = np.sign(np.array([r["ac"] for r in records]) - anchor)
    non_flat = pred_move != 0

    return {
        "n": len(records),
        "high_mae": float(np.abs(dev_h).mean()),
        "high_bias_median": float(np.median(dev_h)),
        "high_cover": float((pred_h >= act_h).mean()),
        "low_mae": float(np.abs(dev_l).mean()),
        "low_bias_median": float(np.median(dev_l)),
        "low_cover": float((pred_l <= act_l).mean()),
        "band_ratio": float(
            np.mean((pred_h - pred_l) / anchor) / np.mean((act_h - act_l) / anchor)
        ),
        "fill_rate": float(fill.mean()),
        "low_close_10_share": float((low_to_close >= 10.0).mean()),
        "direction_hit": float((pred_move[non_flat] == act_move[non_flat]).mean()) if non_flat.any() else 0.0,
        "records": list(records),
        "pred_l": pred_l,
        "fill": fill,
        "low_to_close": low_to_close,
    }


def topn_table(ev: Dict[str, Any], adj: bool) -> List[Dict[str, Any]]:
    """逐日 Top5 的「低-收」可成交与实际收益（实际收盘 / 预测低点 - 1）。"""
    records = ev["records"]
    days = np.array([r["day"] for r in records])
    actual_close = np.array([r["ac"] for r in records])
    score = ev["low_to_close"].copy()
    if adj:
        probs = np.array([
            estimate_fill_prob((r["a"] - pl) / r["a"] * 100.0) or 0.0
            for r, pl in zip(records, ev["pred_l"], strict=False)
        ])
        score = score * probs
    out = []
    for day in sorted(set(days.tolist())):
        idx = np.where(days == day)[0]
        if len(idx) < 20:
            continue
        picked = idx[np.argsort(score[idx])[-5:]]
        filled = picked[ev["fill"][picked]]
        out.append({
            "day": day,
            "fill": int(len(filled)),
            "realized": float(np.median((actual_close[filled] / ev["pred_l"][filled] - 1.0) * 100.0))
            if len(filled) else None,
        })
    return out


def loo_validation(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """留一目标日：用其余日拟合系数，在留出日验证 v4 泛化。"""
    days = sorted({r["day"] for r in records})
    out = []
    for held in days:
        train = [r for r in records if r["day"] != held]
        test = [r for r in records if r["day"] == held]
        if len(test) < 20 or len(train) < 20:
            continue
        ev = simulate(test, make_calibrator(fit_tables(train)))
        out.append({"day": held, **{k: ev[k] for k in (
            "n", "low_bias_median", "low_mae", "high_mae", "band_ratio",
            "fill_rate", "low_close_10_share")}})
    return out


#: 五轮打磨：low 系数粗网格（k0 桶 [0,2%) 样本恒为 0，固定 1.0）。
#: 复用 simulate/make_calibrator，不另写并行评估实现；0.05 步长兼顾复跑耗时。
_GRID_K1 = tuple(round(float(x), 3) for x in np.arange(0.50, 1.101, 0.05))
_GRID_K2 = tuple(round(float(x), 3) for x in np.arange(0.30, 1.001, 0.05))


def gap_day_analysis(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """跳空日结构性失效的三组检验（只读，2026-12-14 五轮打磨）。

    1) 系数可行性边界：low 系数粗网格中，有多少组合能 5 项阈值全过、逐日达标最好几日；
    2) 最差日单独可达性：用既有 ``fit_tables`` 在失效日单独重拟合，再把同一系数搬到
       全域，检验「修好跳空日的系数」与「修好常规日的系数」是否结构性冲突；
    3) 冲突判定：若单日最优系数在全域挂阈值、且达标天数不如稳健候选，则自适应
       选系数/运行时切换都不成立，该日应标为「已知不可校准 regime」。

    只回答「系数能不能修」「能不能提前区分」，不改任何阈值与退出码。
    """
    from statistics import median

    from src.services.quant.jiayi_composite_score import _POINT_CALIB_TABLES

    days = sorted({r["day"] for r in records})
    daily_recs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        daily_recs[r["day"]].append(r)
    act_l = np.array([r["al"] for r in records])
    day_arr = np.array([r["day"] for r in records])
    v5h = [x[1] for x in _POINT_CALIB_TABLES["v5"]["high"]]
    v5l = [x[1] for x in _POINT_CALIB_TABLES["v5"]["low"]]

    def _score(kl: List[float]) -> Dict[str, Any]:
        ev = simulate(records, make_calibrator({"high": v5h, "low": kl}))
        dev = (ev["pred_l"] / act_l - 1.0) * 100.0
        biases = {d: float(median(dev[day_arr == d])) for d in days}
        return {
            "bias": round(ev["low_bias_median"], 3),
            "fails": check_thresholds(ev),
            "days_ok": sum(1 for v in biases.values()
                           if abs(v) <= THRESHOLDS["low_bias_median_abs"]),
            "daily": {d: round(v, 3) for d, v in biases.items()},
            "worst_day_bias": round(max(biases.values(), key=abs), 3),
        }

    grid = []
    for k1 in _GRID_K1:
        for k2 in _GRID_K2:
            s = _score([1.0, k1, k2])
            grid.append({"k": [1.0, k1, k2], "fails": len(s["fails"]),
                         "days_ok": s["days_ok"], "bias": s["bias"]})
    feasible = [g for g in grid if g["fails"] == 0]
    best = max(feasible, key=lambda g: (g["days_ok"], -abs(g["bias"]))) if feasible else None

    base = _score(v5l)
    worst = max(base["daily"], key=lambda d: abs(base["daily"][d]))
    # 单日单独重拟合（复用既有 fit_tables），再搬到全域检验冲突
    single = fit_tables(daily_recs[worst])
    single_full = _score(single["low"])
    conflict = bool(single_full["fails"] and single_full["days_ok"] < (best or grid[0])["days_ok"])

    return {
        "grid_size": len(grid), "feasible": len(feasible),
        "best": best,
        "best_days_ok": best["days_ok"] if best else 0,
        "v5_days_ok": base["days_ok"],
        "worst_day": worst, "worst_day_bias": base["daily"][worst],
        "single_day_fit_low": [round(x, 4) for x in single["low"]],
        "single_day_fit_on_full": {
            "bias": single_full["bias"], "fails": single_full["fails"],
            "days_ok": single_full["days_ok"], "daily": single_full["daily"],
        },
        "structural_conflict": conflict,
        "adaptive_not_viable": bool(conflict),
    }


def check_feature_detectability(db: Path, worst_day: str = "") -> Dict[str, Any]:
    """检验「跳空日能否由预测时可知特征提前识别」（只读，五轮打磨）。

    band 留痕完整链路里若 ``model_raw_*`` / ``regime`` 全为空、剩余可观测字段上
    失效日也不构成稳定极值，则无法构造无未来数据依赖的判据 —— 这是把
    「不做运行时自适应」从推测变成可复跑证据的关键一环。
    ``worst_day`` 由 ``gap_day_analysis`` 给出，用于判定失效日是否为特征极值日。
    """
    cols = ("model_raw_gap_pct", "model_raw_amplitude_pct",
            "model_raw_first_bar_dispersion_pct", "model_raw_close", "regime",
            "params_json", "prob_sigma_pct", "prob_market_prior",
            "consensus_score", "confidence", "band_width_pre_pct")
    where = ("WHERE actual_low IS NOT NULL AND anchor_close > 0 "
             "AND band_width_pre_pct > 0")
    try:
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        try:
            sel = ", ".join(
                "SUM(CASE WHEN %s IS NOT NULL THEN 1 ELSE 0 END) n_%s" % (c, c) for c in cols)
            agg = dict(conn.execute(
                "SELECT COUNT(*) tot, %s FROM next_day_forecasts %s" % (sel, where)).fetchone())
            daily = [dict(r) for r in conn.execute(
                "SELECT target_date, %s FROM next_day_forecasts %s "
                "GROUP BY target_date ORDER BY target_date" % (
                    ", ".join("AVG(%s) v_%s" % (c, c) for c in cols), where))]
            # 预测时不可知的事后归因：实际低点偏离与低开占比
            gap = [dict(r) for r in conn.execute(
                "SELECT target_date d, "
                "AVG((actual_low-anchor_close)/anchor_close*100) lowdev, "
                "SUM(CASE WHEN actual_open IS NOT NULL AND actual_open < anchor_close*0.99 "
                "    THEN 1 ELSE 0 END)*1.0/COUNT(*) gapdown_share "
                "FROM next_day_forecasts %s GROUP BY target_date ORDER BY target_date" % where)]
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        return {"status": "unavailable", "reason": str(exc)}

    tot = max(1, int(agg.get("tot") or 0))
    coverage = {c: round(100.0 * int(agg.get("n_" + c) or 0) / tot, 2) for c in cols}
    usable = [c for c in ("prob_sigma_pct", "prob_market_prior", "consensus_score",
                          "confidence", "band_width_pre_pct") if coverage[c] >= 95.0]
    extremes = {}
    for c in usable:
        seq = [(r["target_date"], r["v_" + c]) for r in daily if r["v_" + c] is not None]
        if not seq:
            continue
        vals = [v for _, v in seq]
        max_day = seq[vals.index(max(vals))][0]
        min_day = seq[vals.index(min(vals))][0]
        spread = max(vals) - min(vals)
        worst_val = next((v for d, v in seq if d == worst_day), None)
        # 只看"是否极值"会把 5 天里恰好取到最小值误判为可分离（如 13.03 vs 13.05）。
        # 追加 margin_ratio：失效日与最近日的距离须占全窗口极差至少一半才算稳定可分离。
        margin = (min(abs(worst_val - v) for d, v in seq if d != worst_day)
                  if worst_val is not None else 0.0)
        extremes[c] = {
            "max_day": max_day, "min_day": min_day,
            "spread": round(spread, 4),
            "worst_day_is_extreme": bool(worst_day and worst_day in (max_day, min_day)),
            "margin": round(margin, 4),
            "margin_ratio": round(margin / spread, 4) if spread > 0 else 0.0,
        }
    detectable = any(
        x["worst_day_is_extreme"] and x["margin_ratio"] >= 0.5
        for x in extremes.values())
    return {
        "status": "ok", "n": tot, "coverage_pct": coverage,
        "usable_features": usable, "daily_feature_values": daily,
        "gap_attribution": gap, "feature_extremes": extremes,
        "worst_day": worst_day,
        "advance_detectable": detectable,
    }


def deep_diagnosis(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """低点偏差根因式拆解 + 稳健系数候选的四层验证（只读，2026-12-14 四轮深度打磨）。

    用途：把「v4 低点偏差 +2.08% 超阈」拆到分桶 / 逐日 / 系数层，并用
    全窗口阈值、逐日达标天数、LODO、walk-forward 四层检验候选方案稳定性，
    避免把靠少数极端日堆出来的全域平均改善误当成可上线方案。
    """
    from statistics import median

    from src.services.quant.jiayi_composite_score import _POINT_CALIB_TABLES

    days = sorted({r["day"] for r in records})
    daily: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        daily[r["day"]].append(r)
    v4 = {"high": [x[1] for x in _POINT_CALIB_TABLES["v4"]["high"]],
          "low": [x[1] for x in _POINT_CALIB_TABLES["v4"]["low"]]}
    v5 = {"high": [x[1] for x in _POINT_CALIB_TABLES["v5"]["high"]],
          "low": [x[1] for x in _POINT_CALIB_TABLES["v5"]["low"]]}
    v6 = {"high": [x[1] for x in _POINT_CALIB_TABLES["v6"]["high"]],
          "low": [x[1] for x in _POINT_CALIB_TABLES["v6"]["low"]]}
    full = fit_tables(records)

    def _bucket(r: Dict[str, Any]) -> int:
        return _bucket_index(max(0.0, (r["a"] - r["l"]) / r["a"] * 100.0))

    # 1) 分桶偏差贡献
    by_bucket: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        by_bucket[_bucket(r)].append(r)
    buckets = []
    for b, sub in sorted(by_bucket.items()):
        buckets.append({
            "bucket": b, "n": len(sub), "share_pct": round(100.0 * len(sub) / len(records), 2),
            "v3_bias": round(simulate(sub, None)["low_bias_median"], 3),
            "v4_bias": round(simulate(sub, make_calibrator(v4))["low_bias_median"], 3),
            "v5_bias": round(simulate(sub, make_calibrator(v5))["low_bias_median"], 3),
        })

    # 2) 逐日偏差 + 当日实际振幅（识别 regime 异常日）
    daily_rows = []
    for d in days:
        sub = daily[d]
        daily_rows.append({
            "day": d, "n": len(sub),
            "v3": round(simulate(sub, None)["low_bias_median"], 3),
            "v4": round(simulate(sub, make_calibrator(v4))["low_bias_median"], 3),
            "v5": round(simulate(sub, make_calibrator(v5))["low_bias_median"], 3),
            "amplitude_median_pct": round(median((r["ah"] - r["al"]) / r["a"] * 100 for r in sub), 3),
        })

    # 3) 各桶逐日最优 k（判断系数是否 regime 稳定）
    bucket_daily_k: Dict[int, List[Tuple[str, float]]] = defaultdict(list)
    for d in days:
        t = fit_tables(daily[d])
        for b in range(len(_BUCKET_EDGES)):
            sub = [r for r in daily[d] if _bucket(r) == b]
            if len(sub) >= 50:
                bucket_daily_k[b].append((d, round(t["low"][b], 4)))

    # 4) 候选稳健表：逐日拟合中位/上四分位，而非全域拟合（抗极端日）
    per_bucket: Dict[int, List[float]] = {
        b: [v for _, v in bucket_daily_k[b]] for b in range(len(_BUCKET_EDGES))
    }

    def _med(b: int, fallback: float) -> float:
        return median(per_bucket[b]) if per_bucket[b] else fallback

    cands = {
        "v4": v4, "v5": v5, "v6(逐日达标网格)": v6,
        "candC(逐日上四分位)": {
            "high": v5["high"], "low": [1.0, 0.9210, 0.8950],
        },
        "candA(v4/v5/fit中位)": {
            "high": [median([v4["high"][b], v5["high"][b], full["high"][b]])
                     for b in range(len(_BUCKET_EDGES))],
            "low": [median([v4["low"][b], v5["low"][b], full["low"][b]])
                    for b in range(len(_BUCKET_EDGES))],
        },
        "candB(逐日拟合中位)": {
            "high": full["high"],
            "low": [_med(b, full["low"][b]) for b in range(len(_BUCKET_EDGES))],
        },
    }
    candidates = []
    for name, table in cands.items():
        ev = simulate(records, make_calibrator(table))
        biases = [simulate(daily[d], make_calibrator(table))["low_bias_median"] for d in days]
        days_ok = sum(1 for x in biases if abs(x) <= THRESHOLDS["low_bias_median_abs"])
        candidates.append({
            "name": name, "low": [round(x, 4) for x in table["low"]],
            "bias": round(ev["low_bias_median"], 3),
            "low_mae": round(ev["low_mae"], 3), "high_mae": round(ev["high_mae"], 3),
            "fill_rate": round(ev["fill_rate"], 4),
            "low_close_10_share": round(ev["low_close_10_share"], 4),
            "fails": check_thresholds(ev),
            "days_ok": days_ok, "days_total": len(days),
            "bias_range": [round(min(biases), 3), round(max(biases), 3)],
        })

    # 5) walk-forward：只用历史日拟合，预测下一日（检验在线自适应可行性）
    walk = []
    for i in range(2, len(days)):
        train = [r for r in records if r["day"] in days[:i]]
        ev = simulate(daily[days[i]], make_calibrator(fit_tables(train)))
        walk.append({"day": days[i], "bias": round(ev["low_bias_median"], 3)})

    v4_biases = [x["v4"] for x in daily_rows]
    return {
        "n": len(records), "days": days,
        "v4_low": [round(x, 4) for x in v4["low"]],
        "v5_low": [round(x, 4) for x in v5["low"]],
        "buckets": buckets, "daily": daily_rows,
        "bucket_daily_k": {str(k): v for k, v in bucket_daily_k.items()},
        "candidates": candidates, "walk_forward": walk,
        "v4_days_all_positive": all(x > 0 for x in v4_biases),
        "v5_days_ok": sum(1 for x in daily_rows if abs(x["v5"]) <= THRESHOLDS["low_bias_median_abs"]),
        "worst_day": max(daily_rows, key=lambda x: abs(x["v5"]))["day"],
        "loo": loo_validation(records),
        "gap": gap_day_analysis(records),
    }


def render(
    evs: Dict[str, Dict[str, Any]],
    top: Dict[str, List[Dict[str, Any]]],
    loo: List[Dict[str, Any]],
    split: str,
) -> str:
    lines = [
        "# 次日四价预测精度回测（v3 → v4）",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 样本区间：{split}",
        "- 数据来源：`data/kronos_next_day_ledger.db` 已回填 actual_* 且 band 留痕完整的 engine 行",
        "- 口径：`v3` = 台账最终值原样；`v4` = 对最终值套末端点估计重标定 + 涨跌停裁剪 + OHLC 包络",
        "",
        "| 口径 | n | 高点MAE | 低偏差中位 | 低点MAE | 高包住 | 低包住 | 带宽/实际 | 可成交率 | 低收≥10%占比 | 方向命中 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, ev in evs.items():
        lines.append(
            "| %s | %d | %.2f%% | %+.2f%% | %.2f%% | %.1f%% | %.1f%% | %.2f | %.1f%% | %.2f%% | %.1f%% |" % (
                mode, ev["n"], ev["high_mae"], ev["low_bias_median"], ev["low_mae"],
                ev["high_cover"] * 100, ev["low_cover"] * 100, ev["band_ratio"],
                ev["fill_rate"] * 100, ev["low_close_10_share"] * 100,
                ev["direction_hit"] * 100,
            )
        )
    lines += [
        "",
        "## 留一目标日验证（用其余日拟合，留出日验收）",
        "",
        "| 留出日 | n | 低偏差中位 | 低点MAE | 高点MAE | 带宽/实际 | 可成交率 | 低收≥10%占比 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in loo:
        lines.append("| %s | %d | %+.2f%% | %.2f%% | %.2f%% | %.2f | %.1f%% | %.2f%% |" % (
            item["day"], item["n"], item["low_bias_median"], item["low_mae"],
            item["high_mae"], item["band_ratio"], item["fill_rate"] * 100,
            item["low_close_10_share"] * 100,
        ))
    lines += ["", "## 逐日「低-收」Top5 可成交与真实收益（v4）", "",
              "| 目标日 | 原始口径成交 | 原始口径收益中位 | 加权口径成交 | 加权口径收益中位 |",
              "| --- | ---: | ---: | ---: | ---: |"]
    raw, adj = top["raw"], top["adj"]
    by_day = {d["day"]: d for d in raw}
    for item in adj:
        r = by_day.get(item["day"], {})
        lines.append("| %s | %s/5 | %s | %s/5 | %s |" % (
            item["day"],
            r.get("fill", 0),
            "--" if r.get("realized") is None else "%+.2f%%" % r["realized"],
            item["fill"],
            "--" if item["realized"] is None else "%+.2f%%" % item["realized"],
        ))
    lines += [
        "",
        "> 收益口径：实际收盘 / 预测低点 − 1，仅在当日实际最低价触及预测低点时计入。",
        "> 即使成交，中位收益仍可能为负：能买到最低点的票往往是当日走弱的票（接飞刀）。",
        "> v4 的系数分桶边界见 `_POINT_CALIB_TABLES`，校准后包住率约 50% 属预期（中位无偏），",
        "> 区间/风控请读 `range_low` / `range_high`。",
        "",
    ]
    return "\n".join(lines)


def check_thresholds(ev: Dict[str, Any]) -> List[str]:
    failures = []
    if abs(ev["low_bias_median"]) > THRESHOLDS["low_bias_median_abs"]:
        failures.append("低点偏差中位 %.2f%% 超过 ±%.1f%%" % (
            ev["low_bias_median"], THRESHOLDS["low_bias_median_abs"]))
    if ev["low_mae"] > THRESHOLDS["low_mae"]:
        failures.append("低点 MAE %.2f%% 超过 %.1f%%" % (ev["low_mae"], THRESHOLDS["low_mae"]))
    if ev["high_mae"] > THRESHOLDS["high_mae"]:
        failures.append("高点 MAE %.2f%% 超过 %.1f%%" % (ev["high_mae"], THRESHOLDS["high_mae"]))
    if ev["fill_rate"] < THRESHOLDS["fill_rate"]:
        failures.append("可成交率 %.1f%% 低于 %.0f%%" % (
            ev["fill_rate"] * 100, THRESHOLDS["fill_rate"] * 100))
    if ev["low_close_10_share"] > THRESHOLDS["low_close_10_share"]:
        failures.append("低收≥10%% 占比 %.2f%% 超过 %.1f%%" % (
            ev["low_close_10_share"] * 100, THRESHOLDS["low_close_10_share"] * 100))
    return failures


def production_diagnosis(db: Path) -> Dict[str, Any]:
    """六轮深入：按 ``params_json.BAND_MODE`` 分组，验收线上真实生产口径。

    历史回测用 ``require_band_trace=True`` 只取 v3 基准样本（BAND_SCALE=0.0），
    再离线套 ``apply_point_calibration`` 得到「模拟 v4」；而盯盘/四价榜消费的是
    ``BAND_MODE=v4``/`BAND_SCALE=1.0` 加宽底座 + 末端重标定共同生成的台账最终四价，
    二者不是同一条生成路径。本函数直接用台账最终四价（恒等校准）跑同一套
    ``THRESHOLDS``，并给出逐日达标、偏差分布、候选对比与 LODO，防止用「正负相消
    的全域中位数」误判为精准度已达标。只读，不改变默认验收口径。
    """
    import json

    try:
        rows = load_rows(db, require_band_trace=False)
    except (sqlite3.Error, OSError) as exc:
        return {"status": "unavailable", "reason": str(exc)}
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        try:
            mode = str((json.loads(r["params_json"]) if r["params_json"] else {})
                       .get("KRONOS_NEXT_DAY_BAND_MODE") or "unknown")
        except (ValueError, TypeError):
            mode = "unknown"
        groups[mode].append(r)

    summary = {}
    for mode, rs in groups.items():
        ev = simulate(build_records(rs), IDENTITY_CALIBRATOR)
        summary[mode] = {
            "n": ev["n"], "days": len({x["day"] for x in ev["records"]}),
            "low_bias_median": round(ev["low_bias_median"], 3),
            "fill_rate_pct": round(ev["fill_rate"] * 100, 2),
            "band_ratio": round(ev["band_ratio"], 3),
            "failures": check_thresholds(ev),
        }

    prod = groups.get("v4") or []
    if not prod:
        return {"status": "unavailable", "reason": "无 BAND_MODE=v4 生产样本",
                "groups": summary}
    records = build_records(prod)
    ev = simulate(records, IDENTITY_CALIBRATOR)
    byday: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        byday[r["day"]].append(r)
    days = sorted(d for d in byday if len(byday[d]) >= 100)

    daily = []
    for d in days:
        e = simulate(byday[d], IDENTITY_CALIBRATOR)
        daily.append({"day": d, "n": len(byday[d]),
                      "bias": round(e["low_bias_median"], 3),
                      "ok": abs(e["low_bias_median"]) <= THRESHOLDS["low_bias_median_abs"]})

    dev = ev["pred_l"] / np.array([r["al"] for r in records]) * 100.0 - 100.0
    distribution = {
        "mean_pct": round(float(dev.mean()), 3),
        "median_pct": round(float(np.median(dev)), 3),
        "std_pct": round(float(dev.std()), 3),
        "p10_pct": round(float(np.percentile(dev, 10)), 3),
        "p90_pct": round(float(np.percentile(dev, 90)), 3),
        "positive_share_pct": round(float((dev > 0).mean() * 100), 2),
        "within_05_share_pct": round(float((abs(dev) <= 0.5).mean() * 100), 2),
        "gt_3_share_pct": round(float((abs(dev) > 3).mean() * 100), 2),
    }

    fit = fit_tables(records)
    cands = [
        ("v4(生产恒等)", IDENTITY_CALIBRATOR),
        ("fit(全窗口重拟合)", make_calibrator(fit)),
        ("v5", make_calibrator({"high": [1.0, 0.3333, 0.1393],
                                "low": [1.0, 0.8667, 0.6426]})),
        ("v6", make_calibrator({"high": [1.0, 0.3333, 0.1393],
                                "low": [1.0, 0.725, 0.775]})),
    ]
    candidates = []
    for name, cal in cands:
        e = simulate(records, cal)
        candidates.append({
            "name": name, "bias": round(e["low_bias_median"], 3),
            "failures": check_thresholds(e),
            "days_ok": sum(1 for d in days
                           if abs(simulate(byday[d], cal)["low_bias_median"])
                           <= THRESHOLDS["low_bias_median_abs"]),
        })

    lodo = []
    for d in days:
        train = [r for dd, rs in byday.items() if dd != d for r in rs]
        cal = make_calibrator(fit_tables(train))
        lodo.append({"day": d,
                     "bias": round(simulate(byday[d], cal)["low_bias_median"], 3),
                     "identity_bias": round(simulate(byday[d], IDENTITY_CALIBRATOR)
                                            ["low_bias_median"], 3)})

    return {
        "status": "ok", "groups": summary, "production_mode": "v4",
        "n": ev["n"], "days": days,
        "metrics": {
            "low_bias_median": round(ev["low_bias_median"], 3),
            "low_mae": round(ev["low_mae"], 3),
            "high_mae": round(ev["high_mae"], 3),
            "fill_rate_pct": round(ev["fill_rate"] * 100, 2),
            "low_close_10_share_pct": round(ev["low_close_10_share"] * 100, 3),
            "band_ratio": round(ev["band_ratio"], 3),
        },
        "failures": check_thresholds(ev),
        "daily": daily,
        "daily_ok": sum(1 for x in daily if x["ok"]),
        "daily_total": len(daily),
        "distribution": distribution,
        "fit_tables": {"high": [round(x, 4) for x in fit["high"]],
                       "low": [round(x, 4) for x in fit["low"]]},
        "candidates": candidates, "lodo": lodo,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="次日四价预测精度回测（v3 → v4）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--mode", default="v4", choices=("v3", "v4", "legacy", "v2"))
    parser.add_argument("--write-report", action="store_true", help="写入 .claude/reviews/")
    parser.add_argument("--deep", action="store_true",
                        help="追加低点偏差根因拆解 + 稳健候选四层验证（只读，不改变验收结论）")
    parser.add_argument("--production", action="store_true",
                        help="主验收口径：线上真实 v4 生产口径（台账最终四价，恒等校准，"
                             "与盯盘/四价榜消费同源）。六轮/七轮深入确认历史 --mode v4 "
                             "测的是 v3 基准样本上的离线模拟重标定，非生产路径、不参与验收")
    args = parser.parse_args()

    if args.production:
        pd = production_diagnosis(Path(args.db))
        if pd.get("status") != "ok":
            print("[backtest] 生产口径诊断不可用：%s" % pd.get("reason"), file=sys.stderr)
            return 2
        print("[backtest] 主验收口径：生产 v4（台账最终四价，恒等校准；与盯盘/四价榜消费同源）")
        print("\n=== 按 params_json.BAND_MODE 分组 ===")
        for mode, s in sorted(pd["groups"].items()):
            print("%-8s n=%6d days=%2d 低偏差中位 %+.3f%% 可成交 %.1f%% 带宽比 %.2f 失败=%s" % (
                mode, s["n"], s["days"], s["low_bias_median"], s["fill_rate_pct"],
                s["band_ratio"], ",".join(s["failures"]) or "无"))
        m = pd["metrics"]
        print("\n=== 生产 v4 五项阈值 ===")
        print("n=%d / %d 目标日 | 低偏差中位 %+.3f%% (阈 ±0.5%%) 低MAE %.3f%% (阈 3.0%%) "
              "高MAE %.3f%% (阈 3.2%%) 可成交 %.1f%% (阈 40%%) 低收≥10%% %.3f%% (阈 1.0%%)" % (
                  pd["n"], len(pd["days"]), m["low_bias_median"], m["low_mae"],
                  m["high_mae"], m["fill_rate_pct"], m["low_close_10_share_pct"]))
        print("\n=== 逐日达标（防止全域中位数正负相消）===")
        for x in pd["daily"]:
            print("%s n=%5d 低偏差 %+.2f%% %s" % (
                x["day"], x["n"], x["bias"], "达标" if x["ok"] else "超阈"))
        print("逐日达标 %d/%d" % (pd["daily_ok"], pd["daily_total"]))
        d = pd["distribution"]
        print("\n=== 偏差分布 ===")
        print("均值 %+.3f%% 中位 %+.3f%% 标准差 %.3f%% P10 %+.2f%% P90 %+.2f%% "
              "正偏占比 %.1f%% | |dev|<=0.5%% 占比 %.1f%% | |dev|>3%% 占比 %.1f%%" % (
                  d["mean_pct"], d["median_pct"], d["std_pct"], d["p10_pct"], d["p90_pct"],
                  d["positive_share_pct"], d["within_05_share_pct"], d["gt_3_share_pct"]))
        print("\n=== 生产样本候选对比（系数层面是否还有收益）===")
        for c in pd["candidates"]:
            print("%-18s 低偏差 %+.3f%% 失败=%s 逐日达标 %d/%d" % (
                c["name"], c["bias"], ",".join(c["failures"]) or "无",
                c["days_ok"], pd["daily_total"]))
        print("全窗口重拟合系数 low=%s high=%s" % (
            pd["fit_tables"]["low"], pd["fit_tables"]["high"]))
        print("\n=== LODO（留一日，其余日拟合 → 留出日验收）===")
        for x in pd["lodo"]:
            print("%s 重拟合 %+.2f%% / 恒等 %+.2f%%" % (
                x["day"], x["bias"], x["identity_bias"]))
        if pd["failures"]:
            print("\n[backtest] 生产口径验收未通过：")
            for item in pd["failures"]:
                print("  -", item)
            return 1
        print("\n[backtest] 生产口径 5 项阈值全过；但逐日达标仅 %d/%d、偏差分布 "
              "标准差 %.2f%% 且 |dev|>3%% 占 %.1f%%，全域中位数属正负相消，"
              "不代表逐日稳定" % (pd["daily_ok"], pd["daily_total"],
                              d["std_pct"], d["gt_3_share_pct"]))
        return 0

    rows = load_rows(Path(args.db))
    records = build_records(rows)
    if not records:
        print("[backtest] 无可回测样本（台账缺少 actual_* 或 band 留痕）", file=sys.stderr)
        return 2

    days = sorted({r["day"] for r in records})
    print("[backtest] 样本 %d 行 / %d 个目标日：%s（原始候选 %d 行）" % (
        len(records), len(days), ",".join(days), len(rows)))
    print("[backtest] 提示：本分支为历史诊断口径（v3 基准样本 + 离线模拟重标定），"
          "非主验收口径；主验收请跑 --production")

    mode = args.mode if args.mode in ("v3", "v4") else "v4"
    evs = {
        "v3": simulate(records, None),
        "v4": simulate(records, make_calibrator(None)),
    }
    if mode not in evs:
        evs[mode] = simulate(records, make_calibrator(None))

    print("\n=== 全量（band 留痕完整样本）===")
    for name, ev in evs.items():
        print("%-5s n=%d highMAE %.2f%% 低偏差中位 %+.2f%% lowMAE %.2f%% 带宽比 %.2f "
              "可成交 %.1f%% 低收≥10%% %.2f%%" % (
                  name, ev["n"], ev["high_mae"], ev["low_bias_median"], ev["low_mae"],
                  ev["band_ratio"], ev["fill_rate"] * 100, ev["low_close_10_share"] * 100))

    loo = loo_validation(records)
    print("\n=== 留一目标日（v4 泛化）===")
    for item in loo:
        print("%s n=%d 低偏差中位 %+.2f%% lowMAE %.2f%% highMAE %.2f%% 可成交 %.1f%% 低收≥10%% %.2f%%" % (
            item["day"], item["n"], item["low_bias_median"], item["low_mae"],
            item["high_mae"], item["fill_rate"] * 100, item["low_close_10_share"] * 100))

    if args.deep:
        dg = deep_diagnosis(records)
        print("\n=== 深度诊断：分桶偏差贡献 ===")
        print("v4 low=%s  v5 low=%s" % (dg["v4_low"], dg["v5_low"]))
        for b in dg["buckets"]:
            print("桶%d n=%d 占比%.1f%% | v3 %+.2f%% v4 %+.2f%% v5 %+.2f%%" % (
                b["bucket"], b["n"], b["share_pct"], b["v3_bias"], b["v4_bias"], b["v5_bias"]))
        print("\n=== 深度诊断：逐日偏差与当日振幅 ===")
        for x in dg["daily"]:
            print("%s n=%d v3 %+.2f%% v4 %+.2f%% v5 %+.2f%% 振幅中位 %.2f%%" % (
                x["day"], x["n"], x["v3"], x["v4"], x["v5"], x["amplitude_median_pct"]))
        print("v4 逐日全部同向上偏: %s | v5 逐日达标 %d/%d | 最差日 %s" % (
            dg["v4_days_all_positive"], dg["v5_days_ok"], len(dg["days"]), dg["worst_day"]))
        print("\n=== 深度诊断：候选稳健表（全窗口阈值 + 逐日达标）===")
        for c in dg["candidates"]:
            print("%-24s low=%s 偏差%+.2f%% 未过=%s 逐日达标 %d/%d 区间%s" % (
                c["name"], c["low"], c["bias"], ",".join(c["fails"]) or "无",
                c["days_ok"], c["days_total"], c["bias_range"]))
        print("\n=== 深度诊断：walk-forward（历史拟合→次日验收）===")
        for w in dg["walk_forward"]:
            print("%s 偏差 %+.2f%%" % (w["day"], w["bias"]))
        g = dg["gap"]
        print("\n=== 深度诊断：跳空日系数可行性 / 结构性冲突 ===")
        print("粗网格(0.05) %d 组合，5 项全过 %d 个；最优 %s 逐日达标 %d/%d（v5 为 %d/%d）" % (
            g["grid_size"], g["feasible"], (g["best"] or {}).get("k"),
            g["best_days_ok"], len(dg["days"]), g["v5_days_ok"], len(dg["days"])))
        print("注：v6 取 0.025 步长细网格最优 [1.0,0.725,0.775]，粗网格仅用于可行性边界与冲突检验")
        print("最差日 %s 偏差 %+.2f%%；该日单独重拟合 low=%s" % (
            g["worst_day"], g["worst_day_bias"], g["single_day_fit_low"]))
        sf = g["single_day_fit_on_full"]
        print("同一系数搬到全域：偏差 %+.2f%% 逐日达标 %d/%d 未过=%s → 结构性冲突=%s（自适应不可行=%s）" % (
            sf["bias"], sf["days_ok"], len(dg["days"]), ",".join(sf["fails"]) or "无",
            g["structural_conflict"], g["adaptive_not_viable"]))
        fd = check_feature_detectability(Path(args.db), g["worst_day"])
        print("\n=== 深度诊断：跳空日可提前识别性（预测时可知字段）===")
        if fd.get("status") != "ok":
            print("不可用：%s" % fd.get("reason"))
        else:
            missing = [c for c, v in fd["coverage_pct"].items() if v < 5.0]
            print("band 留痕链路 n=%d；覆盖率<5%% 的字段：%s" % (
                fd["n"], ",".join(missing) or "无"))
            print("可用特征极值分布：")
            for c, e in fd["feature_extremes"].items():
                print("  %-20s 最大日 %s 最小日 %s 极差 %.4f 失效日极值=%s 分离比 %.3f" % (
                    c, e["max_day"], e["min_day"], e["spread"],
                    e["worst_day_is_extreme"], e["margin_ratio"]))
            print("事后归因（预测时不可知）：")
            for r in fd["gap_attribution"]:
                print("  %s 实际低点偏离 %+.2f%% 低开>1%%占比 %.1f%%" % (
                    r["d"], r["lowdev"] or 0, (r["gapdown_share"] or 0) * 100))
            print("结论：无未来数据依赖的提前判据 %s" % (
                "存在" if fd["advance_detectable"] else "不存在（不做运行时自适应/系数切换）"))

    target = evs.get(args.mode) or evs["v4"]
    failures = check_thresholds(target)
    if failures:
        print("\n[backtest] 验收未通过：")
        for item in failures:
            print("  -", item)
    else:
        print("\n[backtest] 验收通过（口径 %s）" % args.mode)

    if args.write_report:
        top = {"raw": topn_table(target, adj=False), "adj": topn_table(target, adj=True)}
        split = "band 留痕完整样本：%s ~ %s（%d 行）" % (days[0], days[-1], len(records))
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(render(evs, top, loo, split), encoding="utf-8")
        print("[backtest] 报告已写入 %s" % REPORT_PATH)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
