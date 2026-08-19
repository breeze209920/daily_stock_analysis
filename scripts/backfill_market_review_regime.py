#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回填 market_review 历史报告的 market_regime 标注（阶段五）
=========================================================

market_review_analyses 的历史报告（regime 字段上线前生成）缺少市场环境标注。
本脚本按 record_date 调用 MarketRegimeService.get_regime()（截断至该日，无未来函数），
写入 payload.report.market_regime，供后续「报告推荐 vs 市场环境」一致性分析使用。

用法：
  python scripts/backfill_market_review_regime.py
  python scripts/backfill_market_review_regime.py --db path/to/db.sqlite3
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "stock_analysis.db"

sys.path.insert(0, str(ROOT))

from src.services.quant.market_regime import MarketRegimeService  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 market_review 历史报告 market_regime 标注")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
    args = parser.parse_args()
    if not Path(args.db).exists():
        print(f"数据库不存在: {args.db}")
        return 1

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, record_date, payload FROM market_review_analyses ORDER BY record_date"
    ).fetchall()
    svc = MarketRegimeService()
    updated = 0
    for row_id, rd, payload_text in rows:
        payload = json.loads(payload_text or "{}")
        report = payload.get("report") or {}
        if report.get("market_regime"):
            continue
        r = svc.get_regime(date.fromisoformat(rd))
        if r.get("fallback"):
            print(f"跳过 {rd}: regime 数据不足")
            continue
        report["market_regime"] = r
        payload["report"] = report
        cur.execute("UPDATE market_review_analyses SET payload=? WHERE id=?",
                    (json.dumps(payload, ensure_ascii=False), row_id))
        updated += 1
        print(f"回填 {rd}: {r['regime']}（score={r['score']}）")
    conn.commit()
    print(f"完成：回填 {updated} 条")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
