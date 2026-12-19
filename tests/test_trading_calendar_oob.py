# -*- coding: utf-8 -*-
"""交易日历越界（DateOutOfBounds）降级的回归测试。

背景：exchange-calendars 的 XSHG 节假日数据只录到某年（如 2026），
跨年预测未来目标日（如 2027-01-01 元旦）时 is_session 抛 DateOutOfBounds。
旧降级只做 weekday()<5，会把周五的元旦误判为交易日，导致预测时间戳错位。

本测试用真实的 exchange-calendars 库验证：
1. 越界的已知公历固定假日（元旦/劳动节/国庆）必须判为非交易日；
2. 越界的普通工作日仍判为交易日（不能过度收紧为全 False）；
3. 周末仍为非交易日；
4. 日历范围内的日期行为完全不变（回归保护）。
"""

from __future__ import annotations

from datetime import date
from unittest import TestCase

import pytest

from src.core import trading_calendar as tc


@pytest.mark.skipif(not tc._XCALS_AVAILABLE, reason="exchange-calendars not installed")
class TestCalendarOutOfBoundsFallback(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cal = tc.xcals.get_calendar("XSHG")
        cls.last_year = cls.cal.last_session.year

    def test_in_range_behaviour_unchanged(self):
        """回归保护：日历范围内的交易日/节假日/周末判断不变。"""
        # 范围内已知交易日
        self.assertTrue(tc.is_market_open("cn", date(2026, 12, 31)))
        # 范围内已知节假日（元旦）
        self.assertFalse(tc.is_market_open("cn", date(2026, 1, 1)))
        # 范围内周末
        self.assertFalse(tc.is_market_open("cn", date(2026, 12, 19)))  # 周六

    def test_out_of_bounds_new_years_day_not_trading(self):
        """越界年的元旦（固定公历假日）必须判为非交易日。"""
        oob_year = self.last_year + 1
        # 元旦每年 1/1 都是固定假日，与星期几无关
        self.assertFalse(
            tc.is_market_open("cn", date(oob_year, 1, 1)),
            f"{oob_year}-01-01 元旦应为非交易日",
        )

    def test_out_of_bounds_fixed_public_holidays_not_trading(self):
        """越界年的固定公历假日（劳动节 5/1、国庆 10/1）必须判为非交易日。"""
        oob_year = self.last_year + 1
        self.assertFalse(tc.is_market_open("cn", date(oob_year, 5, 1)))
        self.assertFalse(tc.is_market_open("cn", date(oob_year, 10, 1)))

    def test_out_of_bounds_ordinary_weekday_is_trading(self):
        """越界年的普通工作日仍应判为交易日（不能过度收紧）。"""
        oob_year = self.last_year + 1
        # 1/5 通常是节后首个交易日（若恰逢周末则跳过此断言的星期检查）
        d = date(oob_year, 1, 5)
        if d.weekday() < 5:
            self.assertTrue(
                tc.is_market_open("cn", d),
                f"{d} 是普通工作日，不应被固定假日规则误伤",
            )

    def test_out_of_bounds_weekend_not_trading(self):
        """越界年的周末仍为非交易日。"""
        oob_year = self.last_year + 1
        # 找一个明确的周六：用范围内已知周六的星期推算
        self.assertFalse(tc.is_market_open("cn", date(2026, 12, 19)))  # 周六（范围内）
        # 越界年任意周六（1/2 若为周六）— 用 date.weekday 自检避免巧合
        for day in range(1, 8):
            d = date(oob_year, 1, day)
            if d.weekday() == 5:
                self.assertFalse(tc.is_market_open("cn", d))
                break

    def test_make_trading_timestamps_skips_new_years_day(self):
        """端到端：跨年预测的第 N 个目标日不应落在元旦。"""
        from src.services.kronos.service import _make_trading_timestamps

        # 从最后一个已知交易日往前推，生成跨年时间戳
        last = self.cal.last_session
        ts = _make_trading_timestamps(__import__("pandas").Timestamp(last), 10, "cn")
        oob_year = self.last_year + 1
        for t in ts:
            self.assertFalse(
                t.year == oob_year and t.month == 1 and t.day == 1,
                f"预测目标日不应包含 {oob_year}-01-01 元旦",
            )
