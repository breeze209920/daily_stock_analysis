#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""基于本地全市场仓库生成 3/5/7 日预测校正表。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.services.kronos.horizon_calibration import build_payload, market_bucket
from src.services.kronos.horizon_validation import backtest_horizon_history, make_kronos_predictor
from src.services.kronos.service import _load_warehouse_history

# 标定可用性的覆盖门槛：成功走查的股票数须达到请求数的该比例。
# 仓库写锁争用会让大批股票被静默跳过（2026-10-07 实测 180 只仅 24 只成功），
# 残缺样本绝不能被判为可用、更不能成为线上标准。
MIN_COVERAGE_RATIO = 0.8


def _select_codes(per_bucket: int) -> list[str]:
    import duckdb

    warehouse = REPO_ROOT / "data" / "warehouse.duckdb"
    if not warehouse.is_file():
        raise FileNotFoundError(f"仓库不存在: {warehouse}")
    connection = duckdb.connect(str(warehouse), read_only=True)
    try:
        patterns = {
            "main": "^(60|00)",
            "growth": "^(30|68)",
            "bse": "^(43|83|87|88|92)",
            "alpha": "^[A-Za-z]",
        }
        rows: list[tuple] = []
        for pattern in patterns.values():
            rows.extend(
                connection.execute(
                    """
                    SELECT code, count(*) AS bars
                    FROM daily_bars
                    WHERE regexp_matches(code, ?)
                    GROUP BY code
                    HAVING count(*) >= 120
                    ORDER BY hash(code)
                    LIMIT ?
                    """,
                    [pattern, max(1, int(per_bucket))],
                ).fetchall()
            )
    finally:
        connection.close()
    return list(dict.fromkeys(str(row[0]) for row in rows))


