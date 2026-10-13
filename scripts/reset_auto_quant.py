#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reset simulation and automatic-quant ledgers, then create a clean account.

The default mode is a dry run. ``--apply`` creates a SQLite online backup,
clears only simulation/automatic-quant tables, optionally moves generated
quant snapshot files to a backup directory, and creates one fresh account.
Analysis history, reports, manual portfolios and non-quant business tables are
preserved.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import setup_env  # noqa: E402


QUANT_LEDGER_TABLES = (
    "recommendation_records",
    "tracked_predictions",
    "intraday_execution_signals",
    "intraday_eval_records",
    "intraday_eval_samples",
    "trend_eval_records",
    "stock_prediction_records",
    "decision_signal_feedback",
    "decision_signal_outcomes",
    "decision_signals",
)

GENERATED_FILE_PATTERNS = (
    "market_quant/*.json",
    "recommendation/*.json",
    "recommendation/*.jsonl",
    "screening_candidates.json",
    "custom_screen.json",
    "watch/latest.json",
    "watch/panel.html",
    "playbook/*.json",
)


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }


def _rows_to_clear(connection: sqlite3.Connection, tables: Iterable[str]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for table in tables:
        try:
            totals[table] = int(
                connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
        except sqlite3.Error:
            continue
    return totals


def _backup_database(db_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"{db_path.stem}_auto_quant_reset_{time.strftime('%Y%m%d-%H%M%S')}.db"
    source = sqlite3.connect(str(db_path))
    target = sqlite3.connect(str(backup_path))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return backup_path


def _move_generated_files(data_dir: Path, backup_dir: Path) -> list[dict[str, Any]]:
    moved: list[dict[str, Any]] = []
    for pattern in GENERATED_FILE_PATTERNS:
        for source in sorted(data_dir.glob(pattern)):
            if not source.is_file():
                continue
            relative = source.relative_to(data_dir)
            destination = backup_dir / "generated" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            moved.append(
                {
                    "source": str(source),
                    "backup": str(destination),
                    "bytes": destination.stat().st_size,
                }
            )
    return moved


def _table_names_of(db_path: Path) -> set[str]:
    connection = sqlite3.connect(str(db_path))
    try:
        return _table_names(connection)
    finally:
        connection.close()


def _rows_to_clear_of(db_path: Path, tables: Iterable[str]) -> dict[str, int]:
    connection = sqlite3.connect(str(db_path))
    try:
        return _rows_to_clear(connection, tables)
    finally:
        connection.close()


def _clear_tables(
    db_path: Path,
    tables: Iterable[str],
    *,
    clear_locked_shadow: bool = False,
    clear_sequence_for: Iterable[str] = (),
) -> dict[str, int]:
    """清空指定库中的目标表；可选清理 SHADOW 锁仓与 AUTOINCREMENT 序号。"""
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    try:
        existing = _table_names(connection)
        targets = [name for name in tables if name in existing]
        cleared = _rows_to_clear(connection, targets)
        shadow_deleted = 0

        connection.execute("PRAGMA foreign_keys=OFF")
        with connection:
            for table in targets:
                connection.execute(f'DELETE FROM "{table}"')
            if clear_locked_shadow and "locked_stocks" in existing:
                columns = {
                    str(row[1])
                    for row in connection.execute("PRAGMA table_info(locked_stocks)").fetchall()
                }
                if "priority" in columns:
                    shadow_deleted = int(
                        connection.execute(
                            "DELETE FROM locked_stocks WHERE priority='SHADOW'"
                        ).rowcount
                    )
            sequence_names = [name for name in clear_sequence_for if name in existing]
            if "sqlite_sequence" in existing and sequence_names:
                placeholders = ",".join("?" for _ in sequence_names)
                connection.execute(
                    f"DELETE FROM sqlite_sequence WHERE name IN ({placeholders})",
                    sequence_names,
                )
        if clear_locked_shadow:
            cleared["locked_stocks[priority=SHADOW]"] = shadow_deleted
        return cleared
    finally:
        connection.close()


def _create_fresh_account(
    *,
    db_path: Path,
    user_id: int,
    account_name: str,
    strategy_name: str,
    initial_capital: float,
) -> dict[str, Any]:
    from src.sim_trading.accounts import SimAccountService
    from src.sim_trading.database import SimTradingDatabase
    from src.sim_trading.strategies import SimStrategyService

    database = SimTradingDatabase(db_url=f"sqlite:///{db_path.as_posix()}")
    account_service = SimAccountService(database)
    strategy_service = SimStrategyService(database)
    account = account_service.create_account(
        user_id=user_id,
        name=account_name,
        initial_capital=initial_capital,
        mode="auto",
        note="自动量化重置后创建，等待下一交易日执行",
    )
    strategy = strategy_service.create_strategy(
        account_id=int(account["id"]),
        user_id=user_id,
        name=strategy_name,
        strategy_type="momentum_follow",
        symbols=[],
        params={
            "entry_timing_enabled": 1,
            "entry_min_score": 60.0,
            "entry_max_day_gain_pct": 3.5,
            "entry_max_percentile": 0.65,
            "trailing_take_profit_enabled": 1,
            "trailing_take_profit_trigger_pct": 0.06,
            "trailing_take_profit_drawdown_pct": 0.03,
            "max_total_position_pct": 0.60,
            "ma_period": 10,
            "max_gain_pct": 5.0,
        },
        max_position_pct=0.15,
        stop_loss_pct=0.05,
        take_profit_pct=0.12,
    )
    strategy = strategy_service.set_status(
        account_id=int(account["id"]),
        user_id=user_id,
        strategy_id=int(strategy["id"]),
        status="running",
    )
    account = account_service.set_auto_enabled(
        account_id=int(account["id"]),
        user_id=user_id,
        enabled=True,
    )
    return {"account": account, "strategy": strategy}


def _write_report(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reset automatic quant simulation state")
    parser.add_argument("--db", default=str(ROOT / "data" / "stock_analysis.db"))
    parser.add_argument(
        "--sim-db",
        default="",
        help="模拟盘库路径；留空时自动取主库同目录的 sim_trading.db（拆分后），不存在则回退主库",
    )
    parser.add_argument("--data-dir", default=str(ROOT / "data"))
    parser.add_argument("--backup-dir", default="")
    parser.add_argument("--user-id", type=int, default=0)
    parser.add_argument("--account-name", default="全新量化模拟")
    parser.add_argument("--strategy-name", default="全自动量化-稳健版")
    parser.add_argument("--initial-capital", type=float, default=100_000.0)
    parser.add_argument("--reset-files", action="store_true")
    parser.add_argument("--create-account", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    setup_env()
    db_path = Path(args.db).resolve()
    data_dir = Path(args.data_dir).resolve()
    if not db_path.is_file():
        raise SystemExit(f"database not found: {db_path}")

    # 拆分独立库后 sim_* 表不在主库：优先显式 --sim-db，否则取主库同目录的
    # sim_trading.db；该文件不存在时回退主库（兼容未拆分部署）。
    if args.sim_db:
        sim_db_path = Path(args.sim_db).resolve()
    else:
        candidate = db_path.parent / "sim_trading.db"
        sim_db_path = candidate if candidate.is_file() else db_path
    if not sim_db_path.is_file():
        raise SystemExit(f"simulation database not found: {sim_db_path}")

    sim_existing = _table_names_of(sim_db_path)
    simulation_tables = sorted(name for name in sim_existing if name.startswith("sim_"))
    main_existing = _table_names_of(db_path)
    quant_ledger_tables = [name for name in QUANT_LEDGER_TABLES if name in main_existing]

    preview_counts: dict[str, int] = {}
    if sim_db_path == db_path:
        preview_counts.update(
            _rows_to_clear_of(db_path, [*simulation_tables, *quant_ledger_tables])
        )
    else:
        preview_counts.update(_rows_to_clear_of(sim_db_path, simulation_tables))
        preview_counts.update(_rows_to_clear_of(db_path, quant_ledger_tables))

    plan = {
        "status": "dry_run" if not args.apply else "applied",
        "database": str(db_path),
        "simulation_database": str(sim_db_path),
        "simulation_split": sim_db_path != db_path,
        "simulation_tables": simulation_tables,
        "quant_ledger_tables": quant_ledger_tables,
        "counts": preview_counts,
        "reset_files": bool(args.reset_files),
        "create_account": bool(args.create_account),
    }
    if not args.apply:
        print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
        return 0

    backup_dir = (
        Path(args.backup_dir).resolve()
        if args.backup_dir
        else db_path.parent / "backups" / f"auto_quant_reset_{time.strftime('%Y%m%d-%H%M%S')}"
    )
    backup_path = _backup_database(db_path, backup_dir)
    sim_backup_path = (
        _backup_database(sim_db_path, backup_dir)
        if sim_db_path != db_path
        else backup_path
    )
    if sim_db_path == db_path:
        cleared = _clear_tables(
            db_path,
            [*simulation_tables, *quant_ledger_tables],
            clear_locked_shadow=True,
            clear_sequence_for=simulation_tables,
        )
    else:
        cleared = _clear_tables(
            db_path, quant_ledger_tables, clear_locked_shadow=True
        )
        cleared.update(
            _clear_tables(
                sim_db_path,
                simulation_tables,
                clear_sequence_for=simulation_tables,
            )
        )
    moved_files = _move_generated_files(data_dir, backup_dir) if args.reset_files else []
    created = (
        _create_fresh_account(
            db_path=sim_db_path,
            user_id=int(args.user_id),
            account_name=args.account_name,
            strategy_name=args.strategy_name,
            initial_capital=float(args.initial_capital),
        )
        if args.create_account
        else None
    )
    report = {
        **plan,
        "completed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "backup_dir": str(backup_dir),
        "database_backup": str(backup_path),
        "simulation_database_backup": str(sim_backup_path),
        "cleared": cleared,
        "moved_generated_files": moved_files,
        "created": created,
    }
    report_path = data_dir / "auto_quant_reset_latest.json"
    _write_report(report_path, report)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
