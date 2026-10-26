#!/usr/bin/env python
"""Run the archived full-market scan outside the API process.

The API used to start this scan in a daemon thread.  The scan uses
ThreadPoolExecutor + sklearn/joblib and can hold the GIL long enough to make
/health time out for minutes (observed 2026-10-20).  A separate process with a
lock file keeps the API responsive and prevents duplicate scans.
"""
from __future__ import annotations

import fcntl
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LOCK = ROOT / "data" / "market_scan.lock"


def main() -> int:
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("already_scanning", flush=True)
            return 0
        handle.write(str(os.getpid()))
        handle.flush()
        print(
            f"started_at={time.strftime('%F %T')} pid={os.getpid()} "
            f"workers={os.getenv('SCAN_MAX_WORKERS', '')}",
            flush=True,
        )
        from src.services.market_scan_service import run_market_scan

        result = run_market_scan(force=True)
        print(
            "done",
            "status=", result.get("status"),
            "scanned=", result.get("total_scanned"),
            "passed=", result.get("total_passed"),
            "elapsed=", result.get("elapsed_seconds"),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