def _is_payload_active(
    *,
    train_stocks: int,
    validation_stocks: int,
    requested: int,
    samples_total: int,
    min_ratio: float = MIN_COVERAGE_RATIO,
) -> bool:
    """标定是否可用。

    覆盖不足、留出集为空、样本过少，任一成立即判不可用。抽成纯函数是为了让
    「残缺标定不得上线」这条约束可被单测钉住。
    """
    if train_stocks <= 0 or validation_stocks <= 0:
        return False
    if requested > 0 and (train_stocks + validation_stocks) < min_ratio * requested:
        return False
    return samples_total >= 300


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".horizon-calib.", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _run_backtests(codes: list[str], stride: int, max_windows: int,
                   horizons: tuple[int, ...] | None = None,
                   predictor=None,
                   min_history: int = 60,
                   records_fp=None) -> tuple[list[dict], list[dict]]:
    results: list[dict] = []
    skipped: list[dict] = []
    started = time.monotonic()
    for index, code in enumerate(codes, start=1):
        frame = _load_warehouse_history(code)
        if frame is None or frame.empty:
            skipped.append({"code_hash": hashlib.sha256(code.encode()).hexdigest()[:12], "reason": "history_unavailable"})
            continue
        if "date" in frame.columns:
            frame = frame.rename(columns={"date": "timestamps"})
        # horizons 为空时沿用 backtest_horizon_history 的默认 (3,5,7)，保持既有行为不变
        bt_kwargs: dict = {
            "stock_code": code,
            "stride": stride,
            "max_windows": max_windows,
            "min_history": min_history,
        }
        if horizons:
            bt_kwargs["horizons"] = tuple(int(h) for h in horizons)
        if predictor is not None:
            bt_kwargs["predictor"] = predictor
        if records_fp is not None:
            bt_kwargs["include_records"] = True
        result = backtest_horizon_history(frame, **bt_kwargs)
        result["market_bucket"] = market_bucket(code)
        if result.get("success"):
            results.append(result)
        else:
            skipped.append({"code_hash": hashlib.sha256(code.encode()).hexdigest()[:12], "reason": result.get("error")})
        # 逐股落盘：Kronos 预测器下整体耗时小时级，中途中断也不该丢掉已算出的明细
        if records_fp is not None:
            for record in result.get("records") or []:
                records_fp.write(json.dumps(record, ensure_ascii=False) + "\n")
            records_fp.flush()
        # 进度可见：Kronos 预测器下整体耗时可达小时级，必须能观测到推进
        if predictor is not None:
            elapsed = time.monotonic() - started
            print(
                f"  [{index}/{len(codes)}] {code} 窗口={result.get('windows')} "
                f"跳过={result.get('skipped_windows')} 累计={elapsed:.0f}s",
                file=sys.stderr, flush=True,
            )
    return results, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codes", default="", help="逗号分隔代码；为空时从仓库确定性抽样")
    parser.add_argument("--per-bucket", type=int, default=20, help="主板/双创/北交所/美股各抽样股票数")
    parser.add_argument("--stride", type=int, default=5, help="走查步长")
    parser.add_argument(
        "--max-windows",
        type=int,
        default=0,
        help="单股最多走查窗口；0 = 不限（取全历史窗口）。"
             "此前默认 16 只取「最后 16 个窗口」，在 stride=5 下仅覆盖约 80 个交易日，"
             "42 只股票共享同一段行情、有效独立样本约 16，使 direction_accuracy 过拟合单一行情"
             "（2026-10-07 实测：1d 16 窗 43.18%% vs 全窗口 48.72%%，3d 由偏低转为正常）。",
    )
    parser.add_argument("--holdout-ratio", type=float, default=0.30, help="仅用于验证、不参与校正的股票比例")
    parser.add_argument(
        "--horizons",
        default="3,5,7",
        help="走查周期（逗号分隔），默认 3,5,7；传 1,3,5,7 可额外产出「次日」桶（1d）。"
             "1d 桶会写入 payload.global.1d，线上 get_correction(horizon=1) 即可读到 bias_correction_pct。",
    )
    parser.add_argument(
        "--output",
        default=str(REPO_ROOT / "data" / "kronos_horizon_calibration.json"),
        help="校正表输出路径",
    )
    parser.add_argument(
        "--dump-records",
        default="",
        help="把逐股逐窗口的原始记录写成 JSONL（含 stock_code/horizon/as_of/cutoff_index/"
             "predicted_return_pct/actual_return_pct/direction_hit/covered_86/bias_pct 等）。"
             "聚合结果无法事后归因，排查「换一批股票结论就变」这类问题必须留明细。",
    )
    parser.add_argument(
        "--min-history",
        type=int,
        default=60,
        help="单个走查窗口至少需要的历史 K 线根数。确定性引擎 60 足够；"
             "Kronos 需要长上下文（生产 lookback=400，而仓库 daily_bars 仅约 366 根），"
             "建议取 250 以上，否则早期窗口会喂出分布外输入。",
    )
    parser.add_argument(
        "--predictor",
        choices=("deterministic", "kronos"),
        default="deterministic",
        help="标定所用预测器。deterministic=确定性规则引擎（秒级，但它只是代理模型）；"
             "kronos=线上真正使用的神经模型（单窗口约 4.3s，标定直接测到消费方口径）。"
             "2026-10-07 确认：确定性引擎推出的三项参数对 Kronos 全部失真"
             "（区间放宽 1.14 vs 应为 1.02、负偏修正 0.044 vs 应为 0.129、"
             "置信度打折 0.886 vs 应为 0.981）。",
    )
    parser.add_argument("--kronos-model", default="kronos-mini", help="Kronos 模型类型")
    parser.add_argument("--kronos-lookback", type=int, default=400,
                        help="Kronos 单次预测的历史 K 线根数（与生产 kronos_lookback 一致）")
    parser.add_argument("--kronos-sample-count", type=int, default=3,
                        help="采样次数（与生产 kronos_sample_count 一致）")
    parser.add_argument("--kronos-temperature", type=float, default=0.5,
                        help="采样温度（与生产 kronos_temperature 一致）")
    parser.add_argument("--kronos-top-p", type=float, default=0.9,
                        help="top-p（与生产 kronos_top_p 一致）")
    args = parser.parse_args()

    codes = [code.strip() for code in args.codes.split(",") if code.strip()]
    if not codes:
        codes = _select_codes(args.per_bucket)
    codes = sorted(dict.fromkeys(codes), key=lambda code: hashlib.sha256(code.encode()).hexdigest())
    holdout_ratio = max(0.0, min(float(args.holdout_ratio), 0.6))
    holdout_count = int(round(len(codes) * holdout_ratio))
    if holdout_count > 0 and holdout_count >= len(codes):
        holdout_count = len(codes) - 1
    train_codes = codes[: len(codes) - holdout_count]
    holdout_codes = codes[len(codes) - holdout_count :]

    horizons = tuple(int(h) for h in str(args.horizons).split(",") if h.strip())

    predictor = None
    if args.predictor == "kronos":
        # 仓库 daily_bars 约 366 根，可用窗口数 ≈ (366 - min_history) / stride
        approx_windows = max(1, (366 - int(args.min_history)) // max(1, int(args.stride)))
        if int(args.max_windows) > 0:
            approx_windows = min(approx_windows, int(args.max_windows))
        estimate_h = len(codes) * approx_windows * 4.3 / 3600.0
        print(
            f"预计：{len(codes)} 只 × 约 {approx_windows} 窗口 × 4.3s ≈ {estimate_h:.2f} 小时",
            file=sys.stderr, flush=True,
        )
        predictor = make_kronos_predictor(
            model_type=args.kronos_model,
            lookback=args.kronos_lookback,
            sample_count=args.kronos_sample_count,
            temperature=args.kronos_temperature,
            top_p=args.kronos_top_p,
        )
    print(
        f"预测器={args.predictor}  股票={len(codes)}  周期={horizons} "
        f"stride={args.stride} min_history={args.min_history} max_windows={args.max_windows}",
        file=sys.stderr, flush=True,
    )

    records_fp = None
    if args.dump_records:
        records_path = Path(args.dump_records)
        records_path.parent.mkdir(parents=True, exist_ok=True)
        records_fp = records_path.open("w", encoding="utf-8")
        print(f"原始记录将写入 {records_path}", file=sys.stderr, flush=True)

    try:
        train_results, train_skipped = _run_backtests(
            train_codes, args.stride, args.max_windows, horizons, predictor, args.min_history, records_fp
        )
        validation_results, validation_skipped = _run_backtests(
            holdout_codes, args.stride, args.max_windows, horizons, predictor, args.min_history, records_fp
        )
    finally:
        if records_fp is not None:
            records_fp.close()
    payload = build_payload(train_results)
    validation_payload = build_payload(validation_results)
    payload["meta"]["requested"] = len(codes)
    # 标定来源必须自描述：消费方据此判断这些参数是不是在「本模型」上测出来的
    payload["meta"]["predictor"] = args.predictor
    payload["meta"]["walk_forward"] = {
        "horizons": list(horizons),
        "stride": args.stride,
        "min_history": args.min_history,
        "max_windows": args.max_windows,
    }
    if args.predictor == "kronos":
        payload["meta"]["predictor_params"] = {
            "model_type": args.kronos_model,
            "lookback": args.kronos_lookback,
            "sample_count": args.kronos_sample_count,
            "temperature": args.kronos_temperature,
            "top_p": args.kronos_top_p,
            "stride": args.stride,
            "max_windows": args.max_windows,
        }
    payload["meta"]["training_stocks"] = len(train_results)
    payload["meta"]["validation_stocks"] = len(validation_results)
    payload["meta"]["skipped"] = (train_skipped + validation_skipped)[:50]
    payload["meta"]["holdout_ratio"] = holdout_ratio

    def _direction_of(container: dict, horizon: str) -> float | None:
        metrics = (container.get("global") or {}).get(horizon)
        if not metrics or metrics.get("direction_accuracy") is None:
            return None
        return float(metrics["direction_accuracy"])

    drift: dict = {}
    for horizon in sorted(set(payload.get("global", {})) | set(validation_payload.get("global", {}))):
        train_value = _direction_of(payload, horizon)
        hold_value = _direction_of(validation_payload, horizon)
        # 留出集为空时不得把「0 − 训练值」当成漂移（会产出 −60pp 这类假值）
        drift[horizon] = (
            None if train_value is None or hold_value is None else round(hold_value - train_value, 2)
        )
    payload["meta"]["holdout"] = {
        "global": validation_payload.get("global", {}),
        "buckets": validation_payload.get("buckets", {}),
        "drift_pp": drift,
    }

    requested = max(1, len(codes))
    succeeded = len(train_results) + len(validation_results)
    coverage_ratio = succeeded / requested
    samples_total = sum(
        int((metrics or {}).get("samples") or 0) for metrics in payload.get("global", {}).values()
    )
    payload["meta"]["succeeded_stocks"] = succeeded
    payload["meta"]["coverage_ratio"] = round(coverage_ratio, 4)
    # 覆盖不足时必须判为不可用：仓库写锁争用会让大批股票被静默跳过，
    # 残缺样本（2026-10-07 实测 180 只仅 24 只成功）绝不能被当成线上标准。
    payload["meta"]["active"] = _is_payload_active(
        train_stocks=len(train_results),
        validation_stocks=len(validation_results),
        requested=len(codes),
        samples_total=samples_total,
    )
    if not payload["meta"]["active"]:
        print(
            f"警告：标定判为不可用 —— 成功 {succeeded}/{requested} 只（{coverage_ratio:.1%}，"
            f"门槛 {MIN_COVERAGE_RATIO:.0%}），留出集 {len(validation_results)} 只，样本 {samples_total}。"
            f"常见原因是 warehouse.duckdb 写锁争用（盘后刷新默认 15:35）；"
            f"可先复制快照再用 KRONOS_WAREHOUSE_PATH 指向后重跑。",
            file=sys.stderr, flush=True,
        )
    output = Path(args.output)
    _write_atomic(output, payload)

    print(json.dumps({
        "output": str(output),
        "requested": len(codes),
        "training_stocks": len(train_results),
        "validation_stocks": len(validation_results),
        "skipped": len(train_skipped) + len(validation_skipped),
        "global": payload.get("global", {}),
        "buckets": {
            bucket: metrics
            for bucket, metrics in (payload.get("buckets") or {}).items()
        },
        "contexts": len(payload.get("contexts") or {}),
        "holdout_drift_pp": payload["meta"]["holdout"]["drift_pp"],
    }, ensure_ascii=False, indent=2))
    return 0 if payload["meta"]["active"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
