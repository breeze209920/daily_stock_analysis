# -*- coding: utf-8 -*-
"""市场统计口径对齐（日线仓库锚点）单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src.services.market_stats_alignment import (
    OLD_LISTING_ORDINAL,
    align_market_stats,
    compute_warehouse_market_stats,
    limit_count_sql,
    limit_pct_for_code,
    listing_tables_available,
    sync_listing_dates,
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


def _build_warehouse_bars(path: Path, bars: dict) -> None:
    """按 code → [(trade_date, pct_chg), ...] 构造多交易日 daily_bars。

    amount 固定 1e9：豁免窗口（创业板/科创板前 5 日、北交所首日）需要同一只标的
    的多根 K 线才能体现「第 N 根起恢复计数」。
    """
    import duckdb
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE daily_bars (
        code VARCHAR NOT NULL, trade_date DATE NOT NULL,
        pct_chg DOUBLE, amount DOUBLE, PRIMARY KEY (code, trade_date))""")
    rows = [
        (code, d, pct, 1.0e9)
        for code, series in bars.items()
        for d, pct in series
    ]
    con.executemany(
        "INSERT INTO daily_bars (code, trade_date, pct_chg, amount) VALUES (?, ?, ?, ?)",
        rows,
    )
    con.close()


def _as_date(value):
    """测试用：把 "YYYY-MM-DD" 字符串统一转成 date。"""
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _build_listing_tables(path: Path, dates: tuple, listings: list) -> None:
    """建 market_calendar / stock_listing_dates 两张上市日辅助表。

    dates：交易日序列（ordinal 从 1 起连续）；
    listings：(code, listing_date, listing_ordinal) 三元组序列。
    """
    import duckdb
    con = duckdb.connect(str(path))
    con.execute(
        "CREATE TABLE market_calendar "
        "(ordinal INTEGER PRIMARY KEY, trade_date DATE UNIQUE)"
    )
    con.executemany(
        "INSERT INTO market_calendar (ordinal, trade_date) VALUES (?, ?)",
        [(i + 1, _as_date(d)) for i, d in enumerate(dates)],
    )
    con.execute(
        "CREATE TABLE stock_listing_dates (code VARCHAR PRIMARY KEY, "
        "listing_date DATE, listing_ordinal INTEGER, source VARCHAR, updated_at TIMESTAMP)"
    )
    con.executemany(
        "INSERT INTO stock_listing_dates "
        "(code, listing_date, listing_ordinal, source, updated_at) "
        "VALUES (?, ?, ?, 'exchange', TIMESTAMP '2026-01-01 00:00:00')",
        [(code, listing_date, ordinal) for code, listing_date, ordinal in listings],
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
        # 新上市无涨跌幅期豁免口径：fixture 里每只标的都只有 1 根 K 线（seq=1），
        # 创业板 300750（seq<=5）、科创板 688981（seq<=5）、北交所 830001（seq<=1）
        # 当日的涨跌幅不再计入涨跌停；只有主板 600519 / 000001 计数。
        self.assertEqual(stats["limit_up"], 1)    # 仅 600519
        self.assertEqual(stats["limit_down"], 1)  # 仅 000001
        self.assertEqual(stats["limit_diff"], 0)
        self.assertAlmostEqual(stats["total_amount_yi"], 7 * 1e9 / 1e8)
        self.assertEqual(stats["amount_coverage"], 1.0)

    def test_new_listing_exemption_skips_main_board(self) -> None:
        """豁免只对创业板/科创板前 5 日、北交所首日生效：主板 K 线再短也照常计数。"""
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {
                "600519": [("2026-08-13", 1.0), ("2026-08-14", 9.95)],     # 主板涨停
                "000001": [("2026-08-13", -1.0), ("2026-08-14", -10.05)],  # 主板跌停
                # 北交所只在首日豁免，第 2 根 K 线已恢复正常计数（含 30% 板阈值）
                "830001": [("2026-08-13", 1.0), ("2026-08-14", 29.95)],
            })
            stats = compute_warehouse_market_stats("2026-08-14", warehouse_path=wh)
        self.assertEqual(stats["n"], 3)
        self.assertEqual(stats["limit_up"], 2)    # 600519 + 830001
        self.assertEqual(stats["limit_down"], 1)  # 000001

    def test_gem_star_exempts_first_5_trading_days_only(self) -> None:
        """创业板上市后前 5 个交易日不计涨跌停，第 6 个交易日起恢复正常计数。"""
        days = ["2026-08-10", "2026-08-11", "2026-08-12",
                "2026-08-13", "2026-08-14", "2026-08-17"]
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"300750": [(d, 19.95) for d in days]})
            early = [compute_warehouse_market_stats(d, warehouse_path=wh) for d in days[:5]]
            sixth = compute_warehouse_market_stats(days[5], warehouse_path=wh)
        self.assertTrue(all(s["limit_up"] == 0 for s in early))  # seq<=5 豁免
        self.assertEqual(sixth["limit_up"], 1)                   # seq=6 恢复计数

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
        # 同上有新股豁免：仓库里各标的仅 1 根 K 线，创业板/科创板/北交所当日不计涨跌停
        self.assertEqual(out["limit_up_count"], 1)
        self.assertEqual(out["limit_down_count"], 1)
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


