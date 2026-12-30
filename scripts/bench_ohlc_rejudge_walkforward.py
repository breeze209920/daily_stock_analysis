#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""9:25 盘面重判离线 walk-forward 评估与分桶校准脚本（只读本地日线，不触网）。

用法:
  # 全量回放：对比「固定预测」与「9:25 盘面重判」的逐字段误差 / 包住率 / 门控分组
  python scripts/bench_ohlc_rejudge_walkforward.py --json-out data/acceptance/ohlc_rejudge_walkforward.json

  # 同时产出分缺口桶的振幅校准参数（供 intraday_realtime_adapter 读取，缺失即回退冷启动）
  python scripts/bench_ohlc_rejudge_walkforward.py --params-out data/acceptance/ohlc_rejudge_params.json

  # 快速自检
  python scripts/bench_ohlc_rejudge_walkforward.py --codes 600036 --max-steps 120

口径（无未来函数）:
  · 每个交易日 t 只用 t 之前的历史日线：ATR / 昨日振幅 / 吸筹区间（capital_accumulation.detect）/
    固定预测（ohlc_forecast.build_ohlc_forecast）全部只用 hist=bars[:t]；
  · 「最近 N 期收盘 MAPE」只由 t 之前已经核对过的固定预测误差滚动计算（≥3 期才启用）；
  · 竞价 / 盘口 / 资金 / 市场上下文在历史日线中不可得，统一按缺失处理（与线上缺失降级同口径）；
  · 校准参数只按「缺口分桶 × 实际振幅/预测振幅」做收缩（先验 1.0，最小样本 30，夹在 0.8–1.3），
    写入独立 JSON，可删除回滚。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

SCHEMA_VERSION = 1
DEFAULT_DATA_DIR = os.path.join(_ROOT, "data", "quant_lab", "bars")
DEFAULT_JSON_OUT = os.path.join(_ROOT, "data", "acceptance", "ohlc_rejudge_walkforward.json")
WARMUP = 30
RECENT_PERIODS = 5
SHRINK_M = 30.0
SCALE_MIN, SCALE_MAX = 0.8, 1.3


def _load_rows(path: str) -> List[Dict[str, Any]]:
    from src.quant_lab.data import load_bars

    frame = load_bars(path)
    rows: List[Dict[str, Any]] = []
    for rec in frame.to_dict("records"):
        rows.append({
            "date": str(rec.get("date") or rec.get("trade_date") or "")[:10],
            "open": float(rec["open"]), "high": float(rec["high"]),
            "low": float(rec["low"]), "close": float(rec["close"]),
            "volume": float(rec.get("volume") or 0.0),
        })
    return rows


def _ape(pred: Optional[float], actual: Optional[float]) -> Optional[float]:
    if pred is None or actual is None or actual == 0:
        return None
    return abs(float(pred) - float(actual)) / abs(float(actual)) * 100.0


class _Bucket:
    def __init__(self) -> None:
        self.sum: float = 0.0
        self.n: int = 0

    def add(self, value: Optional[float]) -> None:
        if value is not None:
            self.sum += value
            self.n += 1

    def mean(self) -> Optional[float]:
        return round(self.sum / self.n, 4) if self.n else None


