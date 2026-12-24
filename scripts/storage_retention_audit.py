#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""存储容量与保留策略审计（P1-6 / P3 可观测化，只读）。

背景
────
``data/`` 与 ``logs/`` 无统一容量台账：多个子系统各自实现了保留开关
（``LOG_RETENTION_DAYS``、``DSA_TRADING_MONITOR_JOURNAL_MAX_LINES``、
``NEWS_INTEL_RETENTION_DAYS``、``KRONOS_NEXT_DAY_MARKET_RETENTION_*``、
``SERVER_GUARD_LOG_MAX_BYTES``），但分散、多数 opt-in 默认关闭，导致
``data/`` 6.3GB、``logs/`` 1.4GB 持续增长。本脚本**只读**扫描并输出：
- 大文件 / 大目录 Top N（体积、账龄）；
- 各保留开关的当前生效值与建议值；
- 主库 ``schema_migrations`` 版本台账（只读，P1-6 迁移可观测化）；
- 主库 90 天历史清理影响面 dry-run 预估（与 cleanup_old_data 同口径，只统计不删除）；
- 可安全清理的历史产物候选（只报告，不删除）。

绝不修改或删除任何文件；实际清理由运维按建议显式执行。

用法::

    python scripts/storage_retention_audit.py
    python scripts/storage_retention_audit.py --json
    python scripts/storage_retention_audit.py --top 20
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RETENTION_ENVS = (
    ("LOG_RETENTION_DAYS", "7", "按日期业务日志保留天数（默认 7）"),
    ("SERVER_GUARD_LOG_MAX_BYTES", "20971520", "守护日志单文件轮转阈值（默认 20MB）"),
    ("SERVER_GUARD_LOG_BACKUPS", "3", "守护日志备份个数（默认 3）"),
    ("DSA_TRADING_MONITOR_JOURNAL_MAX_LINES", "0", "提醒 JSONL 行数轮转阈值（0=关闭，生产建议 200000）"),
    ("DSA_TRADING_MONITOR_JOURNAL_KEEP_FILES", "3", "提醒 JSONL 归档保留份数"),
    ("DSA_TRADING_MONITOR_JOURNAL_DEDUPE", "false", "提醒 JSONL 按 key 去重（生产建议 true）"),
    ("NEWS_INTEL_RETENTION_DAYS", "30", "资讯池保留天数（默认 30）"),
    ("KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED", "false", "台账按日滚动保留开关"),
    ("KRONOS_NEXT_DAY_LEDGER_DAYS", "30", "次日预测台账滚动保留天数（默认 30）"),
    ("LIMIT_UP_PROB_LEDGER_DAYS", "120", "涨停概率台账保留天数（默认 120）"),
    ("KRONOS_NEXT_DAY_FUSION_LEDGER_DAYS", "14", "次日四价融合台账保留天数（默认 14）"),
    ("DSA_DISABLE_STARTUP_CLEANUP", "false", "启动期 90 天主库历史清理开关（true=关闭）"),
)


def _schema_migration_status() -> Dict[str, object]:
    """只读查询主库 ``schema_migrations`` 版本台账（P1-6 迁移可观测化）。

    绝不写库：以 SQLite ``mode=ro`` URI 打开；主库缺失、表不存在或只读受限时
    优雅降级为 ``available=False``，不阻断容量审计。
    """
    import sqlite3

    db_path = Path(os.getenv("DATABASE_PATH", "./data/stock_analysis.db"))
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    if not db_path.is_file():
        return {"available": False, "reason": "db_not_found", "db_path": str(db_path)}
    try:
        uri = f"file:{db_path.resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        try:
            rows = conn.execute(
                "SELECT version, description, applied_at FROM schema_migrations ORDER BY applied_at"
            ).fetchall()
        finally:
            conn.close()
        return {
            "available": True,
            "db_path": str(db_path),
            "count": len(rows),
            "versions": [
                {"version": v, "description": desc, "applied_at": ts}
                for v, desc, ts in rows
            ],
        }
    except sqlite3.Error as exc:
        return {"available": False, "reason": f"sqlite_error: {type(exc).__name__}", "db_path": str(db_path)}


# 与 src/storage.py::cleanup_old_data 保持一致的保留期与列定义，
# 确保预估影响面与实际清理口径一致（P1-6 dry-run 计划）。
MAIN_DB_RETENTION_TABLES = (
    ("analysis_history", "created_at"),
    ("intelligence_items", "fetched_at"),
    ("llm_usage", "called_at"),
)
MAIN_DB_RETENTION_DAYS = 90


def _retention_dry_run_plan() -> Dict[str, object]:
    """只读预估主库 90 天历史清理的影响面（绝不执行 DELETE）。

    复用 ``cleanup_old_data`` 的表、时间列与 ``datetime('now','localtime','-N days')``
    阈值，使运维在真正触发清理前可量化将波及的行数。主库缺失、表不存在或只读
    受限时优雅降级，绝不阻断容量审计、绝不写库。
    """
    import sqlite3

    db_path = Path(os.getenv("DATABASE_PATH", "./data/stock_analysis.db"))
    if not db_path.is_absolute():
        db_path = ROOT / db_path
    cutoff = f"datetime('now', 'localtime', '-{MAIN_DB_RETENTION_DAYS} days')"
    plan: Dict[str, object] = {
        "dry_run": True,
        "retention_days": MAIN_DB_RETENTION_DAYS,
        "cutoff": cutoff,
        "db_path": str(db_path),
        "tables": [],
        "total_expired_rows": 0,
        "note": "仅只读统计预估，未执行任何 DELETE；实际清理由运维/启动清理显式触发。",
    }
    if not db_path.is_file():
        plan["status"] = "db_not_found"
        return plan
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=3.0)
    except sqlite3.Error as exc:
        plan["status"] = f"sqlite_error: {type(exc).__name__}"
        return plan
    try:
        for table, col in MAIN_DB_RETENTION_TABLES:
            try:
                n = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {col} < {cutoff}"
                ).fetchone()[0]
                plan["tables"].append(
                    {"table": table, "time_col": col, "expired_rows": int(n), "status": "ok"}
                )
                plan["total_expired_rows"] += int(n)
            except sqlite3.Error as exc:
                plan["tables"].append(
                    {"table": table, "time_col": col, "expired_rows": None, "status": f"skipped: {type(exc).__name__}"}
                )
    finally:
        conn.close()
    plan["status"] = "ok"
    return plan


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for entry in path.rglob("*"):
            try:
                if entry.is_file():
                    total += entry.stat().st_size
            except OSError:
                continue
    except OSError:
        return 0
    return total