class ListingDateAlignmentTestCase(unittest.TestCase):
    """按真实上市日豁免（B 段）：辅助表存在时走新口径。"""

    def test_limit_count_sql_switches_exemption_source(self) -> None:
        """新口径引用上市日辅助表且不再按 K 线根数排序；旧口径仍按 row_number。"""
        aligned = limit_count_sql()
        legacy = limit_count_sql(align_listing_dates=False)
        self.assertIn("stock_listing_dates", aligned)
        self.assertIn("market_calendar", aligned)
        self.assertNotIn("row_number()", aligned)
        self.assertIn("row_number()", legacy)

    def test_old_stock_counted_despite_short_warehouse_history(self) -> None:
        """老股（真实上市日远早于仓库起点）在仓库里只有 3 根 K 线也必须计入涨停。"""
        days = ("2026-08-10", "2026-08-11", "2026-08-12")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"300750": [(d, 19.95) for d in days]})
            _build_listing_tables(wh, days, [("300750", "2018-05-08", OLD_LISTING_ORDINAL)])
            new = compute_warehouse_market_stats("2026-08-10", warehouse_path=wh)
            legacy = compute_warehouse_market_stats(
                "2026-08-10", warehouse_path=wh, align_listing_dates=False
            )
        self.assertEqual(new["limit_up"], 1)     # 新口径：老股计入涨停
        self.assertEqual(legacy["limit_up"], 0)  # 旧口径：仓库首根 K 线被误豁免

    def test_real_new_stock_exempts_first_5_trading_days(self) -> None:
        """真新股（上市日 = 仓库第 1 根 K 线）：前 5 个交易日不计，第 6 个交易日起计入。"""
        days = ("2026-08-10", "2026-08-11", "2026-08-12",
                "2026-08-13", "2026-08-14", "2026-08-17")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"300750": [(d, 19.95) for d in days]})
            _build_listing_tables(wh, days, [("300750", days[0], 1)])
            early = [compute_warehouse_market_stats(d, warehouse_path=wh) for d in days[:5]]
            sixth = compute_warehouse_market_stats(days[5], warehouse_path=wh)
        self.assertTrue(all(s["limit_up"] == 0 for s in early))
        self.assertEqual(sixth["limit_up"], 1)

    def test_bse_exempts_listing_day_only(self) -> None:
        """北交所仅上市首日豁免，第 2 个交易日按 ±29.9 计。"""
        days = ("2026-08-10", "2026-08-11")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"830001": [(days[0], -29.95), (days[1], 29.95)]})
            _build_listing_tables(wh, days, [("830001", days[0], 1)])
            first = compute_warehouse_market_stats(days[0], warehouse_path=wh)
            second = compute_warehouse_market_stats(days[1], warehouse_path=wh)
        self.assertEqual(first["limit_down"], 0)  # 上市首日豁免
        self.assertEqual(second["limit_up"], 1)   # 第 2 个交易日起恢复计数

    def test_unknown_listing_date_not_exempt(self) -> None:
        """上市日未知（stock_listing_dates 里没有该 code）→ 不豁免。"""
        days = ("2026-08-10", "2026-08-11")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"300750": [(d, 19.95) for d in days]})
            # 辅助表存在但只收录 600519，300750 上市日未知
            _build_listing_tables(wh, days, [("600519", "1999-11-10", OLD_LISTING_ORDINAL)])
            stats = compute_warehouse_market_stats(days[0], warehouse_path=wh)
        self.assertEqual(stats["limit_up"], 1)

    def test_missing_tables_degrade_to_legacy(self) -> None:
        """辅助表不存在 → compute_warehouse_market_stats 降级旧口径且不报错。"""
        days = ("2026-08-10", "2026-08-11")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {"300750": [(d, 19.95) for d in days]})
            degraded = compute_warehouse_market_stats(days[0], warehouse_path=wh)
            legacy = compute_warehouse_market_stats(
                days[0], warehouse_path=wh, align_listing_dates=False
            )
            import duckdb
            con = duckdb.connect(str(wh), read_only=True)
            available = listing_tables_available(con)
            con.close()
        self.assertFalse(available)
        self.assertEqual(degraded["limit_up"], legacy["limit_up"])
        self.assertEqual(degraded["limit_up"], 0)  # 旧口径：第 1 根 K 线豁免

    def test_main_board_unaffected_by_listing_alignment(self) -> None:
        """主板标的（600xxx/000xxx）在两种口径下均不受豁免影响。"""
        days = ("2026-08-10", "2026-08-11", "2026-08-12")
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, {
                "600519": [(days[0], 9.95), (days[1], 9.95), (days[2], 9.95)],
                "000001": [(days[0], -10.05), (days[1], -10.05), (days[2], -10.05)],
            })
            _build_listing_tables(wh, days, [
                ("600519", days[0], 1),   # 即便按真新股口径，主板也不豁免
                ("000001", "1999-11-10", OLD_LISTING_ORDINAL),
            ])
            new = compute_warehouse_market_stats(days[0], warehouse_path=wh)
            legacy = compute_warehouse_market_stats(
                days[0], warehouse_path=wh, align_listing_dates=False
            )
        self.assertEqual(new["limit_up"], 1)
        self.assertEqual(new["limit_down"], 1)
        self.assertEqual(legacy["limit_up"], 1)
        self.assertEqual(legacy["limit_down"], 1)


