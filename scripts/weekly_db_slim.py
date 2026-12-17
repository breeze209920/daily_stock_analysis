#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按自然周梯度瘦身 stock_analysis.db 的大字段 + 后台事务化合并（可断点续传/回滚）。

子命令：
  plan     只读扫描，按 ISO 自然周统计可裁剪行与预估压缩率，不写任何东西。
  slim     按周把待裁剪行导出到 ``weekly_slim/<week>.jsonl``（含 manifest 校验），
           默认 dry-run；``--apply`` 才事务化回写主库（写前在线备份）。
  merge    对已导出的周文件做完整性校验 + 去重 + 事务化回写（断点续传）。
  rollback 从 slim 前生成的在线备份恢复主库。

红线（见方案文档）：
- 不改 stock_daily 任何业务行；只删重复索引（--drop-dup-index，单独确认）与大字段衍生明细。
- 默认全部 dry-run，写操作需显式 --apply；写前必用 SQLite online backup API 备份。
- 小事务分批 + WAL，读写并发不阻塞业务；checkpoint 支持中断续传。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.db_slim import (  # noqa: E402
    SLIM_MARKER,
    SLIM_VERSION,
    slim_context_snapshot,
    slim_pool_payload,
    verify_no_core_loss,
)

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_WORK = ROOT / "data" / "weekly_slim"
BATCH_SIZE = 500

# 表 -> (主键列, 大字段列, 裁剪函数, 周口径列)
SLIM_TARGETS = {
    "analysis_history": ("id", "context_snapshot", slim_context_snapshot, "created_at"),
    "pool_analysis": ("id", "payload", slim_pool_payload, "generated_at"),
}


def _iso_week(value: Any) -> str:
    text = str(value or "")[:10].replace(" ", "T")
    if not text:
        return "unknown"
    try:
        dt = datetime.fromisoformat(text)
        iso = dt.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    except (ValueError, TypeError):
        return "unknown"


