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
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.services.kronos.horizon_calibration import build_payload, market_bucket
from src.services.kronos.horizon_validation import backtest_horizon_history
from src.services.kronos.service import _load_warehouse_history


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


def _run_backtests(codes: list[str], stride: int, max_windows: int) -> tuple[list[dict], list[dict]]:
    results: list[dict] = []
    skipped: list[dict] = []
    for code in codes:
        frame = _load_warehouse_history(code)
        if frame is None or frame.empty:
            skipped.append({"code_hash": hashlib.sha256(code.encode()).hexdigest()[:12], "reason": "history_unavailable"})
            continue
        if "date" in frame.columns:
            frame = frame.rename(columns={"date": "timestamps"})
        result = backtest_horizon_history(
            frame,
            stock_code=code,
            stride=stride,
            max_windows=max_windows,
        )
        result["market_bucket"] = market_bucket(code)
        if result.get("success"):
            results.append(result)
        else:
            skipped.append({"code_hash": hashlib.sha256(code.encode()).hexdigest()[:12], "reason": result.get("error")})
    return results, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codes", default="", help="逗号分隔代码；为空时从仓库确定性抽样")
    parser.add_argument("--per-bucket", type=int, default=20, help="主板/双创/北交所/美股各抽样股票数")
    parser.add_argument("--stride", type=int, default=5, help="走查步长")
    parser.add_argument("--max-windows", type=int, default=16, help="单股最多走查窗口")
    parser.add_argument("--holdout-ratio", type=float, default=0.30, help="仅用于验证、不参与校正的股票比例")
    parser.add_argument(
        "--output",
        default=str(REPO_ROOT / "data" / "kronos_horizon_calibration.json"),
        help="校正表输出路径",
    )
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

    train_results, train_skipped = _run_backtests(train_codes, args.stride, args.max_windows)
    validation_results, validation_skipped = _run_backtests(holdout_codes, args.stride, args.max_windows)
    payload = build_payload(train_results)
    validation_payload = build_payload(validation_results)
    payload["meta"]["requested"] = len(codes)
    payload["meta"]["training_stocks"] = len(train_results)
    payload["meta"]["validation_stocks"] = len(validation_results)
    payload["meta"]["skipped"] = (train_skipped + validation_skipped)[:50]
    payload["meta"]["holdout_ratio"] = holdout_ratio
    payload["meta"]["holdout"] = {
        "global": validation_payload.get("global", {}),
        "buckets": validation_payload.get("buckets", {}),
        "drift_pp": {
            horizon: round(
                float((validation_payload.get("global", {}).get(horizon) or {}).get("direction_accuracy") or 0.0)
                - float((payload.get("global", {}).get(horizon) or {}).get("direction_accuracy") or 0.0),
                2,
            )
            for horizon in sorted(set(payload.get("global", {})) | set(validation_payload.get("global", {})))
        },
    }
    payload["meta"]["active"] = bool(
        train_results
        and sum(int((metrics or {}).get("samples") or 0) for metrics in payload.get("global", {}).values()) >= 300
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
