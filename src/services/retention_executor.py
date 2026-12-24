"""数据保留归档执行器（P1-6 真实执行，先归档后删除）。

设计护栏
────────
1. 保留期下限保护：``retention_days`` 不得小于 ``MIN_RETENTION_DAYS``（7 天），
   防止误传 0 清空整表；
2. 默认 dry-run：只读统计影响面，不写库、不建归档文件；
3. 真实执行需同时满足 ``apply=True`` 且 ``confirm == APPLY_CONFIRM_TOKEN``；
4. **先归档、校验、后删除**：每张表先把过期行分批导出到独立归档 SQLite 库并提交，
   校验归档行数覆盖待删目标后，才按 ``batch_size`` 分批独立事务 DELETE；
   归档或校验任一步失败 → 该表拒绝删除（fail-safe 宁可多留、绝不丢数据）；
5. 每批 DELETE 独立提交，控制单事务体量，避免长时间持有写锁；
   不执行 VACUUM（避免锁库与磁盘抖动），由运维在离线窗口自行处理；
6. 提醒 JSONL 轮转直接复用 ``src.services.trading_monitor.journal`` 既有实现，
   不新增平行实现，默认 ``max_lines=0`` 不触发。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

from src.db.sqlite_connect import connect_sqlite

logger = logging.getLogger(__name__)

MIN_RETENTION_DAYS = 7
APPLY_CONFIRM_TOKEN = "APPLY_RETENTION"
DEFAULT_RETENTION_DAYS = 90

# 与 src/storage.py::cleanup_old_data 及 storage_retention_audit 保持一致的口径。
RETENTION_TABLES: Tuple[Tuple[str, str], ...] = (
    ("analysis_history", "created_at"),
    ("intelligence_items", "fetched_at"),
    ("llm_usage", "called_at"),
)


def _cutoff_sql(retention_days: int) -> str:
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(
            f"retention_days 不得小于 {MIN_RETENTION_DAYS}（收到 {retention_days}），拒绝执行"
        )
    return f"datetime('now', 'localtime', '-{int(retention_days)} days')"


def _default_db_path() -> Path:
    import os

    p = Path(os.getenv("DATABASE_PATH", "./data/stock_analysis.db"))
    return p if p.is_absolute() else Path.cwd() / p


def _default_archive_root() -> Path:
    return Path.cwd() / "data" / "archive" / "retention"


def _open_ro(path: Path):
    return connect_sqlite(
        path,
        timeout=5.0,
        readonly=True,
        pragmas=("PRAGMA busy_timeout=5000",),
    )


def _open_rw(path: Path):
    return connect_sqlite(
        path,
        timeout=15.0,
        pragmas=("PRAGMA busy_timeout=15000",),
        ensure_parent=True,
    )


def plan_retention(
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    db_path: Optional[Path] = None,
    tables: Sequence[Tuple[str, str]] = RETENTION_TABLES,
) -> Dict[str, Any]:
    """只读生成保留计划（绝不写库）。"""
    cutoff = _cutoff_sql(retention_days)
    target = Path(db_path) if db_path is not None else _default_db_path()
    plan: Dict[str, Any] = {
        "dry_run": True,
        "db_path": str(target),
        "retention_days": retention_days,
        "cutoff": cutoff,
        "status": "ok",
        "tables": [],
        "total_expired_rows": 0,
    }
    if not target.is_file():
        plan["status"] = "db_not_found"
        return plan
    conn = _open_ro(target)
    try:
        for table, col in tables:
            try:
                n = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col} < {cutoff}"
                ).fetchone()[0]
                plan["tables"].append(
                    {"table": table, "time_col": col, "expired_rows": int(n), "status": "ok"}
                )
                plan["total_expired_rows"] += int(n)
            except Exception as exc:  # noqa: BLE001 - 缺表等逐表降级
                plan["tables"].append(
                    {"table": table, "time_col": col, "expired_rows": 0, "status": f"skipped: {type(exc).__name__}"}
                )
    finally:
        conn.close()
    return plan


def _archive_expired_rows(
    src_path: Path,
    archive_path: Path,
    table: str,
    col: str,
    cutoff: str,
    *,
    batch_size: int,
) -> int:
    """把单表过期行分批写入独立归档库并提交，返回归档写入行数。

    校验：归档库中该表行数必须 >= 源库当前过期行数，否则抛异常拒绝后续删除。
    """
    ro = _open_ro(src_path)
    try:
        ddl_row = ro.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not ddl_row or not ddl_row[0]:
            raise RuntimeError(f"表 {table} 不存在或无建表 DDL")
        ddl = ddl_row[0]
        # 读取源列名顺序
        cur = ro.execute(f"SELECT * FROM {table} WHERE {col} < {cutoff} LIMIT 0")
        col_names = [d[0] for d in cur.description or []]
        if not col_names:
            raise RuntimeError(f"表 {table} 未读取到列定义")
        placeholders = ",".join("?" for _ in col_names)
        quoted_cols = ",".join(f'"{c}"' for c in col_names)
        insert_sql = f'INSERT INTO "{table}" ({quoted_cols}) VALUES ({placeholders})'

        aw = _open_rw(archive_path)
        try:
            aw.execute(ddl)
            aw.commit()
            total = 0
            last_rowid = None
            # 按 rowid 游标分页读取，避免 OFFSET 在大表上退化与重复扫描
            while True:
                if last_rowid is None:
                    rows = ro.execute(
                        f"SELECT rowid, * FROM {table} WHERE {col} < {cutoff} ORDER BY rowid LIMIT ?",
                        (batch_size,),
                    ).fetchall()
                else:
                    rows = ro.execute(
                        f"SELECT rowid, * FROM {table} WHERE {col} < {cutoff} AND rowid > ? ORDER BY rowid LIMIT ?",
                        (last_rowid, batch_size),
                    ).fetchall()
                if not rows:
                    break
                last_rowid = rows[-1][0]
                payload = [tuple(r[1:]) for r in rows]
                aw.executemany(insert_sql, payload)
                aw.commit()
                total += len(payload)

            archived_count = aw.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            expected = ro.execute(
                f"SELECT COUNT(*) FROM {table} WHERE {col} < {cutoff}"
            ).fetchone()[0]
            if archived_count < expected or archived_count < total:
                raise RuntimeError(
                    f"归档校验失败：archive={archived_count} < expected={expected}"
                )
            return int(archived_count)
        finally:
            aw.close()
    finally:
        ro.close()


def _delete_expired_rows(
    db_path: Path,
    table: str,
    col: str,
    cutoff: str,
    *,
    batch_size: int,
) -> int:
    """分批独立事务删除已归档的过期行，返回实际删除行数。"""
    conn = _open_rw(db_path)
    deleted = 0
    try:
        while True:
            cur = conn.execute(
                f"DELETE FROM {table} WHERE rowid IN ("
                f"SELECT rowid FROM {table} WHERE {col} < {cutoff} LIMIT ?)",
                (batch_size,),
            )
            n = cur.rowcount if cur.rowcount is not None else 0
            conn.commit()
            deleted += max(0, int(n))
            if n == 0:
                break
    finally:
        conn.close()
    return deleted


def execute_retention(
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    apply: bool = False,
    confirm: str = "",
    batch_size: int = 1000,
    db_path: Optional[Path] = None,
    archive_dir: Optional[Path] = None,
    tables: Sequence[Tuple[str, str]] = RETENTION_TABLES,
) -> Dict[str, Any]:
    """执行保留策略：默认 dry-run；``apply=True`` 时先归档后分批删除。"""
    cutoff = _cutoff_sql(retention_days)
    if batch_size < 1:
        raise ValueError("batch_size 必须 >= 1")
    target = Path(db_path) if db_path is not None else _default_db_path()
    plan = plan_retention(retention_days=retention_days, db_path=target, tables=tables)
    result: Dict[str, Any] = {
        "dry_run": not apply,
        "db_path": str(target),
        "retention_days": retention_days,
        "total_expired_rows": plan["total_expired_rows"],
        "total_archived": 0,
        "total_deleted": 0,
        "tables": [],
    }
    if not apply:
        for item in plan["tables"]:
            row = dict(item)
            row["archived"] = 0
            row["deleted"] = 0
            result["tables"].append(row)
        return result

    if confirm != APPLY_CONFIRM_TOKEN:
        raise ValueError(f"真实执行必须提供 confirm={APPLY_CONFIRM_TOKEN!r}")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(archive_dir) if archive_dir is not None else _default_archive_root() / stamp

    for item in plan["tables"]:
        table, col = item["table"], item["time_col"]
        if item["expired_rows"] == 0:
            result["tables"].append(
                {"table": table, "time_col": col, "expired_rows": 0, "archived": 0, "deleted": 0, "status": "nothing_to_delete"}
            )
            continue
        archive_path = run_dir / f"{table}.archive.db"
        try:
            archived = _archive_expired_rows(
                target, archive_path, table, col, cutoff, batch_size=batch_size
            )
        except Exception as exc:  # noqa: BLE001 - 归档失败绝不删数据
            logger.error("[Retention] %s 归档失败，拒绝删除: %s", table, exc)
            result["tables"].append(
                {
                    "table": table,
                    "time_col": col,
                    "expired_rows": item["expired_rows"],
                    "archived": 0,
                    "deleted": 0,
                    "status": f"aborted_archive_failed: {type(exc).__name__}",
                }
            )
            continue

        try:
            deleted = _delete_expired_rows(target, table, col, cutoff, batch_size=batch_size)
        except Exception as exc:  # noqa: BLE001 - 删除异常留痕，归档已保全数据
            logger.error("[Retention] %s 删除阶段异常（归档已保全）: %s", table, exc)
            result["tables"].append(
                {
                    "table": table,
                    "time_col": col,
                    "expired_rows": item["expired_rows"],
                    "archived": archived,
                    "deleted": 0,
                    "status": f"delete_error_archived_safe: {type(exc).__name__}",
                    "archive_path": str(archive_path),
                }
            )
            continue

        result["total_archived"] += archived
        result["total_deleted"] += deleted
        result["tables"].append(
            {
                "table": table,
                "time_col": col,
                "expired_rows": item["expired_rows"],
                "archived": archived,
                "deleted": deleted,
                "status": "ok",
                "archive_path": str(archive_path),
            }
        )
    return result


def rotate_alerts_journal(*, max_lines: int = 0, keep_files: int = 3) -> Dict[str, Any]:
    """复用 trading_monitor.journal 的既有按行数轮转（先归档改名，不直接删数据）。"""
    from src.services.trading_monitor.journal import _rotate_if_needed

    path = Path.cwd() / "data" / "trading_monitor_alerts.jsonl"
    before = path.stat().st_size if path.exists() else 0
    if max_lines <= 0:
        return {"rotated_trigger": False, "reason": "max_lines<=0 (disabled)", "size_bytes": before}
    _rotate_if_needed(path, max_lines, keep_files)
    after = path.stat().st_size if path.exists() else 0
    return {"rotated_trigger": True, "max_lines": max_lines, "keep_files": keep_files, "before_bytes": before, "after_bytes": after}
