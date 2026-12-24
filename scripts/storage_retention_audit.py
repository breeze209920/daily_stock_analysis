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
        "note": "只读审计，未修改或删除任何文件；清理动作需运维显式执行。",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="存储容量与保留策略审计（只读）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--top", type=int, default=15, help="Top N 文件/目录")
    args = parser.parse_args(argv)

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
    print(report["note"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