def _age_days(path: Path, now: float) -> float:
    try:
        return round((now - path.stat().st_mtime) / 86400.0, 1)
    except OSError:
        return -1.0


def build_report(top: int = 15) -> Dict[str, object]:
    now = time.time()
    file_sizes: List[Dict[str, object]] = []
    for base in ("data", "logs"):
        root = ROOT / base
        if not root.is_dir():
            continue
        for entry in root.rglob("*"):
            try:
                if entry.is_file():
                    file_sizes.append(
                        {
                            "path": entry.relative_to(ROOT).as_posix(),
                            "size_mb": round(entry.stat().st_size / 1048576.0, 2),
                            "age_days": _age_days(entry, now),
                        }
                    )
            except OSError:
                continue
    file_sizes.sort(key=lambda x: x["size_mb"], reverse=True)

    dir_sizes = []
    for base in ("data", "logs"):
        root = ROOT / base
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if child.is_dir():
                    dir_sizes.append(
                        {"path": child.relative_to(ROOT).as_posix(), "size_mb": round(_dir_size(child) / 1048576.0, 2)}
                    )
    dir_sizes.sort(key=lambda x: x["size_mb"], reverse=True)

    retention = [
        {
            "env": name,
            "current": os.getenv(name, "<未设置>"),
            "default": default,
            "note": note,
        }
        for name, default, note in RETENTION_ENVS
    ]
    return {
        "data_total_mb": round(sum(d["size_mb"] for d in dir_sizes if d["path"].startswith("data/")) + 0, 2),
        "top_files": file_sizes[:top],
        "top_dirs": dir_sizes[:top],
        "retention_envs": retention,
        "schema_migrations": _schema_migration_status(),
        "retention_plan": _retention_dry_run_plan(),
        "note": "只读审计，未修改或删除任何文件；清理动作需运维显式执行。",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="存储容量与保留策略审计（默认只读）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--top", type=int, default=15, help="Top N 文件/目录")
    parser.add_argument("--retention-days", type=int, default=90, help="保留天数（最小 7，默认 90）")
    parser.add_argument("--apply", action="store_true", help="执行保留策略：先归档校验后分批删除（默认仅 dry-run）")
    parser.add_argument("--confirm", default="", help="真实执行确认令牌，必须等于 APPLY_RETENTION")
    parser.add_argument("--batch-size", type=int, default=1000, help="归档/删除单批行数（默认 1000）")
    parser.add_argument("--journal-max-lines", type=int, default=0, help="提醒 JSONL 轮转阈值行数（0=不轮转，复用 journal 轮转）")
    parser.add_argument("--journal-keep-files", type=int, default=3, help="提醒 JSONL 归档保留份数（默认 3）")
    args = parser.parse_args(argv)

    if args.apply or args.journal_max_lines > 0:
        from src.services.retention_executor import execute_retention, rotate_alerts_journal

        exec_result = execute_retention(
            retention_days=args.retention_days,
            apply=args.apply,
            confirm=args.confirm,
            batch_size=args.batch_size,
        )
        journal_result = rotate_alerts_journal(
            max_lines=args.journal_max_lines, keep_files=args.journal_keep_files
        )
        print(json.dumps({"execution": exec_result, "journal": journal_result}, ensure_ascii=False, indent=2))
        return 0

    report = build_report(args.top)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print("=== 大文件 Top ===")
    for item in report["top_files"]:
        print(f"  {item['size_mb']:>9.2f} MB  {item['age_days']:>7} 天  {item['path']}")
    print("=== 大目录 Top ===")
    for item in report["top_dirs"]:
        print(f"  {item['size_mb']:>9.2f} MB  {item['path']}")
    print("=== 保留策略开关（当前 / 默认）===")
    for item in report["retention_envs"]:
        print(f"  {item['env']}: {item['current']}  (默认 {item['default']}) — {item['note']}")
    print("=== Schema 迁移台账（只读）===")
    mig = report["schema_migrations"]
    if mig.get("available"):
        print(f"  {mig['db_path']}：{mig['count']} 条版本记录")
        for v in mig["versions"]:
            print(f"    {v['version']}  {v['applied_at']}  {v['description']}")
    else:
        print(f"  不可用（{mig.get('reason')}）：{mig.get('db_path')}")
    print("=== 主库历史清理影响面预估（dry-run，只读）===")
    plan = report["retention_plan"]
    print(f"  保留期：{plan['retention_days']} 天，阈值 {plan['cutoff']}（{plan['status']}）")
    for t in plan["tables"]:
        rows = t["expired_rows"] if t["expired_rows"] is not None else "N/A"
        print(f"    {t['table']}.{t['time_col']}: {rows} 行过期  [{t['status']}]")
    print(f"  合计过期行：{plan['total_expired_rows']}（未执行任何 DELETE）")
    print(report["note"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
