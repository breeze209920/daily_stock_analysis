# -*- coding: utf-8 -*-
"""次日带宽分桶（``KRONOS_NEXT_DAY_BAND_MODE``）的时间序 walk-forward 复核。

做什么
    把「按加宽前带宽分桶、对尾盘高低点做非对称加宽」这件事，从一次性手算固化成一条命令：
    只读台账 → 取干净样本（engine 档、真实四价齐全、非除权/错日）→ 按目标日做 expanding
    window（前序日拟合每桶 ``(k_high, k_low)``，后续日做**样本外**评估）→ 输出 JSON。
    **只读台账，不写库、不改环境变量、不自动改默认口径。**

为什么不能直接反推（2026-10-30 加列的直接原因）
    加宽倍数会乘进高/低点，从最终四价反推「加宽前宽度」是**多解**的：legacy 对称表
    （<3% ×2.0 / 3–6% ×1.5 / >6% ×1.5）在最终带宽 4.5%~6% 区间同时存在 k=2.0 与 k=1.5 两组
    解，实测 3,282/6,692 行命中。故台账新增 ``band_width_pre_pct``（加宽前带宽）与
    ``band_mode``（生效口径），本脚本**优先用写入时记录的真实值**；只有旧行（两列为空）
    才退化为 legacy 反推，并在结果里按 ``n_recorded_band`` / ``n_legacy_reconstructed``
    分别计数，多解行另给 ``v3_ambiguous_alt`` 稳健性指标。

    已知近似：``next_day_ledger.run_market_retention`` 那条引擎直写路径不做分档加宽，
    它的行同样两列为空，落进 legacy 反推口径会被当成「加宽过」——这类行只能靠
    ``legacy_reconstructed`` 计数与多解统计来提示误差量级，不能当作精确样本。

门槛
    样本外复核至少需要 ``--min-dates``（默认 20）个**有真实四价的独立目标日**；
    不足时打印逐日覆盖后以退出码 1 结束，不产出「看起来像结论」的 JSON 摘要
    （口径见 docs/agent-dashboard/kronos-ohlc-accuracy-tuning.md 第 5.6 节）。

用法
    python scripts/walkforward_band_calibration.py
    python scripts/walkforward_band_calibration.py --min-dates 6 --days 30
    python scripts/walkforward_band_calibration.py --only-recorded --out data/kronos_tuning/x.json

退出码：0 = 跑通且达到目标日门槛；1 = 目标日不足；2 = 台账不存在。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.services.quant.jiayi_composite_score import (  # noqa: E402
    _BAND_K_TABLES,
    _WIDENING_BASE_MODE,
)

DEFAULT_DB = REPO / "data" / "kronos_next_day_ledger.db"
DEFAULT_OUT = REPO / "data" / "kronos_tuning" / "walkforward_band_latest.json"

#: 分桶边界与展示名：与 ``_BAND_K_TABLES`` 的桶划分一致（3% / 5% / 7%）。
BUCKET_EDGES = (3.0, 5.0, 7.0, float("inf"))
BUCKET_NAMES = ("<3%", "3-5%", "5-7%", ">7%")
#: 候选表（同一批样本上横向对比）：线上默认 v3、历史默认 legacy、10-29 建议表 v2。
CANDIDATE_MODES = ("legacy", "v2", "v3")

_K_GRID_HIGH = tuple(round(1.0 + 0.25 * i, 2) for i in range(21))   # 1.00 ~ 6.00
_K_GRID_LOW = tuple(round(1.0 + 0.25 * i, 2) for i in range(13))    # 1.00 ~ 4.00


def bucket_of(width_pct: float) -> int:
    for index, edge in enumerate(BUCKET_EDGES):
        if width_pct < edge:
            return index
    return len(BUCKET_EDGES) - 1


def bucket_ks(width_pct: float, mode: str) -> Tuple[float, float]:
    """按加宽前带宽取该桶的 ``(高点倍数, 低点倍数)``；非法宽度回中性 ``(1.0, 1.0)``。"""
    try:
        value = float(width_pct)
    except (TypeError, ValueError):
        return 1.0, 1.0
    if value <= 0:
        return 1.0, 1.0
    table = _BAND_K_TABLES.get(_WIDENING_BASE_MODE.get(mode, mode)) or _BAND_K_TABLES["legacy"]
    for upper, k_high, k_low in table:
        if value < upper:
            return float(k_high), float(k_low)
    return 1.0, 1.0


def legacy_solutions(width_final_pct: float) -> List[float]:
    """反推 legacy 对称表：返回全部自洽的 k（升序，[4.5%, 6%) 区间会有 2 个）。

    升序即「先取较小的 k」= 假设原加宽倍数较小、加宽前宽度更宽，这与历史固定点迭代
    （从 1.5 出发）得到的稳定解一致，保证与既有复核结论可比；另一支作为稳健性对照。
    """
    table = _BAND_K_TABLES["legacy"]
    solutions = []
    for k in sorted({float(row[1]) for row in table}):
        if bucket_ks(width_final_pct / k, "legacy")[0] == k:
            solutions.append(k)
    return solutions or [bucket_ks(width_final_pct, "legacy")[0]]


def load_rows(db_path: Path, *, days: Optional[int] = None, only_recorded: bool = False) -> List[Dict[str, Any]]:
    """读干净的 engine 档已核对行（只读连接）。

    老库可能尚未补 ``band_mode`` / ``band_width_pre_pct`` 两列（增量列迁移在写入路径
    ``_connect()`` 里执行）；这里先探列，缺失时按 NULL 读出并回退 legacy 反推，
    不为了跑分析去改库结构。
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        columns = {str(info[1]) for info in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        has_band = "band_width_pre_pct" in columns and "band_mode" in columns
        band_select = (
            "band_mode, band_width_pre_pct"
            if has_band else "NULL AS band_mode, NULL AS band_width_pre_pct"
        )
        sql = f"""
            SELECT stock_code, target_date, as_of_date, anchor_close,
                   pred_high, pred_low, {band_select},
                   actual_high, actual_low, actual_close
            FROM next_day_forecasts
            WHERE engine_tier = 'engine'
              AND target_date IS NOT NULL
              AND anchor_close > 0
              AND pred_high > 0 AND pred_low > 0 AND pred_high > pred_low
              AND actual_high > 0 AND actual_low > 0 AND actual_close > 0
              AND (actual_quality_reason IS NULL OR actual_quality_reason = '')
        """
        params: List[Any] = []
        if days and days > 0:
            sql += " AND target_date >= date('now', ?)"
            params.append(f"-{int(days)} day")
        if only_recorded:
            if not has_band:
                return []
            sql += " AND band_width_pre_pct IS NOT NULL AND band_mode IS NOT NULL"
        return [dict(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def derive_pre_band(row: Dict[str, Any], *, branch: int = 0) -> Optional[Dict[str, Any]]:
    """还原「加宽前」的高低点与宽度；无法还原时返回 ``None``。

    返回 ``{"anchor", "high_pre", "low_pre", "width_pre", "source", "ambiguous"}``，
    ``source`` 为 ``recorded``（台账写了加宽前宽度与口径，精确）或
    ``legacy_reconstructed``（旧行按 legacy 表反推，多解时取 k 较大的一组并标 ambiguous）。
    """
    try:
        anchor = float(row["anchor_close"])
        high_final = float(row["pred_high"])
        low_final = float(row["pred_low"])
    except (TypeError, ValueError):
        return None
    if anchor <= 0 or high_final <= low_final:
        return None

    mode = str(row.get("band_mode") or "").strip().lower()
    width_recorded = row.get("band_width_pre_pct")
    if width_recorded is not None and mode in _BAND_K_TABLES:
        width_pre = float(width_recorded)
        if width_pre <= 0:
            return None
        k_high, k_low = bucket_ks(width_pre, mode)
        return {
            "anchor": anchor,
            "high_pre": anchor + (high_final - anchor) / k_high,
            "low_pre": anchor + (low_final - anchor) / k_low,
            "width_pre": width_pre,
            "source": "recorded",
            "ambiguous": False,
        }

    width_final = (high_final - low_final) / anchor * 100.0
    solutions = legacy_solutions(width_final)
    k = solutions[min(max(branch, 0), len(solutions) - 1)]
    high_pre = anchor + (high_final - anchor) / k
    low_pre = anchor + (low_final - anchor) / k
    return {
        "anchor": anchor,
        "high_pre": high_pre,
        "low_pre": low_pre,
        "width_pre": (high_pre - low_pre) / anchor * 100.0,
        "source": "legacy_reconstructed",
        "ambiguous": len(solutions) > 1,
    }


def metrics(rows: Sequence[Dict[str, Any]], mode: Optional[str], ks_override: Optional[Dict[int, Tuple[float, float]]] = None) -> Dict[str, Any]:
    """按 ``mode`` 表（或显式分桶系数）加宽后，统计包住率与带宽。"""
    n = len(rows)
    both = high_ok = low_ok = 0
    pred_widths: List[float] = []
    actual_widths: List[float] = []
    ratios: List[float] = []
    for row in rows:
        anchor = row["_anchor"]
        index = bucket_of(row["_width_pre"])
        if ks_override and index in ks_override:
            k_high, k_low = ks_override[index]
        elif mode:
            k_high, k_low = bucket_ks(row["_width_pre"], mode)
        else:
            k_high, k_low = 1.0, 1.0
        high = anchor + k_high * (row["_high_pre"] - anchor)
        low = anchor + k_low * (row["_low_pre"] - anchor)
        actual_high = float(row["actual_high"])
        actual_low = float(row["actual_low"])
        h_ok = high >= actual_high
        l_ok = low <= actual_low
        both += int(h_ok and l_ok)
        high_ok += int(h_ok)
        low_ok += int(l_ok)
        pred_width = (high - low) / anchor * 100.0
        actual_width = (actual_high - actual_low) / anchor * 100.0
        pred_widths.append(pred_width)
        actual_widths.append(actual_width)
        if actual_width > 0:
            ratios.append(pred_width / actual_width)
    mean_pred = statistics.fmean(pred_widths) if pred_widths else 0.0
    mean_actual = statistics.fmean(actual_widths) if actual_widths else 0.0
    return {
        "n": n,
        "both_pct": round(both / n * 100.0, 2) if n else 0.0,
        "high_pct": round(high_ok / n * 100.0, 2) if n else 0.0,
        "low_pct": round(low_ok / n * 100.0, 2) if n else 0.0,
        "pred_width_mean_pct": round(mean_pred, 3),
        "actual_width_mean_pct": round(mean_actual, 3),
        "band_ratio": round(mean_pred / mean_actual, 3) if mean_actual else 0.0,
        "ratio_median": round(statistics.median(ratios), 3) if ratios else 0.0,
    }


def fit_table(rows: Sequence[Dict[str, Any]], *, max_median_ratio: float = 2.0, min_bucket: int = 30) -> Dict[int, Optional[Tuple[float, float]]]:
    """逐桶网格拟合 ``(k_high, k_low)``：逐行带宽比中位 ≤ 上限下，最大化「高低全包」。"""
    fitted: Dict[int, Optional[Tuple[float, float]]] = {}
    for index in range(len(BUCKET_NAMES)):
        subset = [row for row in rows if bucket_of(row["_width_pre"]) == index]
        if len(subset) < min_bucket:
            fitted[index] = None
            continue
        best: Optional[Tuple[Tuple[float, float, float], Tuple[float, float]]] = None
        for k_high in _K_GRID_HIGH:
            for k_low in _K_GRID_LOW:
                both = high_ok = low_ok = 0
                ratios: List[float] = []
                for row in subset:
                    anchor = row["_anchor"]
                    high = anchor + k_high * (row["_high_pre"] - anchor)
                    low = anchor + k_low * (row["_low_pre"] - anchor)
                    actual_high = float(row["actual_high"])
                    actual_low = float(row["actual_low"])
                    h_ok = high >= actual_high
                    l_ok = low <= actual_low
                    both += int(h_ok and l_ok)
                    high_ok += int(h_ok)
                    low_ok += int(l_ok)
                    actual_width = (actual_high - actual_low) / anchor * 100.0
                    if actual_width > 0:
                        ratios.append((high - low) / anchor * 100.0 / actual_width)
                median_ratio = statistics.median(ratios) if ratios else 9.9
                if median_ratio > max_median_ratio:
                    continue
                score = (both, min(high_ok, low_ok), -median_ratio)
                if best is None or score > best[0]:
                    best = (score, (k_high, k_low))
        fitted[index] = best[1] if best else None
    return fitted


def run_walk_forward(rows: Sequence[Dict[str, Any]], *, min_bucket: int, max_median_ratio: float) -> List[Dict[str, Any]]:
    """expanding window：前序目标日拟合，下一个目标日做样本外。"""
    dates = sorted({str(row["_date"]) for row in rows})
    folds: List[Dict[str, Any]] = []
    for step in range(1, len(dates)):
        train_dates = dates[:step]
        test_date = dates[step]
        train = [row for row in rows if row["_date"] in train_dates]
        test = [row for row in rows if row["_date"] == test_date]
        fitted = fit_table(train, max_median_ratio=max_median_ratio, min_bucket=min_bucket)
        fallback = _BAND_K_TABLES["v3"]
        applied: Dict[int, Tuple[float, float]] = {}
        used_fallback: List[str] = []
        for index in range(len(BUCKET_NAMES)):
            ks = fitted.get(index)
            if ks:
                applied[index] = ks
            else:
                applied[index] = (float(fallback[index][1]), float(fallback[index][2]))
                used_fallback.append(BUCKET_NAMES[index])
        folds.append({
            "train_dates": train_dates,
            "test_date": test_date,
            "train_n": len(train),
            "test_n": len(test),
            "fitted": {BUCKET_NAMES[i]: (list(applied[i]) if fitted.get(i) else None) for i in range(len(BUCKET_NAMES))},
            "v3_fallback_buckets": used_fallback,
            "walkforward_oos": metrics(test, None, applied),
            "legacy_oos": metrics(test, "legacy"),
            "v3_fixed_oos": metrics(test, "v3"),
        })
    return folds


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="次日带宽分桶的时间序 walk-forward 复核（只读台账）。"
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="台账库路径")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="结果 JSON 输出路径")
    parser.add_argument("--days", type=int, default=0, help="只看最近 N 个自然日的目标日（0 = 全窗口）")
    parser.add_argument("--min-dates", type=int, default=20, help="样本外复核所需的最少独立目标日数（默认 20）")
    parser.add_argument("--min-bucket", type=int, default=30, help="单桶拟合最少样本数")
    parser.add_argument("--max-median-ratio", type=float, default=2.0, help="逐行带宽比中位数上限")
    parser.add_argument("--only-recorded", action="store_true", help="只用已记录 band_mode/加宽前宽度的新行")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"[band-walkforward] 台账不存在: {db_path}", file=sys.stderr)
        return 2

    raw_rows = load_rows(db_path, days=args.days or None, only_recorded=args.only_recorded)
    prepared: List[Dict[str, Any]] = []
    alt_branch: List[Dict[str, Any]] = []
    ambiguous = recorded = 0
    for row in raw_rows:
        derived = derive_pre_band(row)
        if not derived:
            continue
        item = dict(row)
        item["_anchor"] = derived["anchor"]
        item["_high_pre"] = derived["high_pre"]
        item["_low_pre"] = derived["low_pre"]
        item["_width_pre"] = derived["width_pre"]
        item["_date"] = str(row["target_date"])
        item["_from_recorded"] = derived["source"] == "recorded"
        prepared.append(item)
        recorded += int(derived["source"] == "recorded")
        ambiguous += int(derived["ambiguous"])
        # 多解行另取一支反推，用于给「反推假设」自身的稳健性区间（不替代主口径）
        alt = derive_pre_band(row, branch=1) if derived["ambiguous"] else derived
        if alt:
            alt_item = dict(item)
            alt_item.update({
                "_anchor": alt["anchor"],
                "_high_pre": alt["high_pre"],
                "_low_pre": alt["low_pre"],
                "_width_pre": alt["width_pre"],
            })
            alt_branch.append(alt_item)

    dates = sorted({row["_date"] for row in prepared})
    per_date_counts = {day: sum(1 for row in prepared if row["_date"] == day) for day in dates}
    print(
        f"[band-walkforward] 干净 engine 行 {len(prepared)}"
        f"（台账原始 {len(raw_rows)}，记录口径 {recorded}，legacy 反推 {len(prepared) - recorded}，"
        f"多解行 {ambiguous}），目标日 {len(dates)} 个: {', '.join(dates) or '无'}"
    )

    if len(dates) < args.min_dates:
        print(
            f"[band-walkforward] 未达样本外门槛：需 {args.min_dates} 个目标日，"
            f"当前仅 {len(dates)} 个（差 {args.min_dates - len(dates)} 天）。逐日覆盖:"
        )
        for day in dates:
            print(f"  {day}: {per_date_counts[day]}")
        print(
            "[band-walkforward] 按文档口径，样本外结论不足即不产出结论；"
            "台账每日盘后回测会继续补齐 actual，达到门槛后重跑本脚本即可。"
        )
        return 1

    result: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ledger": str(db_path),
        "min_dates": args.min_dates,
        "n_rows": len(prepared),
        "n_raw_rows": len(raw_rows),
        "n_recorded_band": recorded,
        "n_legacy_reconstructed": len(prepared) - recorded,
        "ambiguous_rows": ambiguous,
        "target_date_counts": per_date_counts,
        "per_date": {},
        "walk_forward": {},
    }
    for day in dates:
        subset = [row for row in prepared if row["_date"] == day]
        result["per_date"][day] = {mode: metrics(subset, mode) for mode in CANDIDATE_MODES}
        if ambiguous:
            # 稳健性区间：多解行改取另一支反推后，同一 v3 表的指标会怎么动。
            alt_subset = [row for row in alt_branch if row["_date"] == day]
            result["per_date"][day]["v3_ambiguous_alt"] = metrics(alt_subset, "v3")

    folds = run_walk_forward(
        prepared, min_bucket=args.min_bucket, max_median_ratio=args.max_median_ratio
    )
    result["walk_forward"] = {"fold_count": len(folds), "folds": folds}

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    for day in dates:
        print(f"\n[{day}] n={per_date_counts[day]}")
        for mode in CANDIDATE_MODES:
            print(f"  {mode:6s} {result['per_date'][day][mode]}")
        if "v3_ambiguous_alt" in result["per_date"][day]:
            print(f"  v3(alt) {result['per_date'][day]['v3_ambiguous_alt']}")
    for fold in folds:
        print(f"\nfold train={fold['train_dates']} -> test={fold['test_date']}")
        print(f"  fitted={fold['fitted']} fallback={fold['v3_fallback_buckets']}")
        print(f"  OOS walkforward {fold['walkforward_oos']}")
        print(f"  legacy         {fold['legacy_oos']}")
        print(f"  v3(fixed)      {fold['v3_fixed_oos']}")
    print(f"\n[band-walkforward] written: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
