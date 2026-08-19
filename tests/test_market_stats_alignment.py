# -*- coding: utf-8 -*-
"""市场统计口径对齐（日线仓库锚点）单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.services.market_stats_alignment import (
    align_market_stats,
    compute_warehouse_market_stats,
    limit_count_sql,
    limit_pct_for_code,
)


def _build_warehouse(path: Path, dates: tuple = ("2026-08-14",)) -> None:
    """构造最小 daily_bars（含各板块代码，amount 覆盖可控）。"""
    import duckdb
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE daily_bars (
        code VARCHAR NOT NULL, trade_date DATE NOT NULL,
        pct_chg DOUBLE, amount DOUBLE, PRIMARY KEY (code, trade_date))""")
    # 主板 600519 +9.95（涨停） / 000001 -10.05（跌停）
    # 创业板 300750 +19.95（涨停） / 科创板 688981 -20.05（跌停）
    # 北交所 830001 +29.95（涨停） / 普通 600000 +2.0 / 300001 -1.0（平盘边界外）
    rows = [
        ("600519", dates[0], 9.95, 1.0e9),
        ("000001", dates[0], -10.05, 1.0e9),
        ("300750", dates[0], 19.95, 1.0e9),
        ("688981", dates[0], -20.05, 1.0e9),
        ("830001", dates[0], 29.95, 1.0e9),
        ("600000", dates[0], 2.0, 1.0e9),
        ("300001", dates[0], -1.0, 1.0e9),
    ]
    con.executemany(
        "INSERT INTO daily_bars (code, trade_date, pct_chg, amount) VALUES (?, ?, ?, ?)",
        rows,
    )
    con.close()


