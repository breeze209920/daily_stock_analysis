# -*- coding: utf-8 -*-
"""公共池预热爬坡报告（2026-10-17 用户诉求 ①：看曲线，再决定要不要加量）。

把散在两处的证据拼成一条曲线：
  · `logs/pool_report_warmup.log`  —— 独立进程每一跳跑了几只、成没成、耗时多久；
  · `pool_analysis` 表             —— 池子规模随时间怎么长（按小时桶 + 近 N 小时斜率）。

用法：
    python scripts/pool_warmup_report.py                 # 默认看最近 24 小时
    python scripts/pool_warmup_report.py --hours 6
    python scripts/pool_warmup_report.py --json          # 给自动化用
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

LOG_PATH = REPO / "logs" / "pool_report_warmup.log"
SUMMARY_RE = re.compile(r"\[pool-ext\] 完成：(\{.*\})")


def _log_runs(limit: int = 40) -> List[Dict[str, Any]]:
    """独立进程每一跳的收尾行 → 结构化记录。"""
    if not LOG_PATH.exists():
        return []
    runs: List[Dict[str, Any]] = []
    for line in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        match = SUMMARY_RE.search(line)
        if not match:
            continue
        try:
            payload = json.loads(match.group(1).replace("'", '"'))
        except Exception:  # noqa: BLE001
            continue
        runs.append(payload)
    return runs[-limit:]


def _ramp(db_path: str, hours: int) -> Dict[str, Any]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        total = conn.execute("select count(*) from pool_analysis").fetchone()[0]
        since = (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        # 近 1 小时速率才是"当前爬坡能力"：整个窗口里往往含着一次历史回填（几百只），
        # 直接按窗口平均会把回填也算成速度（实测会把 8 只/小时说成 87 只/小时）。
        recent_since = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        recent = conn.execute(
            "select count(*) from pool_analysis where generated_at >= ?", (recent_since,)
        ).fetchone()[0]
        grew = conn.execute(
            "select count(*) from pool_analysis where generated_at >= ?", (since,)
        ).fetchone()[0]
        newest = conn.execute("select max(generated_at) from pool_analysis").fetchone()[0]
        buckets = conn.execute(
            "select substr(generated_at,1,13) h, count(*) from pool_analysis "
            "where generated_at >= ? group by h order by h",
            (since,),
        ).fetchall()
    finally:
        conn.close()
    return {
        "total": int(total),
        "grew_in_window": int(grew),
        "hours": hours,
        "grew_last_hour": int(recent),
        "per_hour": round(grew / hours, 1) if hours else None,
        "per_day_projection": round(grew / hours * 24, 1) if hours else None,
        "newest_at": newest,
        "buckets": [(str(h), int(c)) for h, c in buckets],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="公共池预热爬坡报告")
    ap.add_argument("--hours", type=int, default=24, help="观察窗口（小时）")
    ap.add_argument("--json", action="store_true", help="输出 JSON（自动化用）")
    args = ap.parse_args()

    db_path = os.getenv("DATABASE_PATH", str(REPO / "data" / "stock_analysis.db"))
    runs = _log_runs()
    ramp = _ramp(db_path, args.hours)

    if args.json:
        print(json.dumps({"runs": runs, "ramp": ramp}, ensure_ascii=False, indent=2))
        return 0

    print(f"=== 独立预热每一跳（最近 {len(runs)} 跳）===")
    for run in runs[-10:]:
        print(
            f"  ok={run.get('ok')} failed={run.get('failed')} "
            f"planned={run.get('planned', run.get('total'))} "
            f"elapsed={run.get('elapsed_s')}s avg_task={run.get('avg_task_s')}s "
            f"pooled_missing={run.get('pooled_missing')}"
        )
    if runs:
        oks = [r.get("ok", 0) or 0 for r in runs]
        elapsed = [r.get("elapsed_s", 0) or 0 for r in runs]
        print(f"  合计：{sum(oks)} 只成功 / {len(runs)} 跳，平均每跳 {sum(elapsed)/len(elapsed):.0f}s")

    print(f"=== 池规模（最近 {args.hours} 小时）===")
    print(f"  当前 total={ramp['total']}")
    print(f"  近 1 小时新增 {ramp['grew_last_hour']} 只 → 当前爬坡约 {ramp['grew_last_hour']} 只/小时")
    print(f"  窗口内新增 {ramp['grew_in_window']} → 窗口均值 {ramp['per_hour']} 只/小时"
          f"（含历史回填的窗口会把均值抬高，看曲线别看这个数）")
    for stamp, count in ramp["buckets"][-12:]:
        print(f"    {stamp}:00  {count:>4}  {'#' * min(count, 40)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
