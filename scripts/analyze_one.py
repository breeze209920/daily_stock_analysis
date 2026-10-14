# -*- coding: utf-8 -*-
"""单只个股全量分析（独立进程入口）。

用途：公共池的「过期 → 后台全量分析 → 写回池」由**独立进程**执行，不占用 API 进程算力。
调用方（stock_pool_refresher / systemd-run）示例：

    systemd-run --scope -p CPUQuota=40% nice -n 19 \
        /root/daily_stock_analysis/.venv/bin/python scripts/analyze_one.py --code 600519 --write-pool

参数：
    --code        股票代码（必填）
    --write-pool  分析完成后把结果写回公共池（默认只打印 JSON，便于先观察）
    --json        以 JSON 输出（默认人类可读摘要）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def run_analysis(code: str) -> Dict[str, Any]:
    """跑一次单只全量分析，返回可写池的精简结果（失败返回 {}）。"""
    from src.core.pipeline import StockAnalysisPipeline
    from src.enums import ReportType

    pipeline = StockAnalysisPipeline()
    result = pipeline.analyze_stock(
        code,
        ReportType.SIMPLE,
        f"pool-analyze-{code}",
        force_refresh=True,
    )
    report = getattr(result, "report", None)
    summary = getattr(report, "summary", None)
    meta = getattr(report, "meta", None)
    payload: Dict[str, Any] = {}
    for key in ("current_price", "change_percent", "trend_prediction", "operation_advice"):
        value = getattr(summary, key, None)
        if value is not None:
            payload[key] = value
    return {
        "code": getattr(meta, "stock_code", None) or code,
        "name": getattr(meta, "stock_name", None),
        "data_ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "payload": payload,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="单只个股全量分析（独立进程）")
    ap.add_argument("--code", required=True)
    ap.add_argument("--write-pool", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    code = str(args.code).strip().upper()
    if not code:
        print("[analyze_one] 缺少 --code")
        return 2
    try:
        outcome = run_analysis(code)
    except Exception as exc:  # noqa: BLE001 - 独立进程失败只回报，不影响 API
        print(f"[analyze_one] 分析失败 {code}: {exc}", file=sys.stderr)
        return 1

    if args.write_pool:
        try:
            from src.services import stock_pool

            stock_pool.upsert_stock(
                outcome["code"],
                name=outcome.get("name"),
                payload=outcome.get("payload") or None,
                data_ts=outcome.get("data_ts"),
                analysis_status="idle",
                source="pool_analyze",
                db_path=os.getenv("DATABASE_PATH", "./data/stock_analysis.db"),
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[analyze_one] 写池失败 {code}: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(outcome, ensure_ascii=False))
    else:
        print(f"[analyze_one] {outcome['code']} {outcome.get('name') or ''} → {outcome.get('payload')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