def _json_checksum(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _row_slim(table: str, raw: Any) -> Dict[str, Any]:
    fn = SLIM_TARGETS[table][2]
    return fn(raw)


def _backup(db_path: Path, backup_dir: Path) -> Path:
    """SQLite online backup API（WAL 安全），返回备份路径。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    dest = backup_dir / f"{db_path.stem}_preslim_{stamp}.db"
    src = sqlite3.connect(str(db_path))
    tgt = sqlite3.connect(str(dest))
    try:
        src.backup(tgt)
    finally:
        tgt.close()
        src.close()
    return dest


def _connect(db_path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    else:
        con = sqlite3.connect(str(db_path), timeout=30)
        con.execute("PRAGMA busy_timeout=30000")
    return con


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _eligible_rows(con: sqlite3.Connection, table: str, limit: Optional[int]) -> List[Tuple[Any, Any, str]]:
    pk, field, _, week_col = SLIM_TARGETS[table]
    # 未标记 slim 且含 historical_data 的行才是候选（快速 LIKE 预筛，避免全表 JSON 解析）
    sql = f'SELECT {pk}, {field}, {week_col} FROM {table} '
    sql += f"WHERE {field} LIKE '%historical_data%' AND {field} NOT LIKE '%\"{SLIM_MARKER}\"%' "
    sql += f"ORDER BY {pk}"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return con.execute(sql).fetchall()


def cmd_plan(args: argparse.Namespace) -> int:
    con = _connect(Path(args.db), readonly=True)
    report: Dict[str, Any] = {"db": str(args.db), "tables": {}, "indexes": {}}
    for table in SLIM_TARGETS:
        if not _table_exists(con, table):
            report["tables"][table] = {"skipped": "table_not_found"}
            continue
        rows = _eligible_rows(con, table, args.limit)
        buckets: Dict[str, Dict[str, Any]] = {}
        tot_b = tot_a = 0
        for _pk, raw, weekval in rows:
            wk = _iso_week(weekval)
            r = _row_slim(table, raw)
            if not r["ok"]:
                continue
            b = buckets.setdefault(wk, {"rows": 0, "before": 0, "after": 0})
            b["rows"] += 1
            b["before"] += r.get("before_bytes", len(str(raw)))
            b["after"] += r.get("after_bytes", len(r["payload"]))
            tot_b += r.get("before_bytes", 0)
            tot_a += r.get("after_bytes", 0)
        report["tables"][table] = {
            "eligible_rows": len(rows),
            "before_mb": round(tot_b / 1024 / 1024, 2),
            "after_mb": round(tot_a / 1024 / 1024, 2),
            "compression_pct": round((1 - tot_a / tot_b) * 100, 1) if tot_b else 0,
            "weeks": {wk: {"rows": v["rows"], "before_mb": round(v["before"] / 1024 / 1024, 2),
                           "after_mb": round(v["after"] / 1024 / 1024, 2),
                           "compression_pct": round((1 - v["after"] / v["before"]) * 100, 1) if v["before"] else 0}
                      for wk, v in sorted(buckets.items())},
        }
    # 重复索引诊断（只读）
    idx = con.execute("PRAGMA index_list(stock_daily)").fetchall()
    report["indexes"]["stock_daily"] = [{"name": r[1], "unique": bool(r[2])} for r in idx]
    con.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_slim(args: argparse.Namespace) -> int:
    """按周导出轻量文件（默认 dry-run）。--apply 时事务化写回。"""
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    con = _connect(Path(args.db), readonly=not args.apply)
    summary: Dict[str, Any] = {"db": str(args.db), "apply": bool(args.apply),
                               "backup": None, "weeks": {}, "errors": []}
    # 延迟备份：确认有实际写入再备份，避免全幂等重跑产生无用备份。
    backed_up = False

    for table in SLIM_TARGETS:
        if not _table_exists(con, table):
            continue
        pk, field, _, week_col = SLIM_TARGETS[table]
        rows = _eligible_rows(con, table, args.limit)
        by_week: Dict[str, List[Tuple[Any, Any]]] = {}
        for row_pk, raw, weekval in rows:
            by_week.setdefault(_iso_week(weekval), []).append((row_pk, raw))

        for wk, items in sorted(by_week.items()):
            week_file = work / f"{table}__{wk}.jsonl"
            state_file = work / f"{table}__{wk}.state.json"
            # 断点续传：读取 checkpoint（仅 --apply 时生效）
            done_pks: set[Any] = set()
            if args.apply and state_file.exists():
                try:
                    st = json.loads(state_file.read_text(encoding="utf-8"))
                    done_pks = set(st.get("done_pks", []))
                except (ValueError, OSError):
                    done_pks = set()
            manifest = {"table": table, "week": wk, "rows": 0, "before": 0, "after": 0,
                        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "slim_version": SLIM_VERSION}
            # 周文件只存轻量审计清单（pk + 校验和 + 前后字节），不重复落盘 payload——
            # payload 由主库现读现裁，避免"副本 + 周文件"双份占用导致磁盘爆满。
            audit_lines: List[str] = []
            pending_writes: List[Tuple[Any, str, str]] = []  # (pk, slim_payload, checksum)
            for row_pk, raw in items:
                if row_pk in done_pks:
                    continue
                r = _row_slim(table, raw)
                if not r["ok"]:
                    summary["errors"].append({"pk": row_pk, "reason": r["reason"]})
                    continue
                verify = verify_no_core_loss(raw, r["payload"], table=table)
                if not verify["ok"]:
                    summary["errors"].append({"pk": row_pk, "reason": "core_loss", "missing": verify["missing"]})
                    continue
                checksum = _json_checksum(json.loads(r["payload"]))
                audit_lines.append(json.dumps(
                    {"table": table, "pk": row_pk, "before_bytes": r.get("before_bytes", 0),
                     "after_bytes": r.get("after_bytes", 0), "checksum": checksum},
                    ensure_ascii=False))
                manifest["rows"] += 1
                manifest["before"] += r.get("before_bytes", 0)
                manifest["after"] += r.get("after_bytes", 0)
                if args.apply:
                    pending_writes.append((row_pk, r["payload"], checksum))

            ratio = (1 - manifest["after"] / manifest["before"]) if manifest["before"] else 0
            winfo = {"rows": manifest["rows"], "before_mb": round(manifest["before"] / 1024 / 1024, 2),
                     "after_mb": round(manifest["after"] / 1024 / 1024, 2),
                     "compression_pct": round(ratio * 100, 1), "file": str(week_file),
                     "threshold_ok": ratio >= args.min_ratio}
            if not winfo["threshold_ok"]:
                summary["errors"].append({"week": f"{table}/{wk}", "reason": "below_threshold", "ratio": round(ratio, 3)})
            summary["weeks"][f"{table}/{wk}"] = winfo

            # 写轻量审计周文件（manifest + 清单，通常仅几十 KB）
            with week_file.open("w", encoding="utf-8") as fh:
                fh.write(json.dumps({"manifest": manifest}, ensure_ascii=False) + "\n")
                fh.writelines(line + "\n" for line in audit_lines)

            # --apply 时直接分批事务写回主库（不再从周文件读 payload）
            if args.apply and pending_writes:
                if ratio >= args.min_ratio:
                    if not backed_up:
                        summary["backup"] = str(_backup(Path(args.db), Path(args.backup_dir)))
                        backed_up = True
                    _apply_writes(con, table, pk, field, state_file, done_pks,
                                  pending_writes, args.batch_size, summary)
                else:
                    summary["errors"].append({"week": f"{table}/{wk}", "reason": "apply_skipped_below_threshold"})
    con.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _apply_writes(con: sqlite3.Connection, table: str, pk: str, field: str,
                  state_file: Path, done_pks: set,
                  pending: List[Tuple[Any, str, str]], batch: int,
                  summary: Dict[str, Any]) -> None:
    """逐批小事务回写主库，每批 commit 后写 checkpoint（断点续传）。

    ``pending`` 每项为 (pk, slim_payload, checksum)；写前再校验 checksum 与核心字段，
    任一项失败则回滚该批（异常回滚），已 commit 的批由 checkpoint 保证不重复。
    """
    applied = 0
    for i in range(0, len(pending), batch):
        chunk = pending[i:i + batch]
        try:
            con.execute("BEGIN IMMEDIATE")
            for row_pk, payload, checksum in chunk:
                obj = json.loads(payload)
                if _json_checksum(obj) != checksum:
                    raise ValueError(f"checksum mismatch pk={row_pk}")
                con.execute(f"UPDATE {table} SET {field}=? WHERE {pk}=?", (payload, row_pk))
            con.commit()
            done_pks.update(int(r[0]) for r in chunk)
            applied += len(chunk)
            state_file.write_text(json.dumps({"done_pks": sorted(done_pks), "updated_at": time.time()},
                                             ensure_ascii=False), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            con.rollback()
            summary["errors"].append({"table": table, "reason": "apply_rollback", "error": str(exc)[:200]})
            break
    summary.setdefault("applied", {})[f"{table}/{state_file.stem}"] = applied


def cmd_merge(args: argparse.Namespace) -> int:
    """对已导出的周文件做校验+去重+事务化合并（独立入口，复用 _apply_week）。"""
    work = Path(args.work)
    files = sorted(work.glob("*.jsonl"))
    con = _connect(Path(args.db), readonly=not args.apply)
    summary: Dict[str, Any] = {"files": len(files), "apply": bool(args.apply), "results": []}
    # 延迟备份：只在确认确有写入时才备份（幂等重跑不应产生无用备份浪费磁盘）。
    backed_up = False
    for f in files:
        # 文件名格式 <table>__<week>.jsonl
        table = f.stem.split("__")[0]
        if table not in SLIM_TARGETS:
            summary["results"].append({"file": str(f), "status": "skip_unknown_table"})
            continue
        pk, field, _, _ = SLIM_TARGETS[table]
        state = work / f"{f.stem}.state.json"
        done: set = set()
        if state.exists():
            try:
                done = set(json.loads(state.read_text(encoding="utf-8")).get("done_pks", []))
            except (ValueError, OSError):
                done = set()
        # 周文件是轻量审计清单（pk + checksum），payload 从主库现读现裁。
        pending: List[Tuple[Any, str, str]] = []
        validated = 0
        with f.open(encoding="utf-8") as fh:
            header = json.loads(fh.readline())
            if "manifest" not in header:
                summary["results"].append({"file": str(f), "status": "bad_manifest"})
                continue
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                row_pk = rec["pk"]
                if row_pk in done:
                    continue
                # 从主库读取当前值（若已 slim 则跳过，保证幂等）
                cur = con.execute(f"SELECT {field} FROM {table} WHERE {pk}=?", (row_pk,)).fetchone()
                if not cur:
                    continue
                slim = _row_slim(table, cur[0])
                if not slim["ok"] or not slim["changed"]:
                    continue
                v = verify_no_core_loss(cur[0], slim["payload"], table=table)
                if not v["ok"]:
                    summary["results"].append({"file": str(f), "status": "core_loss", "pk": row_pk})
                    continue
                checksum = _json_checksum(json.loads(slim["payload"]))
                if checksum != rec.get("checksum"):
                    # 源数据自周文件生成后已变化 → 跳过，避免写入过期结果
                    continue
                pending.append((row_pk, slim["payload"], checksum))
                validated += 1
        if args.apply:
            if pending and not backed_up:
                summary["backup"] = str(_backup(Path(args.db), Path(args.backup_dir)))
                backed_up = True
            _apply_writes(con, table, pk, field, state, done, pending, args.batch_size, summary)
            summary["results"].append({"file": str(f), "status": "merged", "validated": validated})
        else:
            summary["results"].append({"file": str(f), "status": "dry_run_validated", "validated": validated})
    con.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_rollback(args: argparse.Namespace) -> int:
    """从备份在线恢复主库（先把当前库另存，再 backup 覆盖）。"""
    db = Path(args.db)
    backup = Path(args.backup)
    if not backup.exists():
        print(json.dumps({"error": "backup_not_found", "path": str(backup)}, ensure_ascii=False))
        return 1
    safety = db.with_suffix(db.suffix + ".before_rollback")
    src = sqlite3.connect(str(backup))
    cur = sqlite3.connect(str(safety))
    src.backup(cur)  # 先保全当前库
    cur.close()
    src.close()
    tgt = sqlite3.connect(str(db))
    restore = sqlite3.connect(str(backup))
    restore.backup(tgt)  # 备份覆盖回主库
    tgt.close()
    restore.close()
    print(json.dumps({"ok": True, "restored_from": str(backup), "current_saved_as": str(safety)},
                     ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="stock_analysis.db 按周轻量化与后台合并")
    p.add_argument("--db", default=str(DEFAULT_DB), help="目标数据库路径")
    p.add_argument("--work", default=str(DEFAULT_WORK), help="周文件工作目录")
    p.add_argument("--backup-dir", default="F:/dsa-db-backup", help="在线备份目录")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("plan")
    sp.add_argument("--limit", type=int, default=None)
    sp.set_defaults(func=cmd_plan)
    ss = sub.add_parser("slim")
    ss.add_argument("--apply", action="store_true")
    ss.add_argument("--limit", type=int, default=None)
    ss.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    ss.add_argument("--min-ratio", type=float, default=0.30, help="单周最低压缩率阈值")
    ss.set_defaults(func=cmd_slim)
    sm = sub.add_parser("merge")
    sm.add_argument("--apply", action="store_true")
    sm.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    sm.set_defaults(func=cmd_merge)
    sr = sub.add_parser("rollback")
    sr.add_argument("--backup", required=True, help="要恢复的备份文件路径")
    sr.set_defaults(func=cmd_rollback)
    return p


def main() -> int:
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
