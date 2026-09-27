# -*- coding: utf-8 -*-
"""换手率覆盖度指标与只读检查入口的回归（内存 DuckDB，不联网）。"""

from __future__ import annotations

import sys
from datetime import date

import duckdb
import pytest

from scripts import build_daily_warehouse as warehouse
from scripts import check_turnover_coverage as checker


def _coverage_con(rows):
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE daily_bars (code VARCHAR, trade_date DATE, turnover_rate DOUBLE)")
    con.executemany("INSERT INTO daily_bars VALUES (?, ?, ?)", rows)
    return con


def test_turnover_coverage_metrics() -> None:
    con = _coverage_con(
        [
            ("000001", date(2026, 9, 16), None),
            ("000002", date(2026, 9, 16), 1.0),
            ("000001", date(2026, 9, 17), 2.0),
            ("000002", date(2026, 9, 17), 1.5),
            ("000001", date(2026, 9, 18), None),
            ("000002", date(2026, 9, 18), 1.2),
        ]
    )
    try:
        cov = warehouse.turnover_coverage(con, recent_days=2)
    finally:
        con.close()

    assert cov["total_rows"] == 6
    assert cov["null_rows"] == 2
    assert cov["null_ratio"] == pytest.approx(2 / 6)
    assert cov["recent_days"] == 2
    assert cov["recent_rows"] == 4
    assert cov["recent_null_rows"] == 1
    assert cov["recent_null_ratio"] == pytest.approx(0.25)
    assert cov["worst_days"][0] == {"trade_date": "2026-09-18", "rows": 2, "null_rows": 1}
    assert cov["needs_backfill"] is True


def test_turnover_coverage_complete_data_needs_no_backfill() -> None:
    con = _coverage_con(
        [
            ("000001", date(2026, 9, 18), 1.0),
            ("000002", date(2026, 9, 18), 0.0),  # 真实 0（停牌）不算缺失
        ]
    )
    try:
        cov = warehouse.turnover_coverage(con)
    finally:
        con.close()

    assert cov["null_rows"] == 0
    assert cov["null_ratio"] == 0.0
    assert cov["worst_days"] == []
    assert cov["needs_backfill"] is False


def test_checker_cli_reports_backfill_needed(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE daily_bars (code VARCHAR, trade_date DATE, turnover_rate DOUBLE)")
    con.executemany(
        "INSERT INTO daily_bars VALUES (?, ?, ?)",
        [
            ("000001", date(2026, 9, 17), 1.0),
            ("000001", date(2026, 9, 18), None),
        ],
    )
    con.close()

    monkeypatch.setattr(sys, "argv", ["check_turnover_coverage.py", "--db", str(db_path)])
    rc = checker.main()
    out = capsys.readouterr().out

    assert rc == 0
    assert "总行数: 2" in out
    assert "是否需要补数: 需要" in out
    assert "2026-09-18" in out


def test_checker_cli_reports_no_backfill_needed(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE TABLE daily_bars (code VARCHAR, trade_date DATE, turnover_rate DOUBLE)")
    con.execute("INSERT INTO daily_bars VALUES ('000001', DATE '2026-09-18', 1.0)")
    con.close()

    monkeypatch.setattr(sys, "argv", ["check_turnover_coverage.py", "--db", str(db_path), "--json"])
    rc = checker.main()
    out = capsys.readouterr().out

    assert rc == 0
    assert '"needs_backfill": false' in out


def test_checker_cli_missing_db(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["check_turnover_coverage.py", "--db", str(tmp_path / "none.duckdb")])
    assert checker.main() == 2
