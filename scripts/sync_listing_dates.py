#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实上市日 / 仓库交易日日历同步（市场统计豁免口径的锚点）
=========================================================

市场统计的涨跌停判定需要「新股上市后前 N 个交易日不设涨跌幅」的豁免，而豁免窗口
必须相对**真实上市日**，不能相对「该股在仓库里的第几根 K 线」——仓库覆盖起点
（当前为 2025-04-01）之前上市的老股只有几根 K 线，按后者会被误豁免，导致仓库
起点那几天的涨跌停家数被低估。

本脚本在 warehouse.duckdb 里维护两张辅助表（幂等，可重复执行）：
- market_calendar(ordinal, trade_date)：由 daily_bars 的 DISTINCT trade_date 生成，
  仓库里任何股票有行情的日期即交易日，ordinal 从 1 开始；
- stock_listing_dates(code, listing_date, listing_ordinal, source, updated_at)：
  真实上市日（akshare 交易所全量名录，与 scripts/build_daily_warehouse.py 同源）
  及其在 market_calendar 里的序号（上市日不是交易日时取其后第一个交易日；
  早于仓库起点时取足够小的哨兵值，保证永远不落入豁免窗口）。

akshare 不可用 / 名录为空时**不清空既有数据**（保留旧值 + warning），
因为「上市日未知」在统计侧按「不豁免」处理，清空会让所有新股被计成涨跌停。

用法：
  python scripts/sync_listing_dates.py
  python scripts/sync_listing_dates.py --warehouse data/warehouse.duckdb
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("sync_listing_dates")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.market_stats_alignment import (  # noqa: E402
    DEFAULT_WAREHOUSE_PATH,
    sync_listing_dates,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="同步真实上市日与仓库交易日日历")
    parser.add_argument(
        "--warehouse",
        default=str(DEFAULT_WAREHOUSE_PATH),
        help="warehouse.duckdb 路径（默认 data/warehouse.duckdb）",
    )
    args = parser.parse_args()

    result = sync_listing_dates(Path(args.warehouse))
    logger.info(
        "日历 %d 个交易日、上市日 %d 条（新增/更新 %d 条）%s",
        result["calendar_days"],
        result["listing_rows"],
        result["changed"],
        "" if result["listings_ok"] else "；交易所名录不可用，已保留既有上市日数据",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
