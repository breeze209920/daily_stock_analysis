#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""换手率覆盖度只读检查（可随时单独运行）。

用途：查看 data/warehouse.duckdb 里 daily_bars.turnover_rate 的缺失情况，
判断是否需要补数。全程只读，不发起任何网络请求。

用法：
  python scripts/check_turnover_coverage.py
  python scripts/check_turnover_coverage.py --recent 5
  python scripts/check_turnover_coverage.py --db data/warehouse.duckdb --json

需要补数时（有界、可断点续传）：
  python scripts/build_daily_warehouse.py --backfill-turnover --since 2026-07-01 --budget 3000
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.build_daily_warehouse import turnover_coverage  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="换手率覆盖度只读检查")
    parser.add_argument("--db", default=str(ROOT / "data" / "warehouse.duckdb"), help="数据仓路径")
    parser.add_argument("--recent", type=int, default=5, help="近 N 个交易日窗口（默认5）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args()

    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"数据仓不存在: {db_path}", file=sys.stderr)
        return 2

    import duckdb

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        cov = turnover_coverage(con, recent_days=max(1, int(args.recent)))
    finally:
        con.close()

    if args.json:
        print(json.dumps(cov, ensure_ascii=False, indent=2))
        return 0

    print(f"数据仓: {db_path}")
    print(
        f"总行数: {cov['total_rows']} / 换手率缺失: {cov['null_rows']}"
        f"（{cov['null_ratio'] * 100:.2f}%）"
    )
    print(
        f"近 {cov['recent_days']} 个交易日: 行数 {cov['recent_rows']} / 缺失 {cov['recent_null_rows']}"
        f"（{cov['recent_null_ratio'] * 100:.2f}%）"
    )
    if cov["worst_days"]:
        print("缺失最多的交易日 TOP5:")
        for item in cov["worst_days"]:
            print(f"  {item['trade_date']}: 缺失 {item['null_rows']} / 共 {item['rows']}")
    else:
        print("缺失最多的交易日 TOP5: 无缺失")
    print("是否需要补数:", "需要" if cov["needs_backfill"] else "不需要")
    if cov["needs_backfill"]:
        print(
            "补数示例: python scripts/build_daily_warehouse.py --backfill-turnover"
            " --since YYYY-MM-DD --budget 3000"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
