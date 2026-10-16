# -*- coding: utf-8 -*-
"""用「近一月预测 vs 实际」留存台账复核并再拟合四价幅度校准系数。

用途
    四价的幅度校准系数（``jiayi_composite_score.NEXT_DAY_HIGH_SHRINK`` /
    ``NEXT_DAY_LOW_SHRINK``，可用环境变量覆盖）是用台账实测拟合的。台账每天新增，
    本脚本把「对齐 → 指标 → 系数网格 → 双向样本外验证」整套流程固化下来，便于定期复核：

        python scripts/tune_next_day_calibration.py                # 看当前系数 vs 未校准
        python scripts/tune_next_day_calibration.py --split 2026-10-14   # 指定切分日

口径
    - 只统计已有实际四价的记录；以 ``raw_*``（模型收缩前四价）为基准，
      开盘/收盘不做校准，只评估高/低的收缩；
    - 切分日把样本分成「早 / 晚」两段，**双向**各拟合一次并在另一段上验证，
      避免只在某一天上调参；
    - 输出只是建议值，不会自动改写代码或环境变量。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DEFAULT_LEDGER = REPO / "data" / "kronos_next_day_ledger.db"
FIELDS = ("open", "high", "low", "close")
GRID = [round(0.05 * i, 2) for i in range(0, 25)]  # 0.00 ~ 1.20


def load_rows(db_path: Path, *, tier: Optional[str] = None) -> List[Dict[str, float]]:
    """读出可比对样本（实际四价 + 昨收 + 收缩前四价齐全）。"""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        extra = ""
        if {"sample_high", "sample_low"} <= cols:
            extra = ", sample_high, sample_low, sample_band_n"
        rows = [dict(r) for r in conn.execute(
            "SELECT *, 1 AS _x%s FROM next_day_forecasts WHERE actual_close IS NOT NULL"
            % extra)]
    finally:
        conn.close()

    out: List[Dict[str, float]] = []
    for r in rows:
        if not r.get("anchor_close"):
            continue
        if tier and (r.get("engine_tier") or "") != tier:
            continue
        if any(not r.get("actual_%s" % f) for f in FIELDS):
            continue
        if any(r.get("raw_%s" % f) is None for f in FIELDS):
            continue
        out.append({
            "code": r["stock_code"],
            "target": str(r["target_date"])[:10],
            "tier": (r.get("engine_tier") or ""),
            "anchor": float(r["anchor_close"]),
            "raw": {f: float(r["raw_%s" % f]) for f in FIELDS},
            "actual": {f: float(r["actual_%s" % f]) for f in FIELDS},
            "sample_high": (float(r["sample_high"]) if r.get("sample_high") else None),
            "sample_low": (float(r["sample_low"]) if r.get("sample_low") else None),
        })
    return out


def predict(sample: Dict[str, float], field: str, k: float) -> float:
    """按校准系数收缩到昨收：k=1 即不收缩。"""
    return sample["anchor"] + k * (sample["raw"][field] - sample["anchor"])


def mape(samples: List[Dict[str, float]], field: str, k: float) -> float:
    return float(np.mean([
        abs(predict(s, field, k) - s["actual"][field]) / s["actual"][field] * 100
        for s in samples])) if samples else float("nan")


def mae(samples: List[Dict[str, float]], field: str, k: float) -> float:
    return float(np.mean([abs(predict(s, field, k) - s["actual"][field])
                          for s in samples])) if samples else float("nan")


def bias(samples: List[Dict[str, float]], field: str, k: float) -> float:
    return float(np.mean([(predict(s, field, k) - s["actual"][field]) / s["actual"][field] * 100
                          for s in samples])) if samples else float("nan")


def coverage(samples: List[Dict[str, float]], field: str, k: float) -> float:
    """高点被包住（预测≥实际）/ 低点被包住（预测≤实际）的比例。"""
    if field == "high":
        return float(np.mean([predict(s, field, k) >= s["actual"][field] for s in samples]) * 100)
    if field == "low":
        return float(np.mean([predict(s, field, k) <= s["actual"][field] for s in samples]) * 100)
    return float("nan")


def direction(samples: List[Dict[str, float]], field: str, k: float) -> Tuple[float, int]:
    if field not in ("open", "close"):
        return float("nan"), 0
    ok = n = 0
    for s in samples:
        move = (s["actual"][field] - s["anchor"]) / s["anchor"] * 100
        if abs(move) < 0.2:
            continue
        n += 1
        ok += float((predict(s, field, k) - s["anchor"])
                    * (s["actual"][field] - s["anchor"]) > 0)
    return (ok / n * 100 if n else float("nan")), n


def best_k(samples: List[Dict[str, float]], field: str) -> Tuple[float, float]:
    scored = [(mape(samples, field, k), k) for k in GRID]
    value, k = min(scored)
    return float(k), float(value)


def current_coefficients() -> Dict[str, float]:
    from src.services.quant.jiayi_composite_score import (
        NEXT_DAY_HIGH_SHRINK as HIGH,
    )
    from src.services.quant.jiayi_composite_score import (
        NEXT_DAY_LOW_SHRINK as LOW,
    )
    from src.services.quant.jiayi_composite_score import (
        _band_shrink,
    )

    return {
        "high": _band_shrink("KRONOS_NEXT_DAY_HIGH_SHRINK", HIGH),
        "low": _band_shrink("KRONOS_NEXT_DAY_LOW_SHRINK", LOW),
    }


def split_by_day(samples: List[Dict[str, float]], split: str):
    early = [s for s in samples if s["target"] < split]
    late = [s for s in samples if s["target"] >= split]
    return early, late


def report_before_after(samples: List[Dict[str, float]], coefficients: Dict[str, float]) -> None:
    print("== 当前系数 vs 未校准（全部样本 %d 条）==" % len(samples))
    print("%-6s %10s %10s %10s %10s %12s" % ("字段", "MAPE前", "MAPE后", "MAE前", "MAE后", "偏差前->后"))
    total_before = total_after = 0.0
    for field in FIELDS:
        k = coefficients.get(field, 1.0)
        before, after = mape(samples, field, 1.0), mape(samples, field, k)
        total_before += before
        total_after += after
        print("%-6s %9.3f%% %9.3f%% %10.3f %10.3f %+.3f%% -> %+.3f%%" % (
            field, before, after, mae(samples, field, 1.0), mae(samples, field, k),
            bias(samples, field, 1.0), bias(samples, field, k)))
    print("四字段平均 MAPE: %.3f%% -> %.3f%% (%+.1f%%)" % (
        total_before / 4, total_after / 4,
        (total_after - total_before) / total_before * 100 if total_before else float("nan")))
    for field in ("high", "low"):
        k = coefficients.get(field, 1.0)
        print("%-6s 包住率 %.1f%% -> %.1f%%" % (field, coverage(samples, field, 1.0),
                                                coverage(samples, field, k)))
    for field in ("open", "close"):
        k = coefficients.get(field, 1.0)
        d0, n0 = direction(samples, field, 1.0)
        d1, _ = direction(samples, field, k)
        print("%-6s 方向命中 %.1f%% -> %.1f%% (n=%d)" % (field, d0, d1, n0))
    print("")


def report_grid(samples: List[Dict[str, float]], early, late) -> None:
    print("== 系数网格与双向样本外验证（切分：早 < %s <= 晚）==" % (early[0]["target"] if not early else "-"))
    print("%-6s %10s %10s %10s %10s %10s" % ("字段", "全体最优k", "早段最优k", "晚段最优k", "早->晚", "晚->早"))
    for field in FIELDS:
        k_all, v_all = best_k(samples, field)
        k_e, _ = best_k(early, field) if len(early) >= 50 else (float("nan"), float("nan"))
        k_l, _ = best_k(late, field) if len(late) >= 50 else (float("nan"), float("nan"))
        e2l = mape(late, field, k_e) / mape(late, field, 1.0) - 1 if k_e == k_e else float("nan")
        l2e = mape(early, field, k_l) / mape(early, field, 1.0) - 1 if k_l == k_l else float("nan")
        print("%-6s %10.2f %10.2f %10.2f %9.1f%% %9.1f%%" % (
            field, k_all, k_e, k_l, e2l * 100, l2e * 100))
    print("（早->晚 / 晚->早 = 用另一段拟合的系数在该段上的 MAPE 相对变化，负值 = 样本外有效）")


def report_amplitude(samples: List[Dict[str, float]]) -> None:
    """逐来源看「幅度口径」：预测区间宽 vs 实际区间宽、包住率、加宽/收缩的代价。

    为什么要单列这一节（2026-10-15 分层实测）：
        两个来源的**幅度偏差方向相反**——引擎档预测区间偏宽（宽度比 1.14，收缩才改善），
        采样（面板）档偏窄（宽度比 0.72，加宽才能提高包住率）。若只看合并样本，
        两者互相抵消，会得出「校准没什么用」的错误结论；而把引擎档的收缩系数套到
        面板档，等于把偏窄的区间压得更窄。这一节把该结论变成每天的可见数字。
    """
    by_tier: Dict[str, List[Dict[str, float]]] = {}
    for s in samples:
        by_tier.setdefault(s.get("tier") or "(未标注)", []).append(s)
    if not by_tier:
        return
    print("")
    print("== 幅度口径（逐来源）：预测宽度 / 实际宽度 / 包住率 / 加宽代价 ==")
    print("%-10s %6s %10s %10s %8s %12s %14s" % (
        "来源", "n", "预测宽%", "实际宽%", "宽度比", "high 包住率", "low 包住率"))
    for tier, rows in sorted(by_tier.items()):
        if len(rows) < 20:
            continue
        pred_w = np.mean([(s["raw"]["high"] - s["raw"]["low"]) / s["anchor"] * 100 for s in rows])
        act_w = np.mean([(s["actual"]["high"] - s["actual"]["low"]) / s["anchor"] * 100 for s in rows])
        up_cover = np.mean([s["raw"]["high"] >= s["actual"]["high"] for s in rows]) * 100
        low_cover = np.mean([s["raw"]["low"] <= s["actual"]["low"] for s in rows]) * 100
        print("%-10s %6d %10.3f %10.3f %8.2f %11.1f%% %13.1f%%" % (
            tier, len(rows), float(pred_w), float(act_w),
            float(pred_w) / float(act_w) if act_w else float("nan"),
            float(up_cover), float(low_cover)))
    print("判读：宽度比 ≈1 = 幅度口径对得上；<1 = 区间偏窄（加宽抬包住率、MAPE 未必改善，")
    print("      说明误差来自模型本身而非校准层，应去采样/推理层解决）；>1 = 偏宽，收缩才有效。")

    # 同一批记录里，把「平均路径极值」与「样本分位极值」两个口径直接对比（采样档才有）
    both = [s for s in samples if s.get("sample_high") and s.get("sample_low")]
    if len(both) >= 20:
        def _cov(rows_, key, which):
            vals = []
            for s in rows_:
                pred = s["raw"][key] if which == "mean" else s["sample_%s" % key]
                if not pred:
                    continue
                vals.append(pred >= s["actual"][key] if key == "high" else pred <= s["actual"][key])
            return float(np.mean(vals) * 100) if vals else float("nan")

        def _mape(rows_, key, which):
            vals = []
            for s in rows_:
                pred = s["raw"][key] if which == "mean" else s["sample_%s" % key]
                if not pred:
                    continue
                vals.append(abs(pred - s["actual"][key]) / s["actual"][key] * 100)
            return float(np.mean(vals)) if vals else float("nan")

        print("")
        print("== 两个极值口径对比（仅采样档，n=%d）==" % len(both))
        print("%-6s %12s %12s %10s %14s %14s" % (
            "字段", "平均路径MAPE", "样本分位MAPE", "更优", "平均路径包住率", "样本分位包住率"))
        for field in ("high", "low"):
            m_mean, m_samp = _mape(both, field, "mean"), _mape(both, field, "sample")
            c_mean, c_samp = _cov(both, field, "mean"), _cov(both, field, "sample")
            print("%-6s %12.3f %12.3f %10s %13.1f%% %13.1f%%" % (
                field, m_mean, m_samp, "样本分位" if m_samp < m_mean else "平均路径",
                c_mean, c_samp))
        print("判读：以「包住率 + MAPE 同时不劣」为准；达标后才考虑把展示高/低切到样本分位口径。")


def main() -> int:
    parser = argparse.ArgumentParser(description="复核四价幅度校准系数")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--tier", default="", help="只统计某个来源层级（如 engine）")
    parser.add_argument("--split", default="", help="切分日（默认按目标日中位日）")
    args = parser.parse_args()

    db_path = Path(args.ledger)
    if not db_path.is_file():
        print("台账不存在：%s" % db_path)
        return 2

    samples = load_rows(db_path, tier=args.tier or None)
    if not samples:
        print("没有可比对样本（实际四价未回填？）")
        return 1

    days = sorted({s["target"] for s in samples})
    print("样本 %d 条，目标日 %s" % (len(samples), days))
    print("")

    coefficients = current_coefficients()
    print("当前系数：high=%.2f low=%.2f（open/close 未校准）" % (coefficients["high"], coefficients["low"]))
    print("")
    report_before_after(samples, coefficients)

    split = args.split or (days[len(days) // 2] if len(days) > 1 else days[0])
    early, late = split_by_day(samples, split)
    print("切分日 %s：早段 %d 条 / 晚段 %d 条" % (split, len(early), len(late)))
    print("")
    report_grid(samples, early, late)
    # 幅度口径始终按「全部来源」统计：--tier 只影响系数网格（系数本身就是按来源分别使用的）
    all_samples = load_rows(db_path) if args.tier else samples
    report_amplitude(all_samples)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
