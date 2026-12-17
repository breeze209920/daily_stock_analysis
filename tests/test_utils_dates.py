# -*- coding: utf-8 -*-
"""共用日期工具 as_date 的等价性测试。

对应整改：market_stats_alignment / new_stock_service 两份逐字相同的 ``_as_date``
归拢到 ``src.utils.dates.as_date``。本测试锁定原实现的全部语义分支，保证委托后
行为零变化。
"""

from __future__ import annotations

from datetime import date, datetime
from unittest import TestCase

from src.utils.dates import as_date


class AsDateTest(TestCase):
    def test_none_returns_none(self):
        self.assertIsNone(as_date(None))

    def test_datetime_returns_date_part(self):
        self.assertEqual(as_date(datetime(2026, 12, 17, 15, 30, 12)), date(2026, 12, 17))

    def test_date_passthrough(self):
        value = date(2026, 12, 17)
        self.assertIs(as_date(value), value)

    def test_iso_string_with_time_suffix(self):
        # 取前 10 位，兼容 "YYYY-MM-DD HH:MM:SS" / ISO 串
        self.assertEqual(as_date("2026-12-17 09:30:00"), date(2026, 12, 17))
        self.assertEqual(as_date("2026-12-17T09:30:00Z"), date(2026, 12, 17))

    def test_invalid_values_return_none(self):
        for bad in ("", "not-a-date", "2026/12/17", 12345, object()):
            with self.subTest(bad=bad):
                self.assertIsNone(as_date(bad))

    def test_delegation_in_service_modules(self):
        """两个服务模块委托到同一实现，仍是模块级可调用的 _as_date。"""
        from src.services.market_stats_alignment import _as_date as msa_date
        from src.services.new_stock_service import _as_date as ns_date

        self.assertIs(msa_date, as_date)
        self.assertIs(ns_date, as_date)
        self.assertEqual(msa_date("2026-12-17"), date(2026, 12, 17))
        self.assertEqual(ns_date("2026-12-17"), date(2026, 12, 17))
