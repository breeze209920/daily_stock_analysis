# -*- coding: utf-8 -*-
"""Regression tests for full-market warehouse freshness and retries."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from scripts import build_daily_warehouse as warehouse


def test_compute_todo_uses_target_trade_date_and_forces_missing_turnover() -> None:
    target = date(2026, 9, 18)
    pool = [
        {"code": "000001"},
        {"code": "000002"},
        {"code": "600000"},
    ]
    progress = {
        "000001": {"bars": warehouse.MIN_BARS, "max_date": target},
        "000002": {"bars": warehouse.MIN_BARS, "max_date": date(2026, 9, 17)},
        "600000": {"bars": warehouse.MIN_BARS, "max_date": target},
    }

    todo, skipped = warehouse._compute_todo(
        pool,
        progress,
        {"600000"},
        target_date=target,
    )

    assert [stock["code"] for stock in todo] == ["000002", "600000"]
    assert skipped == 1


def test_fetch_with_retries_only_retries_failed_codes(monkeypatch) -> None:
    calls: list[list[str]] = []
    end_dates: list[str | None] = []

    def fake_fetch(todo, days, workers, shard_gap, end_date=None):
        codes = [stock["code"] for stock in todo]
        calls.append(codes)
        end_dates.append(end_date)
        if len(calls) == 1:
            return {
                "ok": 0,
                "fail": 2,
                "bars": 0,
                "elapsed": 0.1,
                "success_codes": set(),
                "failed_codes": ["000001", "600000"],
            }
        return {
            "ok": 1,
            "fail": 1,
            "bars": 5,
            "elapsed": 0.2,
            "success_codes": {"000001"},
            "failed_codes": ["600000"],
        }

    monkeypatch.setattr(warehouse, "_fetch_loop", fake_fetch)
    monkeypatch.setattr(warehouse.time, "sleep", lambda _seconds: None)

    result = warehouse._fetch_with_retries(
        [{"code": "000001"}, {"code": "600000"}],
        days=15,
        workers=2,
        shard_gap=0.0,
        retry_attempts=1,
        retry_base_delay=0.0,
        end_date="2026-09-18",
    )

    assert calls == [["000001", "600000"], ["000001", "600000"]]
    assert end_dates == ["2026-09-18", "2026-09-18"]
    assert result["ok"] == 1
    assert result["fail"] == 1
    assert result["retry_ok"] == 1
    assert result["failed_codes"] == ["600000"]
    assert result["rounds"] == 2


def test_retry_budget_keeps_params_when_failure_rate_is_low() -> None:
    # 1/10 = 10% < 25%：偶发失败不该触发收紧
    assert warehouse._next_retry_budget(8, 0.2, 10, 1) == (8, 0.2)
    assert warehouse._next_retry_budget(8, 0.2, 0, 0) == (8, 0.2)


def test_retry_budget_throttles_workers_and_gap_on_high_failure_rate() -> None:
    # 5/10 = 50% > 25%：并发减半、提交间隔翻倍
    assert warehouse._next_retry_budget(8, 0.2, 10, 5) == (4, 0.4)
    # 下界 2、间隔上限 2s
    assert warehouse._next_retry_budget(3, 1.5, 4, 4) == (2, 2.0)
    assert warehouse._next_retry_budget(2, 2.0, 4, 4) == (2, 2.0)


def test_fetch_with_retries_passes_throttled_budget_to_next_round(monkeypatch) -> None:
    seen: list[tuple[int, float]] = []

    def fake_fetch(todo, days, workers, shard_gap, end_date=None):
        seen.append((workers, shard_gap))
        codes = [stock["code"] for stock in todo]
        if len(seen) == 1:
            return {
                "ok": 0,
                "fail": len(codes),
                "bars": 0,
                "elapsed": 0.1,
                "success_codes": set(),
                "failed_codes": codes,
            }
        return {
            "ok": len(codes),
            "fail": 0,
            "bars": 5,
            "elapsed": 0.2,
            "success_codes": set(codes),
            "failed_codes": [],
        }

    monkeypatch.setattr(warehouse, "_fetch_loop", fake_fetch)
    monkeypatch.setattr(warehouse.time, "sleep", lambda _seconds: None)

    result = warehouse._fetch_with_retries(
        [{"code": f"0000{index:02d}"} for index in range(4)],
        days=5,
        workers=8,
        shard_gap=0.2,
        retry_attempts=1,
        retry_base_delay=0.0,
    )

    assert seen == [(8, 0.2), (4, 0.4)]
    assert result["rounds"] == 2
    assert result["ok"] == 4


def test_warehouse_status_uses_complete_market_coverage(
    tmp_path: Path,
    monkeypatch,
) -> None:
    warehouse_path = tmp_path / "warehouse.duckdb"
    connection = duckdb.connect(str(warehouse_path))
    connection.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR,
            trade_date DATE,
            open DOUBLE,
            high DOUBLE,
            low DOUBLE,
            close DOUBLE,
            volume DOUBLE,
            amount DOUBLE,
            pct_chg DOUBLE,
            turnover_rate DOUBLE,
            ma5 DOUBLE,
            ma10 DOUBLE,
            ma20 DOUBLE,
            volume_ratio DOUBLE,
            PRIMARY KEY (code, trade_date)
        )
        """
    )
    old_day = date(2026, 8, 17)
    partial_day = date(2026, 8, 20)
    connection.executemany(
        "INSERT INTO daily_bars (code, trade_date) VALUES (?, ?)",
        [(f"0000{index:02d}", old_day) for index in range(10)]
        + [("600000", partial_day), ("600001", partial_day)],
    )
    connection.close()

    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", warehouse_path)
    monkeypatch.setattr(
        warehouse,
        "_expected_trade_date",
        lambda: date(2026, 9, 18),
    )

    status = warehouse.warehouse_status()

    assert status["max_date"] == "2026-08-20"
    assert status["latest_complete_date"] == "2026-08-17"
    assert status["latest_complete_coverage"] == 10
    assert status["expected_trade_date"] == "2026-09-18"
    assert status["refresh_required"] is True


