#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OHLC 四价预测离线 walk-forward 精度基准（可复现、可回归对比）。

用法:
  # 跑全量样本并输出逐字段 MAPE / 方向命中 / 定级分布
  python3 scripts/bench_ohlc_walkforward.py --json-out /tmp/ohlc_wf.json

  # 与历史快照对比：任一字段 MAPE 变差超过阈值或方向命中下降超过阈值 → 退出码 1
  python3 scripts/bench_ohlc_walkforward.py --compare /tmp/ohlc_wf_baseline.json

  # 只跑指定标的 / 限制步数（快速自检）
  python3 scripts/bench_ohlc_walkforward.py --codes 600519,000001 --max-steps 200

口径说明:
  - 数据来自 ``data/quant_lab/bars/*.csv``（``src.quant_lab.data.load_bars`` 读取），
    验证协议完全委托 ``src.quant_lab.walkforward.run_walkforward``：每一步只使用当时及以前的行情作预测；本轮评估固定初始权重，窗口结束后再基于已验证样本
    生成下一轮权重提案，不把提案回灌到本轮预测，也不写入权重文件。
  - 聚合口径与 ``run_walkforward`` 的 summary 一致：按各标的步数加权平均逐字段 MAPE。
  - 本脚本只读数据、只写 ``--json-out`` 指定文件，不落库、不改权重、不触发通知。
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

SCHEMA_VERSION = 1
FIELDS = ("open", "high", "low", "close")
DEFAULT_DATA_DIR = os.path.join(_ROOT, "data", "quant_lab", "bars")
# 劣化门槛：字段 MAPE 上升超过该百分点、或方向命中下降超过该百分点即判劣化
DEFAULT_MAX_MAPE_REGRESS_PP = 0.05
DEFAULT_MAX_DIR_DROP_PP = 2.0


def aggregate(records: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """按步数加权聚合逐字段 MAPE（与 run_walkforward summary 同口径）。"""
    steps = sum(int(rec.get("steps") or 0) for rec in records.values())
    if steps <= 0:
        return {"steps": 0, "mape": {}, "naive": {}, "direction_hit_rate_pct": None}

    def _weighted(field: str, key: str) -> Optional[float]:
        total = 0.0
        weight = 0
        for rec in records.values():
            n = int(rec.get("steps") or 0)
            value = (rec.get(key) or {}).get(field)
            if n > 0 and value is not None:
                total += float(value) * n
                weight += n
        return round(total / weight, 4) if weight else None

    dir_total = 0.0
    dir_weight = 0
    for rec in records.values():
        n = int(rec.get("steps") or 0)
        value = rec.get("dir")
        if n > 0 and value is not None:
            dir_total += float(value) * n
            dir_weight += n
    return {
        "steps": steps,
        "mape": {field: _weighted(field, "mape") for field in FIELDS},
        "naive": {field: _weighted(field, "naive") for field in FIELDS},
        "direction_hit_rate_pct": round(dir_total / dir_weight, 2) if dir_weight else None,
    }


def compare_snapshots(
    current: Dict[str, Any],
    baseline: Dict[str, Any],
    max_mape_regress_pp: float = DEFAULT_MAX_MAPE_REGRESS_PP,
    max_dir_drop_pp: float = DEFAULT_MAX_DIR_DROP_PP,
) -> List[str]:
    """对比快照；劣化或指标缺失均返回问题（空列表表示可比较且未劣化）。"""
    problems: List[str] = []
    missing_metrics: List[str] = []
    cur_agg = current.get("aggregate") or {}
    base_agg = baseline.get("aggregate") or {}
    cur_mape = cur_agg.get("mape") or {}
    base_mape = base_agg.get("mape") or {}

    def _finite_number(value: Any) -> Optional[float]:
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    for field in FIELDS:
        c = _finite_number(cur_mape.get(field))
        b = _finite_number(base_mape.get(field))
        if c is None or b is None:
            absent = []
            if c is None:
                absent.append("当前快照")
            if b is None:
                absent.append("基线快照")
            missing_metrics.append(f"{field} MAPE（{'、'.join(absent)}缺失或无效）")
            continue
        delta = c - b
        if delta > max_mape_regress_pp:
            problems.append(
                f"{field} MAPE 劣化 +{delta:.4f}pp（{b:.4f} -> {c:.4f}，门槛 {max_mape_regress_pp}pp）"
            )

    cur_dir = _finite_number(cur_agg.get("direction_hit_rate_pct"))
    base_dir = _finite_number(base_agg.get("direction_hit_rate_pct"))
    if cur_dir is None or base_dir is None:
        absent = []
        if cur_dir is None:
            absent.append("当前快照")
        if base_dir is None:
            absent.append("基线快照")
        missing_metrics.append(f"方向命中率（{'、'.join(absent)}缺失或无效）")
    else:
        drop = base_dir - cur_dir
        if drop > max_dir_drop_pp:
            problems.append(
                f"方向命中率下降 -{drop:.2f}pp（{base_dir:.2f} -> {cur_dir:.2f}，门槛 {max_dir_drop_pp}pp）"
            )

    if missing_metrics:
        problems.append("无法比较：缺少可用指标 " + "；".join(missing_metrics))
    return problems


def run_benchmark(
    data_dir: str = DEFAULT_DATA_DIR,
    codes: Optional[Sequence[str]] = None,
    max_steps: Optional[int] = None,
) -> Dict[str, Any]:
    """执行 walk-forward 基准并返回快照字典。"""
    from src.quant_lab.data import load_bars
    from src.quant_lab.walkforward import run_walkforward

    wanted = {str(c).strip() for c in codes} if codes else None
    paths: Iterable[str] = sorted(glob.glob(os.path.join(data_dir, "*.csv")))
    records: Dict[str, Dict[str, Any]] = {}
    started = time.time()
    for path in paths:
        code = Path(path).stem
        if wanted is not None and code not in wanted:
            continue
        frame = load_bars(path)
        t0 = time.time()
        res = run_walkforward(frame, code=code, max_steps=max_steps)
        elapsed = time.time() - t0
        if not res.get("available"):
            print(f"[skip] {code}: {res.get('reason')}", file=sys.stderr)
            continue
        summary = res["summary"]
        naive = res["naive_summary"]
        records[code] = {
            "steps": res["steps"],
            "seconds": round(elapsed, 2),
            "mape": {k: summary["fields"][k]["mape_pct"] for k in FIELDS},
            "naive": {k: naive["fields"][k]["mape_pct"] for k in FIELDS},
            "dir": summary["direction_hit_rate_pct"],
            "grades": summary["grades"],
        }
        print(f"{code} {json.dumps(records[code], ensure_ascii=False)}", flush=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "data_dir": os.path.abspath(data_dir),
        "max_steps": max_steps,
        "elapsed_seconds": round(time.time() - started, 1),
        "codes": records,
        "aggregate": aggregate(records),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OHLC 四价预测 walk-forward 精度基准")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="日线 CSV 目录（默认 data/quant_lab/bars）")
    parser.add_argument("--codes", default="", help="只跑指定标的（逗号分隔，如 600519,000001）")
    parser.add_argument("--max-steps", type=int, default=0, help="每标的限制步数（0=全量）")
    parser.add_argument("--json-out", default="", help="快照输出路径（JSON）")
    parser.add_argument("--compare", default="", help="与基线快照对比，指标缺失或劣化则退出码 1")
    parser.add_argument("--max-mape-regress-pp", type=float, default=DEFAULT_MAX_MAPE_REGRESS_PP)
    parser.add_argument("--max-dir-drop-pp", type=float, default=DEFAULT_MAX_DIR_DROP_PP)
    args = parser.parse_args(argv)

    codes = [c for c in args.codes.split(",") if c.strip()] or None
    snapshot = run_benchmark(
        data_dir=args.data_dir,
        codes=codes,
        max_steps=args.max_steps or None,
    )
    aggregate_result = snapshot.get("aggregate") or {}
    if int(aggregate_result.get("steps") or 0) <= 0:
        print(
            "[bench] 无有效 walk-forward 样本（aggregate.steps=0）；"
            "请检查数据目录、标的筛选和样本长度",
            file=sys.stderr,
        )
        return 2

    print("AGG", json.dumps(aggregate_result, ensure_ascii=False))
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[bench] 快照已写入 {out_path}")

    if args.compare:
        with open(args.compare, encoding="utf-8") as fh:
            baseline = json.load(fh)
        problems = compare_snapshots(
            snapshot,
            baseline,
            max_mape_regress_pp=args.max_mape_regress_pp,
            max_dir_drop_pp=args.max_dir_drop_pp,
        )
        if problems:
            for item in problems:
                print(f"[compare] {item}", file=sys.stderr)
            return 1
        print("[bench] 对比通过：指标齐全且无字段劣化超门槛")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
