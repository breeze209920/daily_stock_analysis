# -*- coding: utf-8 -*-
"""Regression tests for the automatic-quant reset utility."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "reset_auto_quant.py"
_SPEC = importlib.util.spec_from_file_location("reset_auto_quant", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_reset_auto_quant_requires_apply_and_preserves_manual_locked(tmp_path: Path) -> None:
    db = tmp_path / "stock_analysis.db"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE sim_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);
        CREATE TABLE sim_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER);
        CREATE TABLE recommendation_records (id INTEGER PRIMARY KEY AUTOINCREMENT);
        CREATE TABLE tracked_predictions (id INTEGER PRIMARY KEY AUTOINCREMENT);
        CREATE TABLE locked_stocks (id INTEGER PRIMARY KEY, code TEXT, priority TEXT);
        INSERT INTO sim_accounts(name) VALUES ('old');
        INSERT INTO sim_orders(account_id) VALUES (1);
        INSERT INTO recommendation_records DEFAULT VALUES;
        INSERT INTO tracked_predictions DEFAULT VALUES;
        INSERT INTO locked_stocks(id, code, priority) VALUES (1, '600001', 'SHADOW');
        INSERT INTO locked_stocks(id, code, priority) VALUES (2, '600002', 'MANUAL');
        """
    )
    connection.commit()
    connection.close()

    rc = _MOD.main(
        [
            "--db",
            str(db),
            "--data-dir",
            str(tmp_path),
            "--backup-dir",
            str(tmp_path / "backup"),
        ]
    )
    assert rc == 0
    connection = sqlite3.connect(db)
    assert connection.execute("SELECT COUNT(*) FROM sim_accounts").fetchone()[0] == 1
    connection.close()

    rc = _MOD.main(
        [
            "--db",
            str(db),
            "--data-dir",
            str(tmp_path),
            "--backup-dir",
            str(tmp_path / "backup"),
            "--apply",
        ]
    )
    assert rc == 0

    connection = sqlite3.connect(db)
    assert connection.execute("SELECT COUNT(*) FROM sim_accounts").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM sim_orders").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM recommendation_records").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM tracked_predictions").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM locked_stocks").fetchone()[0] == 1
    assert connection.execute("SELECT priority FROM locked_stocks").fetchone()[0] == "MANUAL"
    connection.close()
    assert list((tmp_path / "backup").glob("stock_analysis_auto_quant_reset_*.db"))
    assert (tmp_path / "auto_quant_reset_latest.json").is_file()
