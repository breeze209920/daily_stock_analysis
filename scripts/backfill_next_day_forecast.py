# -*- coding: utf-8 -*-
"""补跑「下一交易日预测」并把结果写入留存台账。

用途：留存被清理、某天漏跑、或要立刻补一条记录时用（正常留存由预测主链路自动完成）。

用法::

    python scripts/backfill_next_day_forecast.py --codes 600048
    python scripts/backfill_next_day_forecast.py --codes 600048,600519 --force

默认**不带 --force**：只在「非交易时段 + 无盘中降级」时才会写台账（与主链路一致），
所以盘中跑只会生成预测、不留存。带 ``--force`` 时设置
``KRONOS_NEXT_DAY_LEDGER_FORCE=1``，跳过这两道守卫强制留存 —— 注意此时锚点可能是
盘中价（as_of_date / predicted_at 会如实留痕，事后可辨）。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="补跑次日预测并写入留存台账")
    parser.add_argument("--codes", required=True, help="股票代码，逗号分隔，如 600048,600519")
    parser.add_argument(
        "--force",
        action="store_true",
        help="盘中/降级状态也强制写入留存（锚点可能是盘中价）",
    )
    args = parser.parse_args()

    if args.force:
        os.environ["KRONOS_NEXT_DAY_LEDGER_FORCE"] = "1"
        print("已开启强制留存（KRONOS_NEXT_DAY_LEDGER_FORCE=1）")

    from src.services.kronos.next_day_ledger import list_recent
    from src.services.kronos.service import KronosService

    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    service = KronosService()
    for code in codes:
        print(f"\n=== {code} ===")
        result = service.forecast_klines(code)
        if not result.get("success"):
            print("  预测失败:", result.get("error"))
            continue
        summary = result.get("summary") or {}
        print(
            "  预测完成: as_of=%s next=%s 锚点=%s 预测收=%s"
            % (
                result.get("as_of_date"),
                result.get("next_trading_date"),
                (summary.get("next_day_prediction") or {}).get("anchor_close"),
                (summary.get("next_day_prediction") or {}).get("close"),
            )
        )
        rows = list_recent(code=code, days=7, limit=10) or []
        if not rows:
            print("  台账: 本次没有写入留存（非强制模式下盘中不留存）")
            continue
        row = rows[0]
        print(
            "  台账已写入: target=%s as_of=%s 预测(开/高/低/收)=%s/%s/%s/%s predicted_at=%s"
            % (
                row.get("target_date"),
                row.get("as_of_date"),
                row.get("pred_open"),
                row.get("pred_high"),
                row.get("pred_low"),
                row.get("pred_close"),
                row.get("predicted_at"),
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
