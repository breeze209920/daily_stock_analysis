# -*- coding: utf-8 -*-
"""治理主库膨胀：归档 ``analysis_history`` / ``pool_analysis`` 的 LLM 长文本历史。

背景（2026-12-15 审计）：``data/stock_analysis.db`` 已 3.1GB。``dbstat`` 显示真正的大头是
  - ``stock_daily``       ~1.1GB / 617 万行（行情历史，业务必需，不删）
  - ``analysis_history``  ~930MB / 1.0 万行（每行含 raw_result/context_snapshot 长文本，~90KB/行）
  - ``pool_analysis``     ~537MB / 0.55 万行（每行含 payload 长文本）
freelist 仅 0.3MB，VACUUM 几乎无收益 —— 唯一有效的收敛手段是**归档旧分析文本**。

安全设计（开市中也可安全运行）：
  1. 默认**只报告**：表大小 + 按年月的行数分布，全程只读连接，不写库；
  2. ``--export-before`` 才导出：把指定日期之前的行写成 gzip JSONL（完整字段，可回放），
     导出用只读连接，不触碰主库；
  3. ``--delete-before`` 才删除，且必须同时满足：
       - 显式给出 ``--confirm ARCHIVE_OK``；
       - 不在 A 股开市时段（09:30-11:30 / 13:00-15:00，周一至周五）；
       - 对应日期的导出文件已存在（防止未备份先删）；
       - 用独立写连接 + 事务，逐批删除（``--batch``），失败即回滚。
  4. 删除后建议低峰期人工执行 ``VACUUM`` 归还磁盘（本脚本不自动 VACUUM）。

用法：
    python scripts/archive_analysis_history.py                          # 报告（默认，只读）
    python scripts/archive_analysis_history.py --export-before 2026-06-01
    python scripts/archive_analysis_history.py --delete-before 2026-06-01 --confirm ARCHIVE_OK
"""

from __future__ import annotations

import argparse
import gzip
import json
import sqlite3
from datetime import datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO / "data" / "stock_analysis.db"
EXPORT_DIR = REPO / "data" / "archive"

# 表 -> 日期列。business-critical 的行情表不在列表内，绝不触碰。
ARCHIVABLE: Dict[str, str] = {
    "analysis_history": "created_at",
    "pool_analysis": "updated_at",
}
CONFIRM_TOKEN = "ARCHIVE_OK"

# A 股开市时段（含集合竞价缓冲），删除操作在这些窗口内被拒绝。
_MARKET_WINDOWS = ((dtime(9, 25), dtime(11, 31)), (dtime(13, 0), dtime(15, 5)))


def _connect(db: Path, readonly: bool = True) -> sqlite3.Connection:
    if readonly:
        if not db.exists():
            raise SystemExit(f"数据库不存在: {db}")
        return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    return sqlite3.connect(str(db), timeout=30)


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    return (
        con.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0]
        > 0
    )


def _iso_date(value: Any) -> str:
    return str(value)[:10] if value is not None else "(null)"


def report(db: Path) -> None:
    """只读报告：库大小、表大小 top、分析表按年月分布。"""
    if not db.exists():
        raise SystemExit(f"数据库不存在: {db}")
    size_gb = db.stat().st_size / 1024 ** 3
    print(f"数据库: {db}")
    print(f"文件大小: {size_gb:.2f} GB\n")

    con = _connect(db)
    try:
        try:
            top = con.execute(
                "SELECT name, SUM(pgsize) AS bytes FROM dbstat "
                "WHERE aggregate=1 GROUP BY name ORDER BY bytes DESC LIMIT 12"
            ).fetchall()
            print("=== 表/索引大小 Top 12 (dbstat) ===")
            for name, nbytes in top:
                print(f"  {name:42s} {nbytes / 1024 ** 2:9.1f} MB")
            free_pages = con.execute("PRAGMA freelist_count").fetchone()[0]
            page_size = con.execute("PRAGMA page_size").fetchone()[0]
            print(f"\n  freelist: {free_pages * page_size / 1024 ** 2:.1f} MB "
                  f"(VACUUM 收益有限，主要靠归档长文本)")
        except sqlite3.Error as exc:
            print(f"  dbstat 不可用（可能未编译）: {exc}")

        print("\n=== 可归档表：按年月行数 ===")
        for table, date_col in ARCHIVABLE.items():
            if not _table_exists(con, table):
                print(f"  {table}: 表不存在，跳过")
                continue
            rows = con.execute(
                f"SELECT substr({date_col}, 1, 7) AS ym, COUNT(*) "
                f"FROM {table} GROUP BY ym ORDER BY ym"
            ).fetchall()
            total = sum(n for _, n in rows)
            print(f"\n  {table} ({date_col})  共 {total:,} 行:")
            for ym, n in rows:
                print(f"    {ym}: {n:>8,}")
    finally:
        con.close()


