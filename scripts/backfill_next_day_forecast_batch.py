#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""批量回溯补录次日预测台账缺失行（复用单只补录逻辑，按进程并发）。

用法::

    python scripts/backfill_next_day_forecast_batch.py \
        --as-of 2026-12-23 --target 2026-12-24 --workers 4

脚本自动从股票池减去台账中 ``target_date`` 已存在的代码，只补原本不存在的行；
已存在的行不会被改写。每一行以 ``source_path=manual-backfill-<执行日>`` 留痕。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for path in (str(ROOT), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

from backfill_next_day_forecast import _backfill_one  # noqa: E402


def _worker(code: str, as_of: str, target: str) -> tuple[str, str]:
    """子进程内补录单只，返回 (code, 'ok'|'error:...')。"""
    import sqlite3
    import time

    last_exc = None
    for attempt in range(3):
        try:
            _backfill_one(code, as_of, target)
            return code, "ok"
        except sqlite3.OperationalError as exc:
            last_exc = exc
            time.sleep(0.5 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001 - 单只失败不阻断批次
            last_exc = exc
            break
    return code, f"error: {type(last_exc).__name__}: {str(last_exc)[:160]}"


def main() -> int:
    parser = argparse.ArgumentParser(description="批量回溯补录次日预测台账缺失行")
    parser.add_argument("--as-of", required=True, help="锚点日 YYYY-MM-DD")
    parser.add_argument("--target", required=True, help="目标交易日 YYYY-MM-DD")
    parser.add_argument("--workers", type=int, default=4, help="并发进程数（默认4）")
    parser.add_argument("--limit", type=int, default=0, help="本次最多补录 N 只（0=全量）")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    import build_daily_warehouse as bd
    from src.services.kronos.next_day_ledger import _connect

    pool_codes = {item["code"] for item in bd.build_a_share_pool()}
    conn = _connect()
    try:
        existing = {
            str(row[0]).strip().upper()
            for row in conn.execute("SELECT stock_code FROM next_day_forecasts WHERE target_date = ?", (args.target,))
        }
    finally:
        conn.close()

    todo = sorted(pool_codes - existing)
    if args.limit > 0:
        todo = todo[: args.limit]
    print(f"as_of={args.as_of} target={args.target} pool={len(pool_codes)} existing={len(existing)} todo={len(todo)}", flush=True)
    if not todo:
        return 0

    t0 = time.time()
    ok = 0
    failed = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(_worker, code, args.as_of, args.target): code for code in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            code, status = fut.result()
            if status == "ok":
                ok += 1
            else:
                failed.append((code, status))
            if i % 100 == 0 or i == len(todo):
                print(
                    f"progress {i}/{len(todo)} ok={ok} failed={len(failed)} elapsed={time.time() - t0:.0f}s",
                    flush=True,
                )
    print(f"done: ok={ok} failed={len(failed)} elapsed={time.time() - t0:.0f}s", flush=True)
    if failed:
        print("failed_sample: " + "; ".join(f"{c}:{s}" for c, s in failed[:20]), flush=True)
        with open(ROOT / "logs" / f"next_day_backfill_failed_{args.target}.log", "a", encoding="utf-8") as handle:
            for code, status in failed:
                handle.write(f"{code}\t{status}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
