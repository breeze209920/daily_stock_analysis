#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回填台账旧记录的 bar_date/regime/regime_score（阶段三第二/三步）
==============================================================

背景：intraday_eval_samples 的 bar_date/regime 列为阶段三新增，历史批次
（record_date 早于新增列）该两列为 NULL。同一评估点（code+horizon_bars+ts）
在已标注批次中存在 → 直接从已标注行拷贝，保证 regime 分层诊断覆盖全量样本。
regime_score（阶段三第三步新增）无法从已标注行拷贝（历史批次标注时未存），
改为按 bar_date 调用 MarketRegimeService.get_regime() 逐日查询回填。

用法：
  python scripts/backfill_sample_regime.py
  python scripts/backfill_sample_regime.py --db path/to/db.sqlite3
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "stock_analysis.db"

sys.path.insert(0, str(ROOT))

from src.services.quant.market_regime import MarketRegimeService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 intraday_eval_samples 旧记录 bar_date/regime")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
    args = parser.parse_args()
    if not Path(args.db).exists():
        print(f"数据库不存在: {args.db}")
        return 1

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(intraday_eval_samples)")]
    if "bar_date" not in cols or "regime" not in cols or "regime_score" not in cols:
        print("表结构缺少 bar_date/regime/regime_score 列，请先运行验证服务触发自动迁移")
        conn.close()
        return 1

    # 1) bar_date/regime：从已标注批次按 (code, horizon, ts) 映射拷贝
    labeled = cur.execute(
        "SELECT code, horizon_bars, ts, bar_date, regime FROM intraday_eval_samples "
        "WHERE bar_date IS NOT NULL AND regime IS NOT NULL"
    ).fetchall()
    lookup = {(code, horizon, ts): (bar_date, regime) for code, horizon, ts, bar_date, regime in labeled}
    unlabeled = cur.execute(
        "SELECT id, code, horizon_bars, ts FROM intraday_eval_samples WHERE bar_date IS NULL"
    ).fetchall()

    updated = 0
    for row_id, code, horizon, ts in unlabeled:
        hit = lookup.get((code, horizon, ts))
        if not hit:
            continue
        cur.execute(
            "UPDATE intraday_eval_samples SET bar_date=?, regime=? WHERE id=?",
            (hit[0], hit[1], row_id))
        updated += 1
    conn.commit()
    print(f"bar_date/regime 已回填: {updated}/{len(unlabeled)} 行（无法映射 {len(unlabeled) - updated} 行保持 NULL）")

    # 2) regime_score：按 bar_date 逐日查询 market regime 连续评分
    scored = 0
    missing_dates = [
        r[0] for r in cur.execute(
            "SELECT DISTINCT bar_date FROM intraday_eval_samples "
            "WHERE bar_date IS NOT NULL AND regime_score IS NULL").fetchall()
    ]
    if missing_dates:
        svc = MarketRegimeService()
        from datetime import date as _date

        for ds in sorted(missing_dates):
            d = _date.fromisoformat(str(ds))
            r = svc.get_regime(d)
            if r.get("fallback"):
                continue
            cur.execute(
                "UPDATE intraday_eval_samples SET regime_score=? WHERE bar_date=? AND regime_score IS NULL",
                (r.get("score"), ds))
            scored += cur.rowcount
        conn.commit()
    print(f"regime_score 已回填: {scored} 行（{len(missing_dates)} 个交易日）")
    print("bar_date 剩余 NULL:", cur.execute(
        "SELECT COUNT(*) FROM intraday_eval_samples WHERE bar_date IS NULL").fetchone()[0])
    print("regime_score 剩余 NULL:", cur.execute(
        "SELECT COUNT(*) FROM intraday_eval_samples WHERE bar_date IS NOT NULL AND regime_score IS NULL").fetchone()[0])
    print("regime 分布:", cur.execute(
        "SELECT regime, COUNT(*) FROM intraday_eval_samples GROUP BY regime").fetchall())
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
