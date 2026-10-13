# -*- coding: utf-8 -*-
"""下一交易日台账：代码口径归一化测试。"""
from __future__ import annotations

from src.services.kronos import next_day_ledger as ndl


def test_canonical_code_strips_exchange_suffix_for_six_digit_codes():
    """6 位股票代码带交易所后缀时统一成裸代码，避免同一只股票留下两条台账。"""
    assert ndl._canonical_code("600623.SH") == "600623"
    assert ndl._canonical_code("000002.sz") == "000002"
    assert ndl._canonical_code("600623.SS") == "600623"


def test_canonical_code_keeps_bare_codes_and_index_prefixes():
    """裸代码保持不变；指数等前缀式代码不许剥离，否则会与个股代码撞车。"""
    assert ndl._canonical_code("600623") == "600623"
    assert ndl._canonical_code("SH000001") == "SH000001"
    assert ndl._canonical_code("SZ399001") == "SZ399001"
    assert ndl._canonical_code("00700.HK") == "00700.HK"
    assert ndl._canonical_code(None) == ""
    assert ndl._canonical_code("  ") == ""
