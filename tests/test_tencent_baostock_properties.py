# -*- coding: utf-8 -*-
"""腾讯行情字段解析与 Baostock 错误判定的属性测试（Hypothesis）。

覆盖数据源容错路径：
- ``baostock_fetcher._is_blacklist_error`` / ``_is_session_lost_error``：判定为布尔且不抛异常；
- ``akshare_fetcher._parse_tencent_amount``：优先字段 35 三元组，缺失时回退字段 37（万元×10000），否则 None；
- ``akshare_fetcher._normalize_tencent_volume``：无法交叉校验时回退「手转股」×100，可校验时只在原值与 ×100 中择一。
"""
from __future__ import annotations

import math

from hypothesis import given, settings
from hypothesis import strategies as st

from data_provider.akshare_fetcher import _normalize_tencent_volume, _parse_tencent_amount
from data_provider.baostock_fetcher import _is_blacklist_error, _is_session_lost_error

_text = st.text(max_size=16)
_fields = st.lists(_text, max_size=50)


@given(code=st.one_of(st.none(), _text), msg=st.one_of(st.none(), _text))
@settings(max_examples=400, deadline=None)
def test_blacklist_error_predicate(code, msg):
    """黑名单判定：错误码命中或消息含「黑名单」为真，其余为假，且不抛异常。"""
    result = _is_blacklist_error(code, msg)
    assert isinstance(result, bool)
    expected = str(code or "").strip() == "10001011" or "黑名单" in str(msg or "")
    assert result is expected


@given(msg=st.one_of(st.none(), _text))
@settings(max_examples=400, deadline=None)
def test_session_lost_predicate(msg):
    """会话失效判定：含「登录」或忽略大小写的 login 为真，且不抛异常。"""
    result = _is_session_lost_error(msg)
    assert isinstance(result, bool)
    text = str(msg or "").lower()
    assert result is ("登录" in text or "login" in text)


@given(fields=_fields)
@settings(max_examples=400, deadline=None)
def test_parse_tencent_amount_is_total_and_finite_or_none(fields):
    """任意字符串列表都不抛异常，结果要么为 None，要么为有限浮点数。"""
    result = _parse_tencent_amount(fields)
    assert result is None or (isinstance(result, float) and math.isfinite(result))


def test_parse_tencent_amount_prefers_precise_then_fallback():
    """字段 35 三元组优先；缺失时用字段 37 万元口径；都缺则 None。"""
    precise = [""] * 50
    precise[35] = "10.00/1000/10000.5"
    precise[37] = "2.0"
    assert _parse_tencent_amount(precise) == 10000.5

    fallback = [""] * 50
    fallback[37] = "2.5"
    assert _parse_tencent_amount(fallback) == 25000.0

    assert _parse_tencent_amount([""] * 50) is None
    assert _parse_tencent_amount([]) is None


@given(fields=_fields)
@settings(max_examples=400, deadline=None)
def test_normalize_tencent_volume_is_total(fields):
    """任意字符串列表都不抛异常；结果要么为 None，要么为非负整数。"""
    result = _normalize_tencent_volume(fields)
    assert result is None or (isinstance(result, int) and result >= 0)


@given(fields=st.lists(_text, max_size=6))
@settings(max_examples=300, deadline=None)
def test_normalize_tencent_volume_short_or_missing_is_none(fields):
    """字段不足 7 列或第 6 列为空时返回 None。"""
    assert _normalize_tencent_volume(fields) is None


def test_normalize_tencent_volume_fallback_and_cross_check():
    """无交叉校验字段时回退「手转股」×100；交叉校验可用时只在原值与 ×100 中择一。"""
    plain = [""] * 50
    plain[6] = "1234"
    assert _normalize_tencent_volume(plain) == 123400

    # 价格 10 元、换手 5%、流通市值 200 亿 → 预期成交量约 1e8 股；原值 1000000 手 → ×100 更接近
    checked = [""] * 50
    checked[3] = "10.0"
    checked[6] = "1000000"
    checked[38] = "5.0"
    checked[44] = "200.0"
    result = _normalize_tencent_volume(checked)
    assert result in (1000000, 100000000)

    bad = [""] * 50
    bad[6] = "abc"
    assert _normalize_tencent_volume(bad) is None
