#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""定向补齐仓库指定交易日缺失的个股日线。

常规 ``--incremental`` 按「最新交易日是否新鲜」筛选待办，无法修补中间交易日的
空洞（例如 max_date 已是最新日、但 12-23 / 12-24 缺 bar 的标的会被直接跳过）。
本脚本复用 ``build_daily_warehouse`` 的幂等 upsert，只处理缺口标的。

必须禁用 ``WarehouseFetcher``：它以最高优先级从本地仓库读数据，若仓库本身缺某几日，
取数会直接返回仓库里已有的日期，形成自循环而永远补不上空洞。取数优先走腾讯日线
（约 0.6s/只，口径与仓库一致），失败时回退新浪财经。

用法::

    python scripts/backfill_warehouse_missing_dates.py \
        --dates 2026-12-22,2026-12-23,2026-12-24,2026-12-25
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

# 禁用本地仓库源与已确认结构性不可用的源，避免自循环与逐个超时
os.environ["DISABLED_FETCHERS"] = ",".join(
    ["WarehouseFetcher", "EfinanceFetcher", "PytdxFetcher", "BaostockFetcher", "YfinanceFetcher", "TencentFetcher"]
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for path in (str(ROOT), str(SCRIPTS_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import build_daily_warehouse as bd  # noqa: E402
from data_provider.akshare_fetcher import AkshareFetcher  # noqa: E402

_TX_COL_MAP = {
    "日期": "date",
    "开盘": "open",
    "收盘": "close",
    "最高": "high",
    "最低": "low",
    "成交量": "volume",
    "成交额": "amount",
    "涨跌幅": "pct_chg",
}


def make_fetcher(days: int):
    """构造取数闭包：腾讯日线优先，异常时回退新浪财经。"""
    tx_fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
    start = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    end = date.today().strftime("%Y%m%d")

    def _fetch(code: str):
        try:
            df = tx_fetcher._fetch_stock_data_tx(code, start, end)
            if df is not None and not df.empty:
                return df.rename(columns=_TX_COL_MAP), None
        except Exception as exc:  # noqa: BLE001 - 单只回退新浪
            tx_error = str(exc)[:120]
        else:
            tx_error = "empty"
        return bd._fetch_daily_frame(code, days, None)

    return _fetch


def main() -> int:
    parser = argparse.ArgumentParser(description="按指定交易日补齐仓库缺失个股日线")
    parser.add_argument("--dates", required=True, help="交易日列表，逗号分隔，如 2026-12-23,2026-12-24")
    parser.add_argument("--days", type=int, default=15, help="每只股票拉取的自然日窗口（默认15）")
    parser.add_argument("--workers", type=int, default=12, help="取数并发线程数（默认12）")
    parser.add_argument("--shard-gap", type=float, default=0.01, help="每只任务提交间隔秒（默认0.01）")
    parser.add_argument("--chunk", type=int, default=300, help="每批取数落库的标的数（默认300）")
    parser.add_argument("--limit", type=int, default=0, help="仅处理前 N 只缺口标的（测试用，0=全量）")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    dates = [item.strip() for item in args.dates.split(",") if item.strip()]
    if not dates:
        print("dates is empty")
        return 2

    pool = bd.build_a_share_pool()
    pool_codes = {item["code"] for item in pool}
    con = bd._duck_conn()
    try:
        missing_by_date = {}
        for day in dates:
            have = {row[0] for row in con.execute("SELECT code FROM daily_bars WHERE trade_date = ?", (day,)).fetchall()}
            missing_by_date[day] = sorted(pool_codes - have)
            print(f"missing {day}: {len(missing_by_date[day])} / {len(pool_codes)}", flush=True)
    finally:
        con.close()

    todo = sorted(set().union(*(set(codes) for codes in missing_by_date.values())))
    if args.limit > 0:
        todo = todo[: args.limit]
    print(f"target codes union: {len(todo)}", flush=True)
    if not todo:
        return 0

    fetch_one = make_fetcher(args.days)
    t0 = time.time()
    ok = 0
    failed_codes = []
    for base in range(0, len(todo), args.chunk):
        chunk = todo[base : base + args.chunk]
        fetched = []
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futures = {}
            for code in chunk:
                futures[ex.submit(fetch_one, code)] = code
                time.sleep(args.shard_gap)
            for fut in as_completed(futures):
                code = futures[fut]
                df, error = fut.result()
                if error or df is None or df.empty:
                    failed_codes.append(code)
                else:
                    fetched.append((code, df))
        written, bars, write_failed = bd._flush_daily_frames(fetched)
        ok += len(written)
        failed_codes.extend(write_failed)
        print(
            f"chunk {base + len(chunk)}/{len(todo)}: fetched={len(fetched)} "
            f"written={len(written)} bars={bars} failed={len(failed_codes)} "
            f"elapsed={time.time() - t0:.0f}s",
            flush=True,
        )

    con = bd._duck_conn()
    try:
        for day in dates:
            n = con.execute("SELECT COUNT(*) FROM daily_bars WHERE trade_date = ?", (day,)).fetchone()[0]
            print(f"final {day}: {n}", flush=True)
    finally:
        con.close()
    print(f"done: written={ok} failed={len(failed_codes)} elapsed={time.time() - t0:.0f}s", flush=True)
    if failed_codes:
        print("failed_codes: " + ",".join(sorted(failed_codes)[:100]), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
