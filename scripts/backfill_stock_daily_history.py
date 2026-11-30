#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回填 SQLite stock_daily 历史日线（中控台 K 线首屏数据源）
=====================================================

背景：K 线接口 fast 首屏直接读本地 SQLite ``stock_daily``（见
``api/v1/endpoints/kline.py::_load_local_daily_bars``），本地历史有多长，日/周/月线
就显示多长（周/月线由日线重采样）。本脚本从上游多数据源补全历史。

复用现有模块，不新增数据链路：
- 拉取：``data_provider.base.DataFetcherManager.get_daily_data``（多源 fallback，bulk_mode）
- 写入：``src.storage.DatabaseManager.save_daily_data``（按 (code, date) UPSERT）

用法：
  python scripts/backfill_stock_daily_history.py --limit 3          # 小批量试跑
  python scripts/backfill_stock_daily_history.py --days 1825        # 全量回填 5 年
  python scripts/backfill_stock_daily_history.py --codes 600519,000858 --force
  python scripts/backfill_stock_daily_history.py --status           # 查看覆盖情况

断点续传：默认跳过最早日期已覆盖目标起始日（宽限 45 天）的股票；失败名单写入
``data/backfill_stock_daily_failures.json``，重跑会自动只补这些失败项。
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("backfill_stock_daily")

DB_PATH = ROOT / "data" / "stock_analysis.db"
FAILURES_PATH = ROOT / "data" / "backfill_stock_daily_failures.json"
# 覆盖判定宽限：新股/长期停牌股的最早交易日天然晚于目标起始日，避免每轮重复拉取
COVERAGE_GRACE_DAYS = 45


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(str(DB_PATH), timeout=30.0)


def _load_pool() -> list[str]:
    with _connect() as con:
        rows = con.execute(
            "SELECT DISTINCT code FROM stock_daily WHERE code IS NOT NULL ORDER BY code"
        ).fetchall()
    return [r[0] for r in rows]


def _load_coverage() -> dict[str, str]:
    with _connect() as con:
        rows = con.execute(
            "SELECT code, MIN(date) FROM stock_daily GROUP BY code"
        ).fetchall()
    return {r[0]: str(r[1]) for r in rows}


def _print_status() -> None:
    with _connect() as con:
        total, codes, min_date, max_date = con.execute(
            "SELECT COUNT(*), COUNT(DISTINCT code), MIN(date), MAX(date) FROM stock_daily"
        ).fetchone()
    print(f"总行数={total} 股票数={codes} 日期范围={min_date} ~ {max_date}")


def _load_failures() -> list[str]:
    if not FAILURES_PATH.is_file():
        return []
    try:
        data = json.loads(FAILURES_PATH.read_text(encoding="utf-8"))
        return [str(c) for c in data.get("codes", [])]
    except (OSError, ValueError):
        return []


def _save_failures(codes: list[str]) -> None:
    FAILURES_PATH.write_text(
        json.dumps({"updated_at": datetime.now().isoformat(), "codes": codes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="回填 SQLite stock_daily 历史日线")
    parser.add_argument("--days", type=int, default=1825, help="回填自然日深度，默认 1825（5 年）")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 只（试跑用）")
    parser.add_argument("--codes", type=str, default="", help="指定股票代码，逗号分隔")
    parser.add_argument("--workers", type=int, default=3, help="并发拉取线程数，默认 3")
    parser.add_argument("--sleep", type=float, default=0.2, help="每次拉取后的间隔秒数，防限流")
    parser.add_argument("--force", action="store_true", help="忽略覆盖判定，全部重拉")
    parser.add_argument("--status", action="store_true", help="只查看当前覆盖情况")
    args = parser.parse_args()

    if args.status:
        _print_status()
        return 0
    if not DB_PATH.is_file():
        logger.error("数据库不存在: %s", DB_PATH)
        return 1

    end_date = datetime.now().strftime("%Y-%m-%d")
    start_date = (datetime.now() - timedelta(days=args.days)).strftime("%Y-%m-%d")
    covered_before = (datetime.now() - timedelta(days=args.days - COVERAGE_GRACE_DAYS)).strftime("%Y-%m-%d")

    coverage = _load_coverage()
    if args.codes:
        # 命令行传入的纯数字代码统一补足 6 位（避免 000858 被 shell 解析成 858）
        targets = [
            c.strip().zfill(6) if c.strip().isdigit() else c.strip()
            for c in args.codes.split(",") if c.strip()
        ]
    else:
        pool = _load_pool()
        if args.force:
            targets = pool
        else:
            failed = set(_load_failures())
            targets = [
                code for code in pool
                if code in failed or coverage.get(code, "9999") > covered_before
            ]
    if args.limit:
        targets = targets[: args.limit]

    logger.info(
        "回填范围 %s ~ %s，待处理 %d 只（workers=%d, force=%s）",
        start_date, end_date, len(targets), args.workers, args.force,
    )
    if not targets:
        print("所有股票历史覆盖已满足要求，无需回填。")
        return 0

    from data_provider.base import DataFetcherManager
    from src.storage import DatabaseManager

    db = DatabaseManager.get_instance()
    thread_local = threading.local()
    stats = {"done": 0, "ok": 0, "rows": 0}
    failed_codes: list[str] = []
    lock = threading.Lock()
    started = time.time()

    def fetch_one(code: str):
        if not hasattr(thread_local, "manager"):
            thread_local.manager = DataFetcherManager()
        manager = thread_local.manager
        try:
            result = manager.get_daily_data(
                code, start_date=start_date, end_date=end_date, bulk_mode=True,
            )
            df, source = result if isinstance(result, tuple) else (result, "unknown")
            if df is None or df.empty:
                return code, None, source or "unknown"
            return code, df, source or "unknown"
        except Exception as exc:  # noqa: BLE001 - 单股失败不阻断整批
            logger.warning("拉取失败 %s: %s", code, exc)
            return code, None, "error"
        finally:
            time.sleep(args.sleep)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch_one, code): code for code in targets}
        for future in as_completed(futures):
            code = futures[future]
            try:
                _, df, source = future.result()
            except Exception as exc:  # noqa: BLE001
                logger.warning("任务异常 %s: %s", code, exc)
                df, source = None, "error"

            # 写库固定在主线程，避免 SQLite 多线程写放大锁冲突
            if df is None or df.empty:
                with lock:
                    failed_codes.append(code)
            else:
                try:
                    inserted = db.save_daily_data(df, code, data_source=str(source))
                    with lock:
                        stats["ok"] += 1
                        stats["rows"] += int(len(df))
                    logger.info(
                        "[%d/%d] %s 来源=%s 行数=%d 新增=%d",
                        stats["done"] + 1, len(targets), code, source, len(df), inserted,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("写库失败 %s: %s", code, exc)
                    with lock:
                        failed_codes.append(code)

            with lock:
                stats["done"] += 1
                if stats["done"] % 50 == 0:
                    elapsed = time.time() - started
                    logger.info(
                        "进度 %d/%d（成功 %d，失败 %d，累计行数 %d，耗时 %.0fs）",
                        stats["done"], len(targets), stats["ok"],
                        len(failed_codes), stats["rows"], elapsed,
                    )

    _save_failures(failed_codes)
    elapsed = time.time() - started
    print(
        f"完成：处理 {stats['done']} 只，成功 {stats['ok']}，失败 {len(failed_codes)}，"
        f"累计拉取 {stats['rows']} 行，耗时 {elapsed:.0f}s。失败名单：{FAILURES_PATH}"
    )
    _print_status()
    return 0


if __name__ == "__main__":
    sys.exit(main())
