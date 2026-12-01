# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D2，#2606）：带沪深京交易所标记的 A 股 CN 假日过滤。

原缺陷：STOCK_LIST 里的 ``600519.SH`` / ``SH600519`` / ``sz000001`` 未经
规范化进入交易日过滤，``get_market_for_stock`` 判市场未知 → fail-open 保留，
CN 假日照跑。修复：严格校验通过的有效 SH/SZ/BJ 标记映射 market=cn；无效
标记（``00700.SH`` / ``SH00700`` / ``600519.BJ``）保持 fail-open。
"""
import unittest

from src.core.analysis_orchestration import _compute_trading_day_filter
from src.services.stock_code_utils import cn_exchange_market


class TestCnExchangeMarket(unittest.TestCase):
    def test_valid_exchange_markers_map_to_cn(self):
        for code in ("600519.SH", "SH600519", "000001.SZ", "sz000001", "BJ920748", "600519.SS", "SH.600519"):
            self.assertEqual(cn_exchange_market(code), "cn", code)

    def test_invalid_exchange_markers_stay_fail_open(self):
        for code in ("00700.SH", "600519.BJ", "SH00700", "BJ600519", "000001.SH"):
            self.assertIsNone(cn_exchange_market(code), code)

    def test_non_marker_codes_return_none(self):
        for code in ("600519", "AAPL", "00700.HK", "", None):
            self.assertIsNone(cn_exchange_market(code), code)


class TestTradingDayFilterExchangeMarkers(unittest.TestCase):
    def _make_config_args(self):
        config = unittest.mock.MagicMock()
        config.trading_day_check_enabled = True
        config.market_review_enabled = False
        args = unittest.mock.MagicMock()
        args.force_run = False
        args.no_market_review = True
        return config, args

    def test_exchange_marked_a_shares_are_filtered_on_cn_holiday(self):
        import unittest.mock as _m
        config, args = self._make_config_args()

        with _m.patch("src.core.trading_calendar.get_open_markets_today", return_value={"us"}):
            filtered, region, skip = _compute_trading_day_filter(config, args, ["600519.SH", "SH600519"])

        self.assertEqual(filtered, [])
        self.assertTrue(skip)

    def test_invalid_markers_stay_fail_open_on_cn_holiday(self):
        import unittest.mock as _m
        config, args = self._make_config_args()

        with _m.patch("src.core.trading_calendar.get_open_markets_today", return_value={"us"}):
            filtered, _, _ = _compute_trading_day_filter(config, args, ["00700.SH", "600519.BJ"])

        # 无效标记 fail-open 保留（数据校验层继续上报）
        self.assertEqual(filtered, ["00700.SH", "600519.BJ"])


if __name__ == "__main__":
    unittest.main()