class MarketStatsAlignmentTestCase(unittest.TestCase):
    def test_limit_pct_for_code_boards(self) -> None:
        self.assertEqual(limit_pct_for_code("600519"), (9.9, -9.9))
        self.assertEqual(limit_pct_for_code("000001"), (9.9, -9.9))
        self.assertEqual(limit_pct_for_code("300750"), (19.9, -19.9))
        self.assertEqual(limit_pct_for_code("688981"), (19.9, -19.9))
        self.assertEqual(limit_pct_for_code("830001"), (29.9, -29.9))
        self.assertIn("limit_up", limit_count_sql())
        self.assertIn("limit_dn", limit_count_sql())

    def test_compute_warehouse_market_stats_exact_date(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            stats = compute_warehouse_market_stats("2026-08-14", warehouse_path=wh)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["date"], "2026-08-14")
        self.assertEqual(stats["n"], 7)
        # up: 600519 +9.95 / 300750 +19.95 / 830001 +29.95 / 600000 +2.0 → 4
        # down: 000001 / 688981 / 300001 → 3
        self.assertEqual(stats["up"], 4)
        self.assertEqual(stats["down"], 3)
        self.assertAlmostEqual(stats["up_ratio"], 4 / 7, places=6)
        self.assertEqual(stats["limit_up"], 3)   # 600519/300750/830001（含20%/30%板）
        self.assertEqual(stats["limit_down"], 2)  # 000001/688981（30%板 830001 未跌停）
        self.assertEqual(stats["limit_diff"], 1)
        self.assertAlmostEqual(stats["total_amount_yi"], 7 * 1e9 / 1e8)
        self.assertEqual(stats["amount_coverage"], 1.0)

    def test_compute_warehouse_market_stats_partial_amount(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            import duckdb
            con = duckdb.connect(str(wh))
            con.execute("UPDATE daily_bars SET amount = NULL WHERE code='600519'")
            con.close()
            stats = compute_warehouse_market_stats("2026-08-14", warehouse_path=wh)
        self.assertIsNotNone(stats)
        self.assertIsNone(stats["total_amount_yi"])  # 覆盖率不足 → 不可用
        self.assertLess(stats["amount_coverage"], 0.99)

    def test_compute_warehouse_market_stats_missing_date_and_latest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh, dates=("2026-08-13",))
            exact = compute_warehouse_market_stats("2026-08-14", warehouse_path=wh)
            self.assertIsNone(exact)  # 显式日期无数据 → None（不跨日对齐）
            latest = compute_warehouse_market_stats(warehouse_path=wh)
            self.assertEqual(latest["date"], "2026-08-13")
        self.assertIsNone(compute_warehouse_market_stats("2026-08-14",
                                                         warehouse_path=Path("/nonexistent.db")))

    def test_align_prefers_warehouse_when_date_exists(self) -> None:
        live = {"up_count": 5000, "down_count": 100, "flat_count": 20,
                "limit_up_count": 1, "limit_down_count": 100,
                "total_amount": 1.2e12}  # provider 元口径（明显错误单位）
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            out = align_market_stats(live, trade_date="2026-08-14", warehouse_path=wh)
        self.assertEqual(out["stats_source"], "warehouse")
        self.assertEqual(out["stats_consistency"], "aligned")
        self.assertEqual(out["up_count"], 4)
        self.assertEqual(out["down_count"], 3)
        self.assertEqual(out["flat_count"], 0)
        self.assertEqual(out["limit_up_count"], 3)
        self.assertEqual(out["limit_down_count"], 2)
        self.assertAlmostEqual(out["total_amount"], 70.0)  # 仓库亿口径覆盖错误单位
        cc = out["stats_cross_check"]
        self.assertAlmostEqual(cc["breadth_gap_pp"], (5000 / 5100 - 4 / 7) * 100, places=1)
        self.assertTrue(cc["comparable"])  # 仓库日期 == 目标日期

    def test_align_cross_check_marks_non_comparable_weekend(self) -> None:
        """周末补跑：仓库最后交易日 != 当日 → comparable=False，不判冲突。"""
        live = {"up_count": 5195, "down_count": 286, "flat_count": 0,
                "limit_up_count": 116, "limit_down_count": 7}
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            out = align_market_stats(live, trading_session=False, warehouse_path=wh)
        self.assertEqual(out["stats_source"], "warehouse")
        cc = out["stats_cross_check"]
        self.assertEqual(cc["date"], "2026-08-14")
        self.assertFalse(cc["comparable"])

    def test_align_keeps_live_during_trading_and_missing_warehouse(self) -> None:
        live = {"up_count": 1, "down_count": 2, "flat_count": 3, "total_amount": 10.0}
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            trading = align_market_stats(dict(live), trade_date="2026-08-14",
                                         trading_session=True, warehouse_path=wh)
            self.assertEqual(trading["stats_consistency"], "trading")
            self.assertEqual(trading["stats_source"], "live")
            self.assertEqual(trading["up_count"], 1)
            pending = align_market_stats(dict(live), trade_date="2026-08-13",
                                         warehouse_path=wh)
            # 指定日期仓库无数据 → 回退最近交易日（08-14）对齐，避免 live 失真
            self.assertEqual(pending["stats_consistency"], "aligned")
            self.assertEqual(pending["stats_source"], "warehouse")
            self.assertEqual(pending["up_count"], 4)
            self.assertFalse(pending["stats_cross_check"]["comparable"])

    def test_align_fallback_weekend_to_latest_warehouse_day(self) -> None:
        """周末（无仓库当日数据）→ 回退最近交易日对齐并标记不可比。"""
        live = {"up_count": 5195, "down_count": 286, "flat_count": 0,
                "limit_up_count": 116, "limit_down_count": 7}
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse(wh)
            out = align_market_stats(dict(live), trade_date="2026-08-15",
                                     trading_session=False, warehouse_path=wh)
        self.assertEqual(out["stats_source"], "warehouse")
        self.assertEqual(out["stats_consistency"], "aligned")
        self.assertEqual(out["up_count"], 4)  # 08-14 仓库口径
        self.assertEqual(out["down_count"], 3)
        self.assertFalse(out["stats_cross_check"]["comparable"])


if __name__ == "__main__":
    unittest.main()
