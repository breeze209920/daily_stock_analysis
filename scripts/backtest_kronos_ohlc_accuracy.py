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


def load_rows(db: Path) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            """
            SELECT stock_code, target_date, band_mode, band_width_pre_pct, anchor_close,
                   pred_open, pred_high, pred_low, pred_close,
                   actual_open, actual_high, actual_low, actual_close
            FROM next_day_forecasts
            WHERE actual_open IS NOT NULL AND actual_high IS NOT NULL
              AND actual_low IS NOT NULL AND actual_close IS NOT NULL
              AND anchor_close > 0 AND pred_open > 0 AND pred_high > 0
              AND pred_low > 0 AND pred_close > 0 AND pred_high >= pred_low
              AND band_mode IS NOT NULL AND band_width_pre_pct > 0
              AND LOWER(COALESCE(row_state, '')) != 'provisional'
              AND (actual_quality_reason IS NULL OR actual_quality_reason = '')
              AND LOWER(COALESCE(engine_tier, '')) NOT IN ('listing-prior', 'panel')
            """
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
            for r, pl in zip(records, ev["pred_l"])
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


def main() -> int:
    parser = argparse.ArgumentParser(description="次日四价预测精度回测（v3 → v4）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--mode", default="v4", choices=("v3", "v4", "legacy", "v2"))
    parser.add_argument("--write-report", action="store_true", help="写入 .claude/reviews/")
    args = parser.parse_args()

    rows = load_rows(Path(args.db))
    records = build_records(rows)
    if not records:
        print("[backtest] 无可回测样本（台账缺少 actual_* 或 band 留痕）", file=sys.stderr)
        return 2

    days = sorted({r["day"] for r in records})
    print("[backtest] 样本 %d 行 / %d 个目标日：%s（原始候选 %d 行）" % (
        len(records), len(days), ",".join(days), len(rows)))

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