class SyncListingDatesTestCase(unittest.TestCase):
    """sync_listing_dates：日历 ordinal / 上市日映射 / 幂等 / 名录为空不清空。"""

    _BARS = {"600519": [("2026-08-13", 1.0), ("2026-08-14", 1.0), ("2026-08-17", 1.0)]}

    @staticmethod
    def _read_back(path: Path):
        import duckdb
        con = duckdb.connect(str(path), read_only=True)
        try:
            calendar = con.execute(
                "SELECT ordinal, trade_date FROM market_calendar ORDER BY ordinal"
            ).fetchall()
            rows = {
                str(r[0]): (r[1], r[2])
                for r in con.execute(
                    "SELECT code, listing_date, listing_ordinal FROM stock_listing_dates"
                ).fetchall()
            }
        finally:
            con.close()
        return calendar, rows

    def test_calendar_ordinal_contiguous_and_listing_date_mapping(self) -> None:
        """日历 ordinal 连续；上市日非交易日时取其后第一个交易日。"""
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, self._BARS)
            result = sync_listing_dates(wh, listings=[
                {"code": "300001", "listing_date": date(2026, 8, 14), "market": "sz"},
                # 2026-08-15 是周六 → 取其后第一个交易日 2026-08-17（第 3 个 ordinal）
                {"code": "830001", "listing_date": date(2026, 8, 15), "market": "bj"},
                # 远早于仓库起点 → 哨兵序号（永不落入豁免窗口）
                {"code": "600000", "listing_date": date(1999, 11, 10), "market": "sh"},
                {"code": "bad", "listing_date": None, "market": "sh"},  # 非法行被跳过
            ])
            calendar, rows = self._read_back(wh)
        self.assertEqual([c[0] for c in calendar], [1, 2, 3])
        self.assertEqual(result["calendar_days"], 3)
        self.assertEqual(result["listing_rows"], 3)
        self.assertEqual(rows["300001"][1], 2)
        self.assertEqual(rows["830001"][1], 3)
        self.assertEqual(rows["600000"][1], OLD_LISTING_ORDINAL)
        self.assertNotIn("bad", rows)

    def test_sync_is_idempotent(self) -> None:
        listings = [{"code": "300001", "listing_date": date(2026, 8, 14), "market": "sz"}]
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, self._BARS)
            first = sync_listing_dates(wh, listings=list(listings))
            second = sync_listing_dates(wh, listings=list(listings))
            _, rows = self._read_back(wh)
        self.assertEqual(first["changed"], 1)
        self.assertEqual(second["changed"], 0)   # 幂等：无变化
        self.assertEqual(second["listing_rows"], 1)
        self.assertEqual(len(rows), 1)

    def test_sync_keeps_existing_rows_when_listings_unavailable(self) -> None:
        """akshare 名录不可用/为空 → 保留既有数据（只 warning，不清空）。"""
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, self._BARS)
            sync_listing_dates(wh, listings=[
                {"code": "300001", "listing_date": date(2026, 8, 14), "market": "sz"},
            ])
            with patch(
                "src.services.market_stats_alignment._load_exchange_listings",
                return_value=([], {"akshare": {"ok": False}}),
            ):
                result = sync_listing_dates(wh)
            _, rows = self._read_back(wh)
        self.assertFalse(result["listings_ok"])
        self.assertEqual(result["listing_rows"], 1)
        self.assertEqual(result["changed"], 0)
        self.assertEqual(set(rows), {"300001"})

    def test_sync_rebuilds_calendar_after_new_bars(self) -> None:
        """日线回补更早的 K 线后重跑：日历与上市日序号一起更新。"""
        with tempfile.TemporaryDirectory() as td:
            wh = Path(td) / "wh.duckdb"
            _build_warehouse_bars(wh, self._BARS)
            listings = [{"code": "300001", "listing_date": date(2026, 8, 14), "market": "sz"}]
            first = sync_listing_dates(wh, listings=list(listings))
            import duckdb
            con = duckdb.connect(str(wh))
            con.execute(
                "INSERT INTO daily_bars (code, trade_date, pct_chg, amount) "
                "VALUES ('600519', DATE '2026-08-12', 1.0, 1.0e9)"
            )
            con.close()
            second = sync_listing_dates(wh, listings=list(listings))
            calendar, rows = self._read_back(wh)
        self.assertEqual(first["calendar_days"], 3)
        self.assertEqual(second["calendar_days"], 4)
        self.assertEqual([c[0] for c in calendar], [1, 2, 3, 4])
        self.assertEqual(rows["300001"][1], 3)  # 回补 08-12 后 08-14 成为第 3 个交易日


if __name__ == "__main__":
    unittest.main()
