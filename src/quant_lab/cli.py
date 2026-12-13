# -*- coding: utf-8 -*-
"""Quant Lab 命令行入口。

    python -m src.quant_lab --input bars.csv --code 600519
    python -m src.quant_lab --code 600519 --apply-weights
    python -m src.quant_lab --input bars.csv --forecast-only
    python -m src.quant_lab --input bars.csv --max-steps 120 --no-report
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.quant_lab.data import BarsError, load_bars, resolve_bars_path
from src.quant_lab.predictor import forecast_next
from src.quant_lab.report import write_outputs
from src.quant_lab.strength import load_weights, save_weights, state_dir
from src.quant_lab.walkforward import MIN_HISTORY_DEFAULT, run_walkforward


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.quant_lab",
        description="独立 A 股量化分析：OHLC 前推验证 + 偏差反馈 + 强度权重迭代",
    )
    parser.add_argument("-i", "--input", help="本地 OHLCV 日线文件（CSV / JSON）")
    parser.add_argument("--code", help="标的代码；未给 --input 时按 <state-dir>/bars/<code>.csv 查找")
    parser.add_argument("--state-dir", help="状态目录（默认 data/quant_lab，可用 QUANT_LAB_STATE_DIR 覆盖）")
    parser.add_argument("--out-dir", default="reports", help="报告输出目录（默认 reports）")
    parser.add_argument("--min-history", type=int, default=MIN_HISTORY_DEFAULT,
                        help=f"前推所需最少历史日线（默认 {MIN_HISTORY_DEFAULT}）")
    parser.add_argument("--max-steps", type=int, default=None, help="只验证最近 N 个交易日")
    parser.add_argument("--learning-rate", type=float, default=0.35, help="权重步进学习率（0~1）")
    parser.add_argument("--apply-weights", action="store_true", help="把本轮提案写入权重状态文件")
    parser.add_argument("--forecast-only", action="store_true", help="只输出下一交易日预测，不做前推验证")
    parser.add_argument("--no-report", action="store_true", help="不写 JSON / HTML 报告")
    return parser


def _print_summary(payload: Dict[str, Any]) -> None:
    summary = payload.get("summary") or {}
    naive = payload.get("naive_summary") or {}
    close_field = (summary.get("fields") or {}).get("close") or {}
    print(f"[quant-lab] {payload.get('code') or 'OHLC'}  前推 {payload.get('steps')} 步 "
          f"({payload.get('start_date')} → {payload.get('end_date')})")
    print(f"  收盘 MAPE   : {summary.get('mape_mean_pct')}%  "
          f"(朴素基线 {naive.get('mape_mean_pct')}%)")
    print(f"  收盘 1% 命中: {close_field.get('hit_1pct_rate')}%")
    diagnostics = summary.get("direction_diagnostics") or {}
    print(f"  方向命中率  : {summary.get('direction_hit_rate_pct')}%  "
          f"(覆盖 {diagnostics.get('coverage_pct')}%，"
          f"恒定看跌基线 {diagnostics.get('always_down_hit_rate_pct')}%，"
          f"弃权 {diagnostics.get('abstained')})")
    print(f"  定级分布    : {summary.get('grades')}")

    proposal = payload.get("weights") or {}
    before = proposal.get("before") or {}
    after = proposal.get("after") or {}
    print("  强度权重    : " + "  ".join(
        f"{name} {before.get(name, 0):.3f}→{after.get(name, 0):.3f}"
        for name in ("trend", "momentum", "volume", "volatility")
    ))
    print(f"  校准结论    : {proposal.get('reason')}")

    latest = payload.get("latest_forecast") or {}
    forecast = latest.get("forecast") or {}
    if forecast:
        print(f"  下一交易日  : 开 {forecast.get('open')} 高 {forecast.get('high')} "
              f"低 {forecast.get('low')} 收 {forecast.get('close')} "
              f"({latest.get('change_pct')}%) 强度 {(latest.get('strength') or {}).get('score')}")


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    base_state_dir = Path(args.state_dir).expanduser() if args.state_dir else state_dir()

    try:
        bars_path = resolve_bars_path(args.input, args.code, base_state_dir)
        frame = load_bars(bars_path)
    except BarsError as exc:
        print(f"[quant-lab] 输入错误: {exc}", file=sys.stderr)
        return 2

    code = args.code or bars_path.stem
    weights = load_weights(base_state_dir)

    if args.forecast_only:
        payload = forecast_next(frame, code=code, weights=weights)
        if not payload.get("available"):
            print(f"[quant-lab] 无法生成预测: {payload.get('reason')}", file=sys.stderr)
            return 2
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        if not args.no_report:
            paths = write_outputs(payload, args.out_dir, name=f"{code}_forecast", write_html=True)
            print(f"[quant-lab] 报告已写出: {paths}", file=sys.stderr)
        return 0

    result = run_walkforward(
        frame,
        code=code,
        min_history=args.min_history,
        max_steps=args.max_steps,
        weights=weights,
        learning_rate=args.learning_rate,
    )
    if not result.get("available"):
        print(f"[quant-lab] 无法完成验证: {result.get('reason')}", file=sys.stderr)
        return 2

    proposal = result.get("weights") or {}
    if args.apply_weights and proposal.get("changed"):
        path = save_weights(
            proposal["after"],
            base_state_dir,
            meta={
                "code": code,
                "steps": result.get("steps"),
                "summary": {
                    "mape_mean_pct": (result.get("summary") or {}).get("mape_mean_pct"),
                    "direction_hit_rate_pct": (result.get("summary") or {}).get("direction_hit_rate_pct"),
                },
            },
        )
        print(f"[quant-lab] 权重已写入: {path}")

    _print_summary(result)

    if not args.no_report:
        paths = write_outputs(result, args.out_dir, name=code, write_html=True)
        print(f"[quant-lab] 报告已写出: {paths}")
    return 0
