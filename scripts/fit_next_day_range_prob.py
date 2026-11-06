# -*- coding: utf-8 -*-
"""从「次日预测台账」拟合 L3 区间系数与 L4 概率映射。

为什么需要
----------
调参已经到顶（全量 MAPE 2.75%、方向 48.6%），继续在模型侧去偏收益极低；
真正可验证的提升来自**口径分离**：

- L3：区间只考核覆盖率。用台账里的 ``prob_sigma_pct``（该次预测实际使用的
  单日相对 σ）与真实收盘，网格搜索一个 σ 放大系数，使 80% 区间的实测覆盖率
  落在目标附近，而不是凭经验固定 1.8。
- L4：概率只考核 Brier。把 ``prob_raw``（校准前概率）按分箱做保序回归
  （PAVA / isotonic），输出分段线性映射，保证单调且不推翻模型排序。

产物
----
``data/next_day_calibration.json``，运行时由 ``src/services/kronos/range_probability.py``
读取；没有该文件时系统行为完全不变（fail-open）。

用法::

    .venv/bin/python scripts/fit_next_day_range_prob.py --days 90
    .venv/bin/python scripts/fit_next_day_range_prob.py --days 90 --dry-run
    .venv/bin/python scripts/fit_next_day_range_prob.py --days 90 --level 0.8

注意：默认要求 ≥ 200 条可拟合样本，低于该值直接退出码 2、不写文件。
历史台账里 ``prob_sigma_pct`` 只有少数批次有值（该列后加），小样本往往集中在
某几个高波动标的，用它拟合会把整条口径带偏——需要人工确认代表性后才可
显式传 ``--min-samples 20``。

退出码：0 已写出；2 样本不足 / 台账缺失（不写文件）。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import NormalDist, median
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.kronos.next_day_ledger import ledger_db_path  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "next_day_calibration.json"
BIN_COUNT = 10


def _z(level: float) -> float:
    return NormalDist().inv_cdf(0.5 + level / 2.0)


def _load_rows(days: int) -> List[Dict[str, Any]]:
    path = ledger_db_path()
    if not path.is_file():
        return []
    cutoff = (date.today() - timedelta(days=max(1, days))).isoformat()
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return []
    try:
        conn.row_factory = sqlite3.Row
        # 台账是长期演进表：旧库可能还没有后加的列（如 prob_raw）。
        # 这里按实际列名拼 SQL，缺失列用现有等价列或 NULL 占位，避免脚本因旧库直接崩掉。
        columns = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        prob_col = "prob_raw" if "prob_raw" in columns else "prob_up"
        sigma_col = "prob_sigma_pct" if "prob_sigma_pct" in columns else "NULL"
        range_low = "range_low" if "range_low" in columns else "NULL"
        range_high = "range_high" if "range_high" in columns else "NULL"
        engine = "engine_tier" if "engine_tier" in columns else "NULL"
        sql = f"""
            SELECT target_date, anchor_close, actual_close,
                   prob_up, {prob_col} AS prob_raw, {sigma_col} AS prob_sigma_pct,
                   {range_low} AS range_low, {range_high} AS range_high,
                   {engine} AS engine_tier
              FROM next_day_forecasts
             WHERE actual_close IS NOT NULL
               AND anchor_close > 0
               AND target_date >= ?
             ORDER BY target_date
        """
        return [dict(row) for row in conn.execute(sql, (cutoff,)).fetchall()]
    finally:
        conn.close()


def _pava(points: Sequence[Tuple[float, float, int]]) -> List[Tuple[float, float]]:
    """保序回归（pool adjacent violators）。输入按概率升序，输出同序单调映射。"""
    blocks: List[List[float]] = []  # [mean_p, mean_y, weight]
    for prob, target, weight in points:
        blocks.append([prob, target, float(weight)])
        while len(blocks) >= 2 and blocks[-2][1] > blocks[-1][1]:
            p2, y2, w2 = blocks.pop()
            p1, y1, w1 = blocks.pop()
            total = w1 + w2
            blocks.append([(p1 * w1 + p2 * w2) / total, (y1 * w1 + y2 * w2) / total, total])
    return [(block[0], block[1]) for block in blocks]


def _fit_probability(rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    samples: List[Tuple[float, int]] = []
    for row in rows:
        raw = row.get("prob_raw")
        if raw is None:
            raw = row.get("prob_up")
        try:
            prob = float(raw) / 100.0
            actual = float(row["actual_close"])
            anchor = float(row["anchor_close"])
        except (TypeError, ValueError, KeyError):
            continue
        if not (math.isfinite(prob) and math.isfinite(actual) and anchor > 0):
            continue
        samples.append((min(0.999, max(0.001, prob)), 1 if actual > anchor else 0))
    if len(samples) < 20:
        return None

    buckets: List[List[float]] = [[] for _ in range(BIN_COUNT)]
    for prob, target in samples:
        index = min(BIN_COUNT - 1, int(prob * BIN_COUNT))
        buckets[index].append(target)
    points = [
        ((index + 0.5) / BIN_COUNT, sum(values) / len(values), len(values))
        for index, values in enumerate(buckets)
        if values
    ]
    if len(points) < 2:
        return None

    fitted = _pava(points)
    # 分段线性映射的两端补齐 0 → 最高概率 1，保证任何输入都有定义。
    pairs: List[List[float]] = [[0.0, fitted[0][1]]]
    pairs += [[round(prob, 4), round(value, 4)] for prob, value in fitted]
    pairs.append([1.0, fitted[-1][1]])
    # 单调去重 + 裁剪到 [0.01, 0.99]。
    cleaned: List[List[float]] = []
    for prob, value in pairs:
        value = min(0.99, max(0.01, value))
        if cleaned and prob <= cleaned[-1][0]:
            cleaned[-1][1] = value
        else:
            cleaned.append([prob, value])

    def apply_map(prob: float) -> float:
        xs = [pair[0] for pair in cleaned]
        ys = [pair[1] for pair in cleaned]
        if prob <= xs[0]:
            return ys[0]
        if prob >= xs[-1]:
            return ys[-1]
        for i in range(len(xs) - 1):
            if prob <= xs[i + 1]:
                span = xs[i + 1] - xs[i]
                return ys[i] if span <= 0 else ys[i] + (ys[i + 1] - ys[i]) * (prob - xs[i]) / span
        return ys[-1]

    def brier(transform) -> float:
        return sum((transform(prob) - target) ** 2 for prob, target in samples) / len(samples)

    return {
        "method": "isotonic",
        "map": cleaned,
        "sample_n": len(samples),
        "brier_raw": round(brier(lambda p: p), 6),
        "brier_calibrated": round(brier(apply_map), 6),
    }


def _fit_range(rows: Sequence[Dict[str, Any]], level: float) -> Optional[Dict[str, Any]]:
    z = _z(level)
    usable: List[Tuple[float, float, int]] = []  # anchor, actual, sigma_pct
    stored_hits = stored_total = 0
    for row in rows:
        sigma = row.get("prob_sigma_pct")
        try:
            anchor = float(row["anchor_close"])
            actual = float(row["actual_close"])
            sigma_pct = float(sigma)
        except (TypeError, ValueError, KeyError):
            continue
        if anchor > 0 and math.isfinite(actual) and sigma_pct > 0:
            usable.append((anchor, actual, sigma_pct))
        try:
            low, high = float(row["range_low"]), float(row["range_high"])
            if low > 0 and high >= low:
                stored_total += 1
                stored_hits += 1 if low <= actual <= high else 0
        except (TypeError, ValueError, KeyError):
            pass
    if len(usable) < 20:
        return None

    def coverage(scale: float) -> Tuple[float, float]:
        hits = 0
        widths: List[float] = []
        for anchor, actual, sigma_pct in usable:
            half = z * scale * sigma_pct / 100.0
            low, high = anchor * (1 - half), anchor * (1 + half)
            hits += 1 if low <= actual <= high else 0
            widths.append((high - low) / anchor)
        return hits / len(usable), median(widths)

    best_scale, best_gap, best_cov, best_width = 1.0, 9.9, 0.0, 0.0
    scale = 0.25
    while scale <= 4.0 + 1e-9:
        cov, width = coverage(scale)
        gap = abs(cov - level)
        # 覆盖率同样接近时选更窄的区间：宁可少赚一点信息量，也不要用过宽区间虚报命中。
        if gap < best_gap - 1e-9 or (abs(gap - best_gap) <= 1e-9 and width < best_width):
            best_scale, best_gap, best_cov, best_width = scale, gap, cov, width
        scale += 0.05

    return {
        "level": level,
        "sigma_scale": round(best_scale, 2),
        "coverage_after": round(best_cov, 4),
        "coverage_before": round(stored_hits / stored_total, 4) if stored_total else None,
        "bandwidth_ratio": round(best_width, 4),
        "sample_n": len(usable),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="拟合次日区间/概率校准表")
    parser.add_argument("--days", type=int, default=90, help="回看天数（默认 90）")
    parser.add_argument("--level", type=float, default=0.80, help="区间覆盖目标（默认 0.80）")
    parser.add_argument(
        "--min-samples",
        type=int,
        default=200,
        help="最小样本量（默认 200；低于该值不写文件，避免用小样本偏态批次污染线上口径）",
    )
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 JSON 路径")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args()

    rows = _load_rows(args.days)
    if not rows:
        print(json.dumps({"status": "empty", "reason": "台账无已回填实际值的记录"}, ensure_ascii=False))
        return 2

    prob = _fit_probability(rows)
    rng = _fit_range(rows, args.level)
    sample_n = min(
        [value for value in (prob and prob["sample_n"], rng and rng["sample_n"]) if value] or [0]
    )
    if sample_n < args.min_samples:
        print(json.dumps(
            {"status": "insufficient", "sample_n": sample_n, "rows": len(rows),
             "required": args.min_samples},
            ensure_ascii=False,
        ))
        return 2

    payload: Dict[str, Any] = {
        "enabled": True,
        "version": f"v1-{date.today().isoformat()}",
        "fitted_at": date.today().isoformat(),
        "sample_n": sample_n,
        "rows": len(rows),
    }
    if prob:
        payload["prob"] = prob
    if rng:
        payload["range"] = rng

    report = {
        "status": "dry-run" if args.dry_run else "written",
        "sample_n": sample_n,
        "rows": len(rows),
        "prob": None if not prob else {
            "brier_raw": prob["brier_raw"],
            "brier_calibrated": prob["brier_calibrated"],
            "sample_n": prob["sample_n"],
        },
        "range": None if not rng else {
            "sigma_scale": rng["sigma_scale"],
            "coverage_before": rng["coverage_before"],
            "coverage_after": rng["coverage_after"],
            "bandwidth_ratio": rng["bandwidth_ratio"],
        },
    }
    if not args.dry_run:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out)
        report["out"] = str(out)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
