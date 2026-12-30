# -*- coding: utf-8 -*-
"""补跑「下一交易日预测」并把结果写入留存台账。

用途：留存被清理、某天漏跑、或要立刻补一条记录时用（正常留存由预测主链路自动完成）。

用法::

    python scripts/backfill_next_day_forecast.py --codes 600048
    python scripts/backfill_next_day_forecast.py --codes 600048,600519 --force
    python scripts/backfill_next_day_forecast.py --codes 688112 --as-of 2026-12-23 --target 2026-12-24

默认**不带 --force**：只在「非交易时段 + 无盘中降级」时才会写台账（与主链路一致），
所以盘中跑只会生成预测、不留存。带 ``--force`` 时设置
``KRONOS_NEXT_DAY_LEDGER_FORCE=1``，跳过这两道守卫强制留存 —— 注意此时锚点可能是
盘中价（as_of_date / predicted_at 会如实留痕，事后可辨）。

``--as-of`` 用于显式回溯补录某天漏跑的历史预测（例如批量构建进程崩溃）。
该模式把仓库日线截断到锚点日后再回放预测，并把写入时间注入为锚点日收盘后，
以越过台账的「时间倒挂拒写」护栏；它只插入原本不存在的行，不改写任何既有留存。
``source_path`` 会标为 ``manual-backfill-<执行日>``，便于事后审计。
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _replay_historical_forecast(code: str, as_of: str, target: str) -> dict:
    """把仓库日线截断到锚点日后回放预测，避免读到未来数据。"""
    import pandas as pd

    from src.services.kronos import service as kronos_service

    original_loader = kronos_service._load_warehouse_history
    original_fresh = kronos_service._warehouse_history_is_fresh

    def _truncated_loader(stock_code: str):
        frame = original_loader(stock_code)
        if frame is None or frame.empty:
            return frame
        dates = pd.to_datetime(frame["date"], errors="coerce")
        return frame.loc[dates <= pd.Timestamp(as_of)].copy()

    def _fresh_override(frame, **_kwargs) -> bool:
        return frame is not None and not frame.empty and len(frame) >= 20

    kronos_service._load_warehouse_history = _truncated_loader
    kronos_service._warehouse_history_is_fresh = _fresh_override
    try:
        result = kronos_service.forecast_service.forecast_klines(code)
    finally:
        kronos_service._load_warehouse_history = original_loader
        kronos_service._warehouse_history_is_fresh = original_fresh

    if not result.get("success"):
        raise RuntimeError(f"回放预测失败: {result.get('error')}")
    got_as_of = str(result.get("as_of_date") or "")[:10]
    got_target = str(result.get("next_trading_date") or "")[:10]
    if got_as_of != as_of or got_target != target:
        raise RuntimeError(
            f"回放日期与请求不一致: as_of={got_as_of} target={got_target}，"
            f"期望 as_of={as_of} target={target}"
        )
    return result


def _backfill_one(code: str, as_of: str, target: str) -> None:
    """显式回溯补录一条缺失的历史预测，并回填锚点日与目标日实际四价。"""
    from src.services.kronos.next_day_ledger import (
        list_recent,
        record_forecast,
        verify_one,
    )

    rows = list_recent(code=code, days=60, limit=500) or []
    if any(str(r.get("target_date"))[:10] == target for r in rows):
        print(f"  台账已存在 target={target}，跳过补录")
        return

    # 回放期间关闭自动留存，避免写入路径绕过注入的写入时间；由下方显式补录。
    os.environ["KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE"] = "1"
    result = _replay_historical_forecast(code, as_of, target)
    os.environ.pop("KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE", None)

    summary = result.get("summary") or {}
    anchor_close = summary.get("last_close")
    if anchor_close is None:
        raise RuntimeError("回放结果缺少 last_close 锚点，拒绝补录")

    stamped_at = datetime.combine(date.fromisoformat(as_of), time(15, 30))
    inserted = record_forecast(
        stock_code=code,
        stock_name=result.get("stock_name") or summary.get("stock_name"),
        as_of_date=as_of,
        target_date=target,
        summary=summary,
        engine_tier="kronos",
        now=stamped_at,
        verify_on_record=False,
        source_path=f"manual-backfill-{date.today().isoformat()}",
    )
    print(f"  回溯补录{'成功' if inserted else '未写入'}: as_of={as_of} target={target}")
    for day in (as_of, target):
        try:
            verify_one(code, day)
        except Exception as exc:  # noqa: BLE001 - 单日回填失败不阻断补录
            print(f"  回填 {day} 实际值失败: {exc}")

    rows = list_recent(code=code, days=60, limit=500) or []
    row = next((r for r in rows if str(r.get("target_date"))[:10] == target), None)
    if row:
        print(
            "  台账核对: target=%s as_of=%s 预测(开/高/低/收)=%s/%s/%s/%s "
            "实际(开/高/低/收)=%s/%s/%s/%s 来源=%s 标记=%s"
            % (
                row.get("target_date"), row.get("as_of_date"),
                row.get("pred_open"), row.get("pred_high"),
                row.get("pred_low"), row.get("pred_close"),
                row.get("actual_open"), row.get("actual_high"),
                row.get("actual_low"), row.get("actual_close"),
                row.get("source_path"), row.get("unavailable_reason"),
            )
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="补跑次日预测并写入留存台账")
    parser.add_argument("--codes", required=True, help="股票代码，逗号分隔，如 600048,600519")
    parser.add_argument(
        "--force",
        action="store_true",
        help="盘中/降级状态也强制写入留存（锚点可能是盘中价）",
    )
    parser.add_argument("--as-of", help="显式回溯补录的锚点日 YYYY-MM-DD（历史回放）")
    parser.add_argument("--target", help="显式回溯补录的目标交易日 YYYY-MM-DD")
    args = parser.parse_args()

    if args.force:
        os.environ["KRONOS_NEXT_DAY_LEDGER_FORCE"] = "1"
        print("已开启强制留存（KRONOS_NEXT_DAY_LEDGER_FORCE=1）")
    if bool(args.as_of) != bool(args.target):
        parser.error("--as-of 与 --target 必须同时提供")
    if args.as_of and args.target and args.force:
        parser.error("回溯补录模式不使用 --force")

    from src.services.kronos.next_day_ledger import list_recent
    from src.services.kronos.service import forecast_service

    codes = [item.strip() for item in args.codes.split(",") if item.strip()]
    service = forecast_service
    for code in codes:
        print(f"\n=== {code} ===")
        if args.as_of:
            _backfill_one(code, args.as_of, args.target)
            continue
        result = service.forecast_klines(code)
        if not result.get("success"):
            print("  预测失败:", result.get("error"))
            continue
        print(
            "  预测完成: as_of=%s next=%s"
            % (result.get("as_of_date"), result.get("next_trading_date"))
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