class _Metrics:
    FIELDS = ("high", "low", "close")

    def __init__(self) -> None:
        self.n = 0
        self.ape: Dict[str, _Bucket] = {f: _Bucket() for f in self.FIELDS}
        self.open_ape = _Bucket()
        self.hit1_close = 0
        self.hit1_n = 0
        self.cover_high = 0
        self.cover_low = 0
        self.cover_both = 0
        self.cover_n = 0

    def add(self, pred: Dict[str, Any], actual: Dict[str, Any]) -> None:
        self.n += 1
        self.open_ape.add(_ape(pred.get("open"), actual.get("open")))
        for field in self.FIELDS:
            self.ape[field].add(_ape(pred.get(field), actual.get(field)))
        close_err = _ape(pred.get("close"), actual.get("close"))
        if close_err is not None:
            self.hit1_n += 1
            self.hit1_close += int(close_err <= 1.0)
        if pred.get("high") is not None and pred.get("low") is not None:
            self.cover_n += 1
            ch = float(pred["high"]) >= float(actual["high"])
            cl = float(pred["low"]) <= float(actual["low"])
            self.cover_high += int(ch)
            self.cover_low += int(cl)
            self.cover_both += int(ch and cl)

    def summary(self) -> Dict[str, Any]:
        n = self.n

        def _pct(x: int, d: int) -> Optional[float]:
            return round(x / d * 100.0, 2) if d else None

        return {
            "steps": n,
            "open_mape_pct": self.open_ape.mean(),
            "high_mape_pct": self.ape["high"].mean(),
            "low_mape_pct": self.ape["low"].mean(),
            "close_mape_pct": self.ape["close"].mean(),
            "close_hit1_pct": _pct(self.hit1_close, self.hit1_n),
            "high_cover_pct": _pct(self.cover_high, self.cover_n),
            "low_cover_pct": _pct(self.cover_low, self.cover_n),
            "both_cover_pct": _pct(self.cover_both, self.cover_n),
        }


def _shrunk_scale(sum_ratio: float, n: int) -> float:
    if n <= 0:
        return 1.0
    value = (sum_ratio + SHRINK_M * 1.0) / (n + SHRINK_M)
    return round(max(SCALE_MIN, min(SCALE_MAX, value)), 4)