def test_fetch_loop_batches_network_results_into_single_writer(
    tmp_path: Path,
    monkeypatch,
) -> None:
    warehouse_path = tmp_path / "warehouse.duckdb"
    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", warehouse_path)
    monkeypatch.setattr(
        warehouse,
        "_fetch_daily_frame",
        lambda code, days, end_date=None: (
            pd.DataFrame(
                {
                    "date": ["2026-09-18"],
                    "open": [1.0],
                    "high": [1.1],
                    "low": [0.9],
                    "close": [1.0],
                    "volume": [100.0],
                    "amount": [100.0],
                    "pct_chg": [0.0],
                }
            ),
            None,
        ),
    )
    monkeypatch.setattr(warehouse, "_overlay_turnover", lambda *args, **kwargs: 0)

    todo = [{"code": code} for code in ("000001", "000002", "600000", "600001")]
    result = warehouse._fetch_loop(
        todo,
        days=15,
        workers=4,
        shard_gap=0.0,
        end_date="2026-09-18",
    )

    assert result["ok"] == 4
    assert result["fail"] == 0
    assert result["bars"] == 4
    connection = duckdb.connect(str(warehouse_path), read_only=True)
    try:
        assert connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 4
    finally:
        connection.close()


def test_duck_conn_backfills_legacy_missing_amount(
    tmp_path: Path,
    monkeypatch,
) -> None:
    warehouse_path = tmp_path / "warehouse.duckdb"
    connection = duckdb.connect(str(warehouse_path))
    connection.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR,
            trade_date DATE,
            open DOUBLE,
            high DOUBLE,
            low DOUBLE,
            close DOUBLE,
            volume DOUBLE,
            amount DOUBLE,
            pct_chg DOUBLE,
            turnover_rate DOUBLE,
            ma5 DOUBLE,
            ma10 DOUBLE,
            ma20 DOUBLE,
            volume_ratio DOUBLE,
            PRIMARY KEY (code, trade_date)
        )
        """
    )
    connection.execute(
        """
        INSERT INTO daily_bars
            (code, trade_date, open, high, low, close, volume, amount)
        VALUES
            ('000001', DATE '2026-09-18', 10.0, 11.0, 9.0, 10.0, 1000, NULL)
        """
    )
    connection.close()

    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", warehouse_path)
    warehouse._WAREHOUSE_REPAIRED_PATHS.discard(str(warehouse_path.resolve()))
    connection = warehouse._duck_conn()
    try:
        amount = connection.execute("SELECT amount FROM daily_bars").fetchone()[0]
    finally:
        connection.close()

    assert amount == 10000.0


def test_upsert_uses_named_columns_for_legacy_turnover_layout(
    tmp_path: Path,
    monkeypatch,
) -> None:
    warehouse_path = tmp_path / "warehouse.duckdb"
    connection = duckdb.connect(str(warehouse_path))
    connection.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR,
            trade_date DATE,
            open DOUBLE,
            high DOUBLE,
            low DOUBLE,
            close DOUBLE,
            volume DOUBLE,
            amount DOUBLE,
            pct_chg DOUBLE,
            ma5 DOUBLE,
            ma10 DOUBLE,
            ma20 DOUBLE,
            volume_ratio DOUBLE,
            turnover_rate DOUBLE,
            PRIMARY KEY (code, trade_date)
        )
        """
    )
    connection.close()

    monkeypatch.setattr(warehouse, "WAREHOUSE_PATH", warehouse_path)
    warehouse._WAREHOUSE_REPAIRED_PATHS.discard(str(warehouse_path.resolve()))
    connection = warehouse._duck_conn()
    try:
        written = warehouse._upsert_batch(
            connection,
            pd.DataFrame(
                [
                    {
                        "date": "2026-09-18",
                        "open": 10.0,
                        "high": 11.0,
                        "low": 9.0,
                        "close": 10.0,
                        "volume": 1000.0,
                        "amount": 10000.0,
                        "pct_chg": 1.0,
                        "turnover_rate": 2.5,
                    }
                ]
            ),
            "000001",
        )
        row = connection.execute(
            """
            SELECT turnover_rate, ma5, ma10, ma20, volume_ratio
            FROM daily_bars
            WHERE code = '000001' AND trade_date = DATE '2026-09-18'
            """
        ).fetchone()
    finally:
        connection.close()

    assert written == 1
    assert row[0] == 2.5
    assert row[1] is None
    assert row[2] is None
    assert row[3] is None
    assert row[4] is None