def export_before(db: Path, before: str) -> Path:
    """导出 ``date < before`` 的行为 gzip JSONL。只读连接，不写主库。"""
    _validate_date(before)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    con = _connect(db)
    written: Dict[str, int] = {}
    try:
        for table, date_col in ARCHIVABLE.items():
            if not _table_exists(con, table):
                continue
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
            col_list = ", ".join(f'"{c}"' for c in cols)
            out = EXPORT_DIR / f"{table}_before_{before}.jsonl.gz"
            count = 0
            with gzip.open(out, "wt", encoding="utf-8") as fh:
                cur = con.execute(
                    f"SELECT {col_list} FROM {table} WHERE {date_col} < ?", (before,)
                )
                for row in cur:
                    rec = {c: _jsonable(v) for c, v in zip(cols, row, strict=True)}
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    count += 1
            written[table] = count
            print(f"导出 {table}: {count:,} 行 -> {out}")
    finally:
        con.close()
    if not written:
        print("没有可导出的表")
    return EXPORT_DIR


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _validate_date(value: str) -> None:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise SystemExit(f"日期格式必须为 YYYY-MM-DD: {value}") from exc


def _in_market_hours(now: datetime) -> bool:
    if now.weekday() >= 5:  # 周六/周日
        return False
    tod = now.time()
    return any(start <= tod <= end for start, end in _MARKET_WINDOWS)


def delete_before(db: Path, before: str, confirm: str, batch: int) -> None:
    """删除 ``date < before`` 的行（需确认 token、非开市、导出文件已存在）。"""
    _validate_date(before)
    if confirm != CONFIRM_TOKEN:
        raise SystemExit(f"删除需显式 --confirm {CONFIRM_TOKEN} 以防误操作")
    now = datetime.now()
    if _in_market_hours(now):
        raise SystemExit(
            f"当前 {now:%Y-%m-%d %H:%M} 处于 A 股开市时段，拒绝删除；请在收盘后执行"
        )
    missing: List[str] = []
    for table in ARCHIVABLE:
        exp = EXPORT_DIR / f"{table}_before_{before}.jsonl.gz"
        if not exp.exists() or exp.stat().st_size == 0:
            missing.append(str(exp))
    if missing:
        raise SystemExit("以下日期的导出文件不存在或为空，禁止未备份先删:\n  " + "\n  ".join(missing))

    con = _connect(db, readonly=False)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        for table, date_col in ARCHIVABLE.items():
            if not _table_exists(con, table):
                continue
            # 分批删除，单事务，失败即回滚
            while True:
                cur = con.execute(
                    f"DELETE FROM {table} WHERE rowid IN ("
                    f"  SELECT rowid FROM {table} WHERE {date_col} < ? LIMIT ?"
                    f")",
                    (before, batch),
                )
                con.commit()
                if cur.rowcount == 0:
                    break
                print(f"  {table}: 本批删除 {cur.rowcount} 行")
            remain = con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {date_col} < ?", (before,)
            ).fetchone()[0]
            print(f"  {table}: 删除完成，剩余 {before} 之前 {remain} 行")
    finally:
        con.close()
    print(f"\n完成。建议在低峰期对 {db} 执行 VACUUM 归还磁盘空间。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="数据库路径")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--export-before", metavar="YYYY-MM-DD", help="导出早于该日期的行为 gzip JSONL")
    mode.add_argument(
        "--delete-before", metavar="YYYY-MM-DD", help="删除早于该日期的行（需 --confirm）"
    )
    parser.add_argument("--confirm", default="", help=f"删除确认 token: {CONFIRM_TOKEN}")
    parser.add_argument("--batch", type=int, default=500, help="每批删除行数（默认 500）")
    args = parser.parse_args()

    if args.export_before:
        export_before(args.db, args.export_before)
    elif args.delete_before:
        delete_before(args.db, args.delete_before, args.confirm, args.batch)
    else:
        report(args.db)


if __name__ == "__main__":
    main()