def run(
    *, data_dir: str, codes: Optional[List[str]], max_steps: Optional[int],
    params: Optional[Dict[str, Any]], progress_every: int = 500,
) -> Dict[str, Any]:
    from src.core.price_limit import limit_prices
    from src.services.capital_accumulation.engine import detect
    from src.services.ohlc_forecast import build_ohlc_forecast
    from src.services.ohlc_rejudge import (
        accumulation_evidence_from_analysis,
        atr_pct_from_bars,
        gap_bucket,
        prev_amplitude_pct_from_bars,
        rejudge_v1,
    )

    files = sorted(glob.glob(os.path.join(data_dir, "*.csv")))
    if codes:
        wanted = {c.strip().upper() for c in codes}
        files = [f for f in files if Path(f).stem.upper() in wanted]

    fixed_m = _Metrics()
    rejudge_m = _Metrics()
    gate_counts = {"passed": 0, "failed": 0, "unavailable": 0}
    gate_fixed_close: Dict[str, _Bucket] = {k: _Bucket() for k in gate_counts}
    gate_rejudge_close: Dict[str, _Bucket] = {k: _Bucket() for k in gate_counts}
    gate_rejudge_cover: Dict[str, List[int]] = {k: [0, 0] for k in gate_counts}
    calib: Dict[str, Dict[str, float]] = {}
    global_calib = {"sum_ratio": 0.0, "n": 0}
    skipped = 0
    started = time.time()

    for path in files:
        code = Path(path).stem
        try:
            rows = _load_rows(path)
        except Exception as exc:  # noqa: BLE001 - 单文件失败跳过
            print("[skip] %s: %s" % (code, exc))
            continue
        if len(rows) <= WARMUP + 2:
            continue
        recent_apes: deque = deque(maxlen=RECENT_PERIODS)
        end = len(rows) - 1
        if max_steps:
            start_i = max(WARMUP, end - int(max_steps) + 1)
        else:
            start_i = WARMUP
        for i in range(start_i, end + 1):
            hist = rows[:i]
            actual = rows[i]
            prev_close = rows[i - 1]["close"]
            try:
                fixed = build_ohlc_forecast(hist, None, code=code)
            except Exception:  # noqa: BLE001 - 固定预测失败按跳过
                skipped += 1
                continue
            if not all(fixed.get(k) for k in ("open", "high", "low", "close")):
                skipped += 1
                continue
            atr = atr_pct_from_bars(hist)
            prev_amp = prev_amplitude_pct_from_bars(hist)
            recent_mape = (sum(recent_apes) / len(recent_apes)) if len(recent_apes) >= 3 else None
            try:
                acc = accumulation_evidence_from_analysis(detect(hist))
            except Exception:  # noqa: BLE001 - 吸筹不可用按缺失
                acc = None
            lu, ld = limit_prices(code, prev_close, as_of=actual["date"])
            common = dict(
                open_price=actual["open"], prev_close=prev_close,
                pred_open=fixed["open"], pred_high=fixed["high"],
                pred_low=fixed["low"], pred_close=fixed["close"],
                atr_pct=atr, prev_amplitude_pct=prev_amp,
                recent_mape_pct=recent_mape, auction=None, accumulation=acc,
                market=None, limit_up=lu, limit_down=ld,
            )
            raw = rejudge_v1(**common)
            if not raw.get("available"):
                skipped += 1
                continue
            # 校准样本：实际振幅 / 未校准重判振幅（按缺口分桶）
            pred_range = float(raw["high"]) - float(raw["low"])
            if pred_range > 0 and prev_close > 0:
                ratio = (float(actual["high"]) - float(actual["low"])) / pred_range
                key = gap_bucket(raw.get("gap_pct"))
                bucket = calib.setdefault(key, {"sum_ratio": 0.0, "n": 0})
                bucket["sum_ratio"] += ratio
                bucket["n"] += 1
                global_calib["sum_ratio"] += ratio
                global_calib["n"] += 1

            final = rejudge_v1(**common, params=params) if params else raw
            fixed_m.add(fixed, actual)
            rejudge_m.add(final, actual)
            status = str((final.get("gate") or {}).get("status") or "unavailable")
            gate_counts[status] = gate_counts.get(status, 0) + 1
            gate_fixed_close.setdefault(status, _Bucket()).add(_ape(fixed.get("close"), actual["close"]))
            gate_rejudge_close.setdefault(status, _Bucket()).add(_ape(final.get("close"), actual["close"]))
            cover = gate_rejudge_cover.setdefault(status, [0, 0])
            if final.get("high") is not None and final.get("low") is not None:
                cover[1] += 1
                cover[0] += int(float(final["high"]) >= float(actual["high"])
                                and float(final["low"]) <= float(actual["low"]))
            ape_close = _ape(fixed.get("close"), actual["close"])
            if ape_close is not None:
                recent_apes.append(ape_close)

        if progress_every and fixed_m.n and fixed_m.n % progress_every < 400:
            print("[progress] steps=%d stocks_done=%s elapsed=%.1fs" % (
                fixed_m.n, code, time.time() - started))

    total = fixed_m.n + skipped
    by_gap = {}
    for key, bucket in sorted(calib.items()):
        n = int(bucket["n"])
        by_gap[key] = {
            "n": n,
            "mean_ratio": round(bucket["sum_ratio"] / n, 4) if n else None,
            "shrunk_scale": _shrunk_scale(bucket["sum_ratio"], n) if n >= int(SHRINK_M) else 1.0,
        }
    gate_out: Dict[str, Any] = {}
    for status, count in gate_counts.items():
        cover_pair = gate_rejudge_cover.get(status, [0, 0])
        gate_out[status] = {
            "count": count,
            "share_pct": round(count / fixed_m.n * 100.0, 2) if fixed_m.n else None,
            "fixed_close_mape_pct": gate_fixed_close.get(status, _Bucket()).mean(),
            "rejudge_close_mape_pct": gate_rejudge_close.get(status, _Bucket()).mean(),
            "rejudge_both_cover_pct": (round(cover_pair[0] / cover_pair[1] * 100.0, 2)
                                       if cover_pair[1] else None),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "data_dir": data_dir,
        "codes": [Path(f).stem for f in files],
        "steps": fixed_m.n,
        "skipped": skipped,
        "skip_rate_pct": round(skipped / total * 100.0, 2) if total else None,
        "fixed_prior": fixed_m.summary(),
        "rejudge": rejudge_m.summary(),
        "gate": gate_out,
        "calibration": {
            "shrink_m": SHRINK_M,
            "min_bucket_samples": int(SHRINK_M),
            "scale_bounds": [SCALE_MIN, SCALE_MAX],
            "by_gap_bucket": by_gap,
            "global_mean_ratio": round(global_calib["sum_ratio"] / global_calib["n"], 4)
            if global_calib["n"] else None,
            "global_shrunk_scale": _shrunk_scale(global_calib["sum_ratio"], global_calib["n"]),
        },
        "elapsed_s": round(time.time() - started, 1),
    }


