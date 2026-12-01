# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 B4，#2625）：Tushare quote/index/stats/sector/chip fallback 加固回归。

核心语义：
- 缺失/损坏的关键行情字段不再伪造 0 值，fail closed 交由备用数据源补全；
- 真实停牌行（amount=0 或价格+成交额全空）跳过，活跃/损坏行校验失败整批返回 None；
- 指数取数窗口 20 天（覆盖长假）并按期望交易日门控陈旧数据。
"""
import sys
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pandas as pd

from data_provider.tushare_fetcher import TushareFetcher


def _make_fetcher() -> TushareFetcher:
    with patch.object(TushareFetcher, "_init_api", return_value=None):
        fetcher = TushareFetcher()
    fetcher._api = MagicMock()
    fetcher.priority = 2
    return fetcher


class CalcMarketStatsGuardTestCase(unittest.TestCase):
    """_calc_market_stats: 停牌跳过 / 损坏行 fail closed。"""

    def test_missing_required_columns_returns_none(self):
        stats = TushareFetcher._calc_market_stats(
            None, pd.DataFrame([{"ts_code": "600519.SH", "close": 1.0}])
        )
        self.assertIsNone(stats)

    def test_suspended_rows_skipped_and_total_amount_counts_valid_rows_only(self):
        df = pd.DataFrame(
            [
                {"ts_code": "600519.SH", "name": "贵州茅台", "close": 1520.0, "pre_close": 1500.0, "amount": 1000.0},
                {"ts_code": "300750.SZ", "name": "宁德时代", "close": "", "pre_close": "-", "amount": 0.0},
                {"ts_code": "000002.SZ", "name": "万科A", "close": "", "pre_close": "", "amount": None},
                {"ts_code": "000001.SZ", "name": "平安银行", "close": 9.9, "pre_close": 11.0, "amount": 500.0},
            ]
        )
        stats = TushareFetcher._calc_market_stats(None, df)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["up_count"], 1)
        self.assertEqual(stats["down_count"], 1)
        self.assertEqual(stats["limit_down_count"], 1)
        self.assertAlmostEqual(stats["total_amount"], 1500.0 / 1e8)

    def test_active_row_missing_identity_fails_closed(self):
        df = pd.DataFrame(
            [
                {"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": 1000.0},
                {"ts_code": "000002.SZ", "close": 9.0, "pre_close": 10.0, "amount": 200.0},
            ]
        )
        # 名称缺失（未 merge stock_basic）→ 活跃行无身份，fail closed
        self.assertIsNone(TushareFetcher._calc_market_stats(None, df))

    def test_corrupt_active_row_fails_closed(self):
        df = pd.DataFrame(
            [
                {"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": 1000.0},
                {"ts_code": "300750.SZ", "close": "--", "pre_close": 200.0, "amount": 500.0},
            ]
        )
        self.assertIsNone(TushareFetcher._calc_market_stats(None, df))

    def test_all_invalid_prices_return_none(self):
        df = pd.DataFrame(
            [{"ts_code": "300750.SZ", "close": "", "pre_close": "--", "amount": 500.0}]
        )
        self.assertIsNone(TushareFetcher._calc_market_stats(None, df))

    def test_non_finite_amount_fails_closed(self):
        df = pd.DataFrame(
            [{"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": float("inf")}]
        )
        self.assertIsNone(TushareFetcher._calc_market_stats(None, df))


class ComputeCyqMetricsGuardTestCase(unittest.TestCase):
    """compute_cyq_metrics: 输入验证 raise ValueError，不再产出 NaN 筹码。"""

    def _valid_df(self) -> pd.DataFrame:
        return pd.DataFrame({"price": [9.0, 10.0, 11.0], "percent": [20.0, 50.0, 30.0]})

    def test_missing_columns_raise(self):
        with self.assertRaisesRegex(ValueError, "price/percent"):
            TushareFetcher.compute_cyq_metrics(None, pd.DataFrame({"price": [1.0]}), 10.0)
        with self.assertRaisesRegex(ValueError, "price/percent"):
            TushareFetcher.compute_cyq_metrics(None, pd.DataFrame(), 10.0)

    def test_invalid_rows_raise(self):
        with self.assertRaisesRegex(ValueError, "invalid price or percent"):
            TushareFetcher.compute_cyq_metrics(
                None, pd.DataFrame({"price": [10.0, None], "percent": [5.0, 95.0]}), 10.0
            )
        with self.assertRaisesRegex(ValueError, "invalid price or percent"):
            TushareFetcher.compute_cyq_metrics(
                None, pd.DataFrame({"price": [-1.0], "percent": [100.0]}), 10.0
            )
        with self.assertRaisesRegex(ValueError, "invalid price or percent"):
            TushareFetcher.compute_cyq_metrics(
                None, pd.DataFrame({"price": [10.0], "percent": [float("nan")]}), 10.0
            )

    def test_zero_total_percent_raises(self):
        with self.assertRaisesRegex(ValueError, "non-positive total percent"):
            TushareFetcher.compute_cyq_metrics(
                None, pd.DataFrame({"price": [10.0], "percent": [0.0]}), 10.0
            )

    def test_valid_data_still_computes(self):
        metrics = TushareFetcher.compute_cyq_metrics(None, self._valid_df(), 10.0)
        self.assertEqual(metrics["获利比例"], 0.7)
        self.assertAlmostEqual(metrics["平均成本"], 10.1, places=3)


class GetMainIndicesGateTestCase(unittest.TestCase):
    """get_main_indices: 20 天窗口 + 期望交易日门控陈旧行。"""

    def test_stale_trade_dates_are_gated(self):
        fetcher = _make_fetcher()

        def index_daily_side_effect(*, ts_code: str, start_date: str, end_date: str):
            self.assertEqual(start_date, "20260918")
            self.assertEqual(end_date, "20261008")
            if ts_code != "000001.SH":
                return pd.DataFrame()
            return pd.DataFrame(
                [
                    {
                        "trade_date": "20260929",
                        "close": 3100.0,
                        "pre_close": 3080.0,
                        "change": 20.0,
                        "pct_chg": 0.65,
                        "open": 3085.0,
                        "high": 3110.0,
                        "low": 3080.0,
                        "vol": 100.0,
                        "amount": 50.0,
                    },
                    {
                        "trade_date": "20260930",
                        "close": 3336.5,
                        "pre_close": 3100.0,
                        "change": 236.5,
                        "pct_chg": 7.63,
                        "open": 3200.0,
                        "high": 3350.0,
                        "low": 3190.0,
                        "vol": 200.0,
                        "amount": None,
                    },
                ]
            )

        fetcher._api.index_daily.side_effect = index_daily_side_effect

        with patch.object(
            fetcher, "_get_china_now", return_value=datetime(2026, 10, 8, 10, 0)
        ), patch.object(
            fetcher,
            "_resolve_expected_cn_index_date",
            return_value=date(2026, 9, 30),
        ), patch.object(fetcher, "_check_rate_limit"):
            indices = fetcher.get_main_indices("cn")

        self.assertIsNotNone(indices)
        self.assertEqual(len(indices), 1)
        self.assertEqual(indices[0]["code"], "000001")
        self.assertEqual(indices[0]["current"], 3336.5)
        self.assertEqual(indices[0]["amount"], 0.0)


class GetMarketStatsGuardTestCase(unittest.TestCase):
    """get_market_stats daily 分支：取数守卫与 fail closed。"""

    def _prepare(self, fetcher: TushareFetcher) -> None:
        fetcher._api.trade_cal.return_value = pd.DataFrame(
            {"cal_date": ["20260317", "20260316"], "is_open": [1, 1]}
        )
        fetcher._api.rt_k.return_value = pd.DataFrame()

    def test_empty_daily_returns_none_without_stock_basic_query(self):
        fetcher = _make_fetcher()
        self._prepare(fetcher)
        fetcher._api.daily.return_value = pd.DataFrame()
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 20, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            self.assertIsNone(fetcher.get_market_stats())
        self.assertEqual(fetcher._api.stock_basic.call_count, 0)

    def test_partial_stock_basic_fails_closed_for_active_rows(self):
        fetcher = _make_fetcher()
        self._prepare(fetcher)
        fetcher._api.daily.return_value = pd.DataFrame(
            [
                {"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": 1000.0},
                {"ts_code": "000002.SZ", "close": 9.0, "pre_close": 10.0, "amount": 200.0},
            ]
        )
        fetcher._api.stock_basic.return_value = pd.DataFrame(
            [{"ts_code": "600519.SH", "name": "贵州茅台"}]
        )
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 20, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            self.assertIsNone(fetcher.get_market_stats())

    def test_empty_stock_basic_fails_open_to_backup_source(self):
        fetcher = _make_fetcher()
        self._prepare(fetcher)
        fetcher._api.daily.return_value = pd.DataFrame(
            [{"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": 1000.0}]
        )
        fetcher._api.stock_basic.return_value = pd.DataFrame()
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 20, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            self.assertIsNone(fetcher.get_market_stats())

    def test_corrupt_amount_preserved_as_raw_and_fails_closed(self):
        fetcher = _make_fetcher()
        self._prepare(fetcher)
        fetcher._api.daily.return_value = pd.DataFrame(
            [{"ts_code": "600519.SH", "close": 1520.0, "pre_close": 1500.0, "amount": "bad"}]
        )
        fetcher._api.stock_basic.return_value = pd.DataFrame(
            [{"ts_code": "600519.SH", "name": "贵州茅台"}]
        )
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 20, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            self.assertIsNone(fetcher.get_market_stats())


class GetSectorRankingsGuardTestCase(unittest.TestCase):
    """get_sector_rankings: 全无效数据回落到 None 而非空榜单。"""

    def test_ths_invalid_falls_back_to_dc(self):
        fetcher = _make_fetcher()
        fetcher._api.trade_cal.return_value = pd.DataFrame(
            {"cal_date": ["20260317", "20260316"], "is_open": [1, 1]}
        )
        fetcher._api.moneyflow_ind_ths.return_value = pd.DataFrame(
            {"industry": ["AI"], "pct_change": [None]}
        )
        fetcher._api.moneyflow_ind_dc.return_value = pd.DataFrame(
            {
                "content_type": ["行业", "概念"],
                "name": ["半导体", "忽略概念"],
                "pct_change": [2.4, 9.9],
            }
        )
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 16, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            ranked = fetcher.get_sector_rankings(n=1)

        self.assertEqual(
            ranked,
            ([{"name": "半导体", "change_pct": 2.4}], [{"name": "半导体", "change_pct": 2.4}]),
        )

    def test_dc_filtered_empty_returns_none(self):
        fetcher = _make_fetcher()
        fetcher._api.trade_cal.return_value = pd.DataFrame(
            {"cal_date": ["20260317", "20260316"], "is_open": [1, 1]}
        )
        fetcher._api.moneyflow_ind_ths.return_value = pd.DataFrame()
        fetcher._api.moneyflow_ind_dc.return_value = pd.DataFrame(
            {"content_type": ["概念"], "name": ["忽略概念"], "pct_change": [5.0]}
        )
        with patch.object(fetcher, "_get_china_now", return_value=datetime(2026, 3, 17, 16, 0)), \
                patch.object(fetcher, "_check_rate_limit"):
            self.assertIsNone(fetcher.get_sector_rankings(n=1))


class LegacyQuoteFailClosedTestCase(unittest.TestCase):
    """旧版实时行情：缺价/缺昨收不伪造 0 涨跌幅。"""

    @patch.dict(sys.modules, {"tushare": MagicMock()})
    def test_missing_pre_close_returns_none(self):
        fetcher = _make_fetcher()
        fetcher._api.quotation.side_effect = Exception("quota")

        tushare_module = sys.modules["tushare"]
        tushare_module.get_realtime_quotes.return_value = pd.DataFrame(
            [
                {
                    "name": "平安银行",
                    "price": "10.94",
                    "pre_close": None,
                    "volume": "-",
                    "amount": None,
                    "high": "11.00",
                    "low": "10.80",
                    "open": "10.90",
                }
            ]
        )

        with patch.object(
            fetcher, "_get_legacy_realtime_symbol", return_value="000001"
        ), patch.object(fetcher, "_check_rate_limit"):
            quote = fetcher.get_realtime_quote("000001")

        self.assertIsNone(quote)

    @patch.dict(sys.modules, {"tushare": MagicMock()})
    def test_blank_volume_yields_none_volume_and_empty_name_is_tolerated(self):
        fetcher = _make_fetcher()
        fetcher._api.quotation.side_effect = Exception("quota")

        tushare_module = sys.modules["tushare"]
        tushare_module.get_realtime_quotes.return_value = pd.DataFrame(
            [
                {
                    "name": None,
                    "price": "10.94",
                    "pre_close": "10.88",
                    "volume": "-",
                    "amount": None,
                    "high": "11.00",
                    "low": "10.80",
                    "open": "10.90",
                }
            ]
        )

        with patch.object(
            fetcher, "_get_legacy_realtime_symbol", return_value="000001"
        ), patch.object(fetcher, "_check_rate_limit"):
            quote = fetcher.get_realtime_quote("000001")

        self.assertIsNotNone(quote)
        self.assertIsNone(quote.volume)
        self.assertIsNone(quote.amount)
        self.assertEqual(quote.name, "")


class GetTradeDatesGuardTestCase(unittest.TestCase):
    """_get_trade_dates: 接口返回非 DataFrame/缺列时清空缓存并返回 []。"""

    def test_non_dataframe_returns_empty(self):
        fetcher = _make_fetcher()
        fetcher._api.trade_cal.return_value = "oops"
        with patch.object(fetcher, "_check_rate_limit"):
            self.assertEqual(fetcher._get_trade_dates("20260317"), [])

    def test_missing_is_open_column_returns_empty(self):
        fetcher = _make_fetcher()
        fetcher._api.trade_cal.return_value = pd.DataFrame({"cal_date": ["20260317"]})
        with patch.object(fetcher, "_check_rate_limit"):
            self.assertEqual(fetcher._get_trade_dates("20260317"), [])
        self.assertEqual(fetcher.date_list, [])


if __name__ == "__main__":
    unittest.main()