def test_completion_check_flags_partial_coverage(tmp_path: Path, monkeypatch) -> None:
    """C-02：覆盖率不足必须显式告警，不再静默留下缺口。"""
    monkeypatch.setattr(warehouse, "REFRESH_STATUS_PATH", tmp_path / "refresh_status.json")
    partial = {
        "expected_trade_date": "2026-12-30",
        "latest_complete_date": "2026-12-28",
        "latest_complete_coverage": 2198,
        "coverage_floor": 4000,
        "codes": 5411,
        "refresh_required": True,
    }
    check = warehouse.warehouse_completion_check(partial)
    assert check["ok"] is False
    assert check["level"] == "error"
    assert check["coverage_pct"] == 40.6

    complete = {**partial, "latest_complete_date": "2026-12-30",
                "latest_complete_coverage": 5400, "refresh_required": False}
    assert warehouse.warehouse_completion_check(complete)["ok"] is True


def test_incremental_refresh_records_failure_status(tmp_path: Path, monkeypatch) -> None:
    """C-02：DuckDB 被占用等中断异常必须落盘 failed 状态，便于运维感知。"""
    status_path = tmp_path / "refresh_status.json"
    monkeypatch.setattr(warehouse, "REFRESH_STATUS_PATH", status_path)

    def _boom(**kwargs):
        raise OSError("另一个程序正在使用此文件")

    monkeypatch.setattr(warehouse, "_run_incremental_refresh_impl", _boom)
    try:
        warehouse.run_incremental_refresh()
    except OSError:
        pass
    else:
        raise AssertionError("expected OSError to propagate")

    import json

    saved = json.loads(status_path.read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    assert "另一个程序正在使用此文件" in saved["error"]


def test_duck_lock_conflict_recognizes_windows_chinese_message() -> None:
    """C-02：Windows 中文锁冲突文案必须进入有界重试，不能立即崩溃。"""
    import duckdb

    exc = duckdb.IOException(
        'IO Error: Cannot open file "D://data//warehouse.duckdb": '
        "另一个程序正在使用此文件，进程无法访问。"
    )
    assert warehouse._is_duck_lock_conflict(exc) is True
    assert warehouse._is_duck_lock_conflict(RuntimeError("Conflicting lock is held")) is True
    assert warehouse._is_duck_lock_conflict(RuntimeError("no such table")) is False


def test_recent_internal_gap_codes_are_included_in_todo(tmp_path: Path, monkeypatch) -> None:
    """C-02：12-30 补齐但 12-29 缺失的标的必须被纳入重拉，不能因 max_date 新鲜而跳过。"""
    from datetime import date as _date

    db = tmp_path / "gap.duckdb"
    con = duckdb.connect(str(db))
    con.execute(
        """
        CREATE TABLE daily_bars (
            code VARCHAR, trade_date DATE,
            open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
            volume DOUBLE, amount DOUBLE, pct_chg DOUBLE, turnover_rate DOUBLE,
            ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE,
            PRIMARY KEY (code, trade_date)
        )
        """
    )
    con.executemany(
        "INSERT INTO daily_bars (code, trade_date) VALUES (?, ?)",
        [("000001", d) for d in ("2026-12-28", "2026-12-29", "2026-12-30")]
        + [("000002", d) for d in ("2026-12-28", "2026-12-30")]
        + [("000003", d) for d in ("2026-12-28", "2026-12-29", "2026-12-30")],
    )
    gaps = warehouse._recent_internal_gap_codes(con, lookback=3)
    con.close()
    assert gaps == {"000002"}

    pool = [{"code": "000001"}, {"code": "000002"}]
    progress = {
        "000001": {"bars": 200, "max_date": _date(2026, 12, 30)},
        "000002": {"bars": 200, "max_date": _date(2026, 12, 30)},
    }
    todo, skipped = warehouse._compute_todo(
        pool, progress, set(), _date(2026, 12, 30), internal_gap_codes=gaps)
    assert [x["code"] for x in todo] == ["000002"]
    assert skipped == 1


def test_fetch_daily_frame_can_exclude_warehouse_source(monkeypatch) -> None:
    """C-02：补仓库历史缺口时绕开 WarehouseFetcher，避免自证循环。"""
    import pandas as pd

    seen = {}

    class _FakeManager:
        def get_daily_data(self, code, days, end_date, require_end_date, bulk_mode,
                           exclude_sources=None):
            seen["exclude_sources"] = exclude_sources
            return pd.DataFrame({"date": [end_date], "close": [1.0]}), "TencentFetcher"

    monkeypatch.setattr("data_provider.base.DataFetcherManager", _FakeManager)
    df, err = warehouse._fetch_daily_frame("688112", 15, "2026-12-30",
                                           exclude_sources={"WarehouseFetcher"})
    assert err is None and len(df) == 1
    assert seen["exclude_sources"] == {"WarehouseFetcher"}