def build_params(report: Dict[str, Any]) -> Dict[str, Any]:
    calib = report.get("calibration") or {}
    by_gap = {k: v["shrunk_scale"] for k, v in (calib.get("by_gap_bucket") or {}).items()
              if v.get("shrunk_scale") is not None}
    return {
        "version": 1,
        "method": "gap_bucket_shrinkage",
        "shrink_m": SHRINK_M,
        "amp_scale_by_gap": by_gap,
        "amp_scale": calib.get("global_shrunk_scale", 1.0),
        "samples": report.get("steps"),
        "generated_at": report.get("generated_at"),
        "source": "scripts/bench_ohlc_rejudge_walkforward.py",
        "note": "分缺口桶振幅校准系数（先验收缩，样本不足桶回退全局/1.0）；删除文件即回滚冷启动先验",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="9:25 盘面重判 walk-forward 评估与分桶校准")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR)
    parser.add_argument("--codes", default="", help="逗号分隔的标的代码（缺省全部）")
    parser.add_argument("--max-steps", type=int, default=0, help="每只标的最近 N 步（0=全量）")
    parser.add_argument("--params-in", default="", help="读取已有校准参数做对比评估")
    parser.add_argument("--params-out", default="", help="写出分桶校准参数 JSON")
    parser.add_argument("--json-out", default=DEFAULT_JSON_OUT)
    args = parser.parse_args(argv)

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
    params = None
    if args.params_in:
        params = json.loads(Path(args.params_in).read_text(encoding="utf-8"))
    report = run(data_dir=args.data_dir, codes=codes,
                 max_steps=args.max_steps or None, params=params)

    out_path = Path(args.json_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.params_out:
        p_path = Path(args.params_out)
        p_path.parent.mkdir(parents=True, exist_ok=True)
        p_path.write_text(json.dumps(build_params(report), ensure_ascii=False, indent=2), encoding="utf-8")

    print("steps=%s skipped=%s elapsed=%ss" % (report["steps"], report["skipped"], report["elapsed_s"]))
    for name in ("fixed_prior", "rejudge"):
        s = report[name]
        print("%-11s closeMAPE=%s highMAPE=%s lowMAPE=%s hit1=%s%% bothCover=%s%% openMAPE=%s" % (
            name, s.get("close_mape_pct"), s.get("high_mape_pct"), s.get("low_mape_pct"),
            s.get("close_hit1_pct"), s.get("both_cover_pct"), s.get("open_mape_pct")))
    for status, g in report["gate"].items():
        print("gate[%s] n=%s share=%s%% fixedClose=%s rejudgeClose=%s rejudgeCover=%s%%" % (
            status, g["count"], g["share_pct"], g["fixed_close_mape_pct"],
            g["rejudge_close_mape_pct"], g["rejudge_both_cover_pct"]))
    print("calibration: global=%s by_gap=%s" % (
        report["calibration"].get("global_shrunk_scale"),
        {k: v["shrunk_scale"] for k, v in (report["calibration"].get("by_gap_bucket") or {}).items()}))
    print("json -> %s" % out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
