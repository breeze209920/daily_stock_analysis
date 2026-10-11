# -*- coding: utf-8 -*-
"""开盘前预检脚本单元测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "pre_market_check.py"
_SPEC = importlib.util.spec_from_file_location("pre_market_check", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def _make_warehouse(path: Path) -> None:
    import duckdb
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE daily_bars (trade_date DATE)")
    con.execute("INSERT INTO daily_bars VALUES (DATE '2026-08-14'), (DATE '2026-08-13')")
    con.close()


def _make_locked_db(path: Path, active: int = 0) -> None:
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE locked_stocks (code TEXT, status TEXT)")
    for i in range(active):
        con.execute("INSERT INTO locked_stocks VALUES (?, 'active')", (f"6000{i:02d}",))
    con.commit()
    con.close()


def _make_signal_table(path: Path, columns: list, with_rows: bool = False) -> None:
    con = sqlite3.connect(str(path))
    cols = ", ".join(f"{c} TEXT" for c in columns)
    con.execute(f"CREATE TABLE intraday_execution_signals ({cols})")
    if with_rows:
        con.execute(
            "INSERT INTO intraday_execution_signals VALUES (%s)"
            % ", ".join(["NULL"] * len(columns))
        )
        con.commit()
    con.close()


class PreMarketCheckTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.old_codes = os.environ.get("INTRADAY_WATCH_CODES")
        os.environ.pop("INTRADAY_WATCH_CODES", None)

    def tearDown(self) -> None:
        if self.old_codes is None:
            os.environ.pop("INTRADAY_WATCH_CODES", None)
        else:
            os.environ["INTRADAY_WATCH_CODES"] = self.old_codes
        self.td.cleanup()

    # --- 日线仓库 ---
    def test_warehouse_missing_fails(self) -> None:
        c = _MOD.check_warehouse(self.dir / "nope.duckdb", date(2026, 8, 15))
        self.assertEqual(c.status, "fail")
        self.assertIn("缺失", c.detail)

    def test_warehouse_ok_with_latest_trade_date(self) -> None:
        wh = self.dir / "warehouse.duckdb"
        _make_warehouse(wh)
        c = _MOD.check_warehouse(wh, date(2026, 8, 15))
        self.assertEqual(c.status, "ok")
        self.assertIn("2026-08-14", c.detail)

    def test_warehouse_partial_newer_date_does_not_hide_stale_coverage(self) -> None:
        import duckdb

        wh = self.dir / "warehouse.duckdb"
        con = duckdb.connect(str(wh))
        con.execute("CREATE TABLE daily_bars (code TEXT, trade_date DATE)")
        con.executemany(
            "INSERT INTO daily_bars VALUES (?, ?)",
            [(f"0000{index:02d}", date(2026, 8, 13)) for index in range(10)]
            + [("600000", date(2026, 8, 14))],
        )
        con.close()

        c = _MOD.check_warehouse(wh, date(2026, 8, 15))

        self.assertEqual(c.status, "fail")
        self.assertIn("2026-08-13", c.detail)
        self.assertIn("2026-08-14", c.detail)

    def test_warehouse_corrupt_fails(self) -> None:
        wh = self.dir / "warehouse.duckdb"
        wh.write_text("not a duckdb", encoding="utf-8")
        c = _MOD.check_warehouse(wh, date(2026, 8, 15))
        self.assertEqual(c.status, "fail")
        self.assertIn("读取失败", c.detail)

    def test_warehouse_before_close_expects_previous_completed_day(self) -> None:
        wh = self.dir / "warehouse.duckdb"
        _make_warehouse(wh)
        with patch(
            "src.core.trading_calendar.get_effective_trading_date",
            return_value=date(2026, 8, 14),
        ) as effective_date:
            c = _MOD.check_warehouse(
                wh,
                date(2026, 8, 15),
                now=datetime(2026, 8, 15, 10, 0),
            )

        self.assertEqual(c.status, "ok")
        self.assertEqual(effective_date.call_args.kwargs["current_time"].hour, 10)

    def test_warehouse_after_close_expects_current_trading_day(self) -> None:
        wh = self.dir / "warehouse.duckdb"
        _make_warehouse(wh)
        with patch(
            "src.core.trading_calendar.get_effective_trading_date",
            return_value=date(2026, 8, 15),
        ):
            c = _MOD.check_warehouse(
                wh,
                date(2026, 8, 15),
                now=datetime(2026, 8, 15, 16, 0),
            )

        self.assertEqual(c.status, "fail")
        self.assertIn("2026-08-15", c.detail)

    # --- 台账文件 ---
    def test_ledger_stats_missing_tuning_missing_is_ok(self) -> None:
        c = _MOD.check_ledger(self.dir / "stats.json", self.dir / "tuning.json")
        self.assertEqual(c.status, "ok")
        self.assertIn("signal_stats 缺失", c.detail)
        self.assertIn("容错", c.detail)

    def test_ledger_stats_present(self) -> None:
        stats = self.dir / "stats.json"
        stats.write_text(json.dumps({"generated_at": "2026-08-15T10:00:00",
                                     "window": {"day_to": "2026-08-15"}}), encoding="utf-8")
        c = _MOD.check_ledger(stats, self.dir / "tuning.json")
        self.assertEqual(c.status, "ok")
        self.assertIn("signal_stats 存在", c.detail)

    # --- 盯盘池 ---
    def test_watch_pool_empty_warns(self) -> None:
        db = self.dir / "stock.db"
        _make_locked_db(db, active=0)
        c = _MOD.check_watch_pool(db)
        self.assertEqual(c.status, "warn")
        self.assertIn("必须传 codes", c.detail)

    def test_watch_pool_env_codes_ok(self) -> None:
        os.environ["INTRADAY_WATCH_CODES"] = "600519:贵州茅台,000001:平安银行"
        c = _MOD.check_watch_pool(self.dir / "no.db")
        self.assertEqual(c.status, "ok")
        self.assertIn("2 只", c.detail)

    def test_watch_pool_locked_active_ok(self) -> None:
        db = self.dir / "stock.db"
        _make_locked_db(db, active=3)
        c = _MOD.check_watch_pool(db)
        self.assertEqual(c.status, "ok")
        self.assertIn("3 只", c.detail)

    # --- 指数快照 ---
    def _snapshot(self, fetched_at: str, rows: list) -> Path:
        p = self.dir / "snapshot.json"
        p.write_text(json.dumps({"fetched_at": fetched_at, "regions": {"cn": rows}}),
                     encoding="utf-8")
        return p

    def test_snapshot_ok(self) -> None:
        p = self._snapshot("2026-08-15T10:00:00", [
            {"code": "sh000001", "name": "上证指数", "current": 3927.17},
            {"code": "sz399001", "name": "深证成指", "current": 14354.3},
        ])
        c = _MOD.check_index_snapshot(p, datetime(2026, 8, 15, 14, 0, 0))
        self.assertEqual(c.status, "ok")
        self.assertIn("2 条有效指数行", c.detail)

    def test_snapshot_missing_fails(self) -> None:
        c = _MOD.check_index_snapshot(self.dir / "nope.json", datetime(2026, 8, 15, 14, 0, 0))
        self.assertEqual(c.status, "fail")
        self.assertIn("缺失", c.detail)

    def test_snapshot_stale_fails(self) -> None:
        p = self._snapshot("2026-08-10T10:00:00", [
            {"code": "sh000001", "name": "上证指数", "current": 3927.17},
        ])
        c = _MOD.check_index_snapshot(p, datetime(2026, 8, 15, 14, 0, 0))
        self.assertEqual(c.status, "fail")
        self.assertIn("超龄", c.detail)

    def test_snapshot_degenerate_rows_fails(self) -> None:
        p = self._snapshot("2026-08-15T10:00:00", [{"code": "sh000001"}])
        c = _MOD.check_index_snapshot(p, datetime(2026, 8, 15, 14, 0, 0))
        self.assertEqual(c.status, "fail")
        self.assertIn("无有效指数行", c.detail)

    def test_snapshot_corrupt_fails(self) -> None:
        p = self.dir / "snapshot.json"
        p.write_text("{broken", encoding="utf-8")
        c = _MOD.check_index_snapshot(p, datetime(2026, 8, 15, 14, 0, 0))
        self.assertEqual(c.status, "fail")
        self.assertIn("损坏", c.detail)

    # --- 端口 ---
    def test_port_busy_warns(self) -> None:
        class _FakeSocket:
            def __init__(self, *a, **k):
                pass

            def settimeout(self, t):
                pass

            def connect_ex(self, addr):
                return 0

            def close(self):
                pass

        with patch.object(_MOD, "socket") as mock_socket:
            mock_socket.AF_INET = 2
            mock_socket.SOCK_STREAM = 1
            mock_socket.socket = _FakeSocket
            c = _MOD.check_port(8000)
        self.assertEqual(c.status, "warn")
        self.assertIn("占用", c.detail)

    def test_port_free_ok(self) -> None:
        class _FakeSocket:
            def __init__(self, *a, **k):
                pass

            def settimeout(self, t):
                pass

            def connect_ex(self, addr):
                return 111

            def close(self):
                pass

        with patch.object(_MOD, "socket") as mock_socket:
            mock_socket.AF_INET = 2
            mock_socket.SOCK_STREAM = 1
            mock_socket.socket = _FakeSocket
            c = _MOD.check_port(8000)
        self.assertEqual(c.status, "ok")

    # --- 信号表 ---
    def test_signal_table_ok(self) -> None:
        db = self.dir / "stock.db"
        _make_signal_table(db, list(_MOD.SIGNAL_TABLE_REQUIRED_COLUMNS) + ["id"])
        c = _MOD.check_signal_table(db)
        self.assertEqual(c.status, "ok")
        self.assertIn("迁移列齐备", c.detail)

    def test_signal_table_missing_columns_warns(self) -> None:
        db = self.dir / "stock.db"
        _make_signal_table(db, ["id", "code"])
        c = _MOD.check_signal_table(db)
        self.assertEqual(c.status, "warn")
        self.assertIn("缺迁移列", c.detail)
        self.assertIn("turnover_cross", c.detail)

    def test_signal_table_missing_fails(self) -> None:
        db = self.dir / "stock.db"
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE other (id TEXT)")
        con.close()
        c = _MOD.check_signal_table(db)
        self.assertEqual(c.status, "fail")
        self.assertIn("表缺失", c.detail)

    # --- 报告文件 ---
    def test_reports_ok(self) -> None:
        rd = self.dir / "reports"
        rd.mkdir()
        (rd / "market_review_20260814.md").write_text("# x", encoding="utf-8")
        c = _MOD.check_reports(rd)
        self.assertEqual(c.status, "ok")
        self.assertIn("20260814", c.detail)

    def test_reports_empty_warns(self) -> None:
        c = _MOD.check_reports(self.dir / "reports")
        self.assertEqual(c.status, "warn")

    # --- 渲染与退出码 ---
    def test_render_text_counts(self) -> None:
        checks = [
            _MOD.Check("a", "ok", "x"),
            _MOD.Check("b", "warn", "y"),
            _MOD.Check("c", "fail", "z"),
        ]
        text = _MOD.render_text(checks)
        self.assertIn("1 通过 / 1 警告 / 1 阻断", text)
        self.assertIn("存在阻断项", text)

    def test_main_exit_code_fail(self) -> None:
        rc = _MOD.main(["--db", str(self.dir / "no.db"),
                        "--warehouse", str(self.dir / "no.duckdb"),
                        "--snapshot", str(self.dir / "no.json")])
        self.assertEqual(rc, 1)

    def test_main_exit_code_ok_and_json(self) -> None:
        wh = self.dir / "warehouse.duckdb"
        _make_warehouse(wh)
        db = self.dir / "stock.db"
        _make_signal_table(db, list(_MOD.SIGNAL_TABLE_REQUIRED_COLUMNS) + ["id"])
        snap = self.dir / "snapshot.json"
        snap.write_text(json.dumps({
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "regions": {"cn": [{"code": "sh000001", "name": "上证指数", "current": 3927.17}]},
        }), encoding="utf-8")
        stats = self.dir / "stats.json"
        stats.write_text(json.dumps({"generated_at": "2026-08-15T10:00:00",
                                     "window": {"day_to": "2026-08-15"}}), encoding="utf-8")
        out_json = self.dir / "out.json"
        with patch(
            "src.core.trading_calendar.get_effective_trading_date",
            return_value=date(2026, 8, 14),
        ):
            rc = _MOD.main(["--db", str(db), "--warehouse", str(wh),
                            "--snapshot", str(snap), "--stats", str(stats),
                            "--tuning", str(self.dir / "tuning.json"),
                            "--reports-dir", str(self.dir / "reports"),
                            "--json", str(out_json)])
        self.assertEqual(rc, 0)
        self.assertTrue(out_json.exists())
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertTrue(data["checks"])


if __name__ == "__main__":
    unittest.main()
