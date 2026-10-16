# -*- coding: utf-8 -*-
"""公共池报告预热（**独立进程**）：把"池里没有 / 已过期"的票按优先级跑深度分析。

为什么独立成进程（2026-10-17 用户诉求 ①）：
  · 线上 ``.env: MAX_WORKERS=1``，API 内那套"空场才借 worker 的预热"天花板很低 ——
    池任务一跑就占掉唯一的 worker，用户点开就得排队，所以只能挑真空期爬；
  · 把这活挪出 API 进程后：内存/CPU 交给 systemd 限住（Nice + CPUQuota + MemoryMax），
    池子能持续爬坡，而**用户点开的分析永远不会排在池任务后面**。
  · 复用与 API 完全相同的入口（``AnalysisService.analyze_stock``）与同一条写回钩子
    （``save_analysis_history`` → ``pool_analysis_cache``），产物与"用户在页面上点分析"一致。

用法：
    python scripts/pool_report_warmup.py --limit 2                 # 按优先级补 2 只
    python scripts/pool_report_warmup.py --limit 20 --sleep 1
    python scripts/pool_report_warmup.py --codes 600000,000001     # 指定代码
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _candidates(limit: int, codes: List[str], max_age_hours: float) -> List[str]:
    """候选：显式代码按给定顺序；否则走与 API 同一条优先级（最近点开过 → 榜单 → 选股 → 自选 → 台账）。"""
    from src.services import pool_analysis_cache as pool
    from src.storage import DatabaseManager

    universe = [c.strip().upper() for c in codes if c and c.strip()]
    if not universe:
        universe = pool.warmup_priority_codes()
    if not universe:
        print("[pool-ext] 候选池为空（台账不可用？）")
        return []
    stale = DatabaseManager.get_global_instance().pool_analysis_stale_codes(universe, max_age_hours)
    return stale[: max(1, int(limit))]


def _analyze_one(code: str, *, query_source: str) -> bool:
    """跑一只票的深度分析（与 API 队列里那一步同一个入口）。"""
    from src.services.analysis_service import AnalysisService

    service = AnalysisService()
    result = service.analyze_stock(
        stock_code=code,
        report_type="detailed",
        force_refresh=True,
        query_id=f"pool-ext-{code}-{int(time.time())}",
        trace_id=f"pool-ext-{code}",
        send_notification=False,
        analysis_phase="auto",
        query_source=query_source,
    )
    return bool(result)


def main() -> int:
    ap = argparse.ArgumentParser(description="公共池报告预热（独立进程）")
    ap.add_argument("--limit", type=int, default=2, help="本轮最多跑几只")
    ap.add_argument("--sleep", type=float, default=1.0, help="每只之间歇多久（秒）")
    ap.add_argument("--codes", type=str, default="", help="显式代码，逗号分隔")
    ap.add_argument(
        "--max-age-hours",
        type=float,
        default=float(os.getenv("POOL_ANALYSIS_MAX_AGE_HOURS", "12") or 12),
        help="池里报告超过多久算过期、需要重跑",
    )
    ap.add_argument("--query-source", type=str, default="pool_warmup_ext")
    args = ap.parse_args()

    from src.services import pool_analysis_cache as pool

    codes = _candidates(args.limit, [c for c in args.codes.split(",") if c], args.max_age_hours)
    if not codes:
        print("[pool-ext] 无需预热（候选都还新鲜）")
        return 0

    print(f"[pool-ext] 开始：{len(codes)} 只 {codes}", flush=True)
    ok = failed = missing = 0
    started = time.time()
    for idx, code in enumerate(codes, 1):
        t0 = time.time()
        try:
            done = _analyze_one(code, query_source=args.query_source)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整批
            done = False
            print(f"  [warn] {code}: {exc}", flush=True)
        # 写回钩子在 save_analysis_history 里：这里只做**验证**，静默失败要能被看见
        written = pool.get_pool_report(code) is not None
        if done and written:
            ok += 1
        else:
            failed += 1
            if done and not written:
                missing += 1
        print(
            f"[pool-ext] {idx}/{len(codes)} {code} analyzed={done} pooled={written} "
            f"{time.time() - t0:.0f}s",
            flush=True,
        )
        if idx < len(codes):
            time.sleep(max(0.0, args.sleep))

    summary: Dict[str, Any] = {
        "total": len(codes),
        "ok": ok,
        "failed": failed,
        "pooled_missing": missing,
        "elapsed_s": round(time.time() - started, 1),
    }
    print(f"[pool-ext] 完成：{summary}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
