# -*- coding: utf-8 -*-
"""数据源层归一与容错判定函数的属性测试（Hypothesis）。

覆盖：
- ``base_helpers.normalize_stock_code``：幂等、A 股前后缀剥离、港股补零、Yahoo 后缀保留、不抛异常；
- ``base._disabled_fetcher_names``：逗号名单解析结果等于去空白后的非空词集合；
- ``base._is_waf_throttled``：仅 HTTPError 且命中限流标记时为真，不抛异常。
"""
from __future__ import annotations

import os

from hypothesis import given, settings
from hypothesis import strategies as st

from data_provider.base import _WAF_THROTTLE_MARKERS, _disabled_fetcher_names, _is_waf_throttled
from data_provider.base_helpers import normalize_stock_code

_text = st.text(max_size=20)
_env_text = st.text(max_size=40).filter(lambda s: "\x00" not in s)
_digits6 = st.text(alphabet="0123456789", min_size=6, max_size=6)
_digits5 = st.text(alphabet="0123456789", min_size=1, max_size=5)


@given(code=_text)
@settings(max_examples=600, deadline=None)
def test_normalize_stock_code_is_idempotent_and_total(code):
    """任意字符串都不抛异常，输出为字符串，且再次归一结果不变。"""
    once = normalize_stock_code(code)
    assert isinstance(once, str)
    assert normalize_stock_code(once) == once


@given(base=_digits6,
       prefix=st.sampled_from(["SH", "SZ", "SS", "BJ", "sh", "sz", "bj", "SH.", "SZ.", "BJ."]),
       suffix=st.sampled_from([".SH", ".SZ", ".BJ", ".SS", ".sh", ".sz", ".bj"]))
@settings(max_examples=400, deadline=None)
def test_normalize_stock_code_strips_a_share_affixes(base, prefix, suffix):
    """6 位 A 股代码无论带合法前后缀还是首尾空白，都应剥成裸代码。"""
    assert normalize_stock_code(f"{prefix}{base}") == base
    assert normalize_stock_code(f"{base}{suffix}") == base
    assert normalize_stock_code(f"  {base}  ") == base


@given(digits=_digits5)
@settings(max_examples=300, deadline=None)
def test_normalize_stock_code_hk_canonical_prefix(digits):
    """港股代码统一为 HK + 5 位补零形式，两种写法互相等价且幂等。"""
    expected = f"HK{digits.zfill(5)}"
    assert normalize_stock_code(f"HK{digits}") == expected
    assert normalize_stock_code(f"{digits}.HK") == expected
    assert normalize_stock_code(expected) == expected


@given(base=st.text(alphabet="0123456789", min_size=4, max_size=6),
       suffix=st.sampled_from([".T", ".KS", ".KQ", ".TW", ".TWO", ".t", ".ks"]))
@settings(max_examples=300, deadline=None)
def test_normalize_stock_code_keeps_yahoo_suffixes(base, suffix):
    """日/韩/台 Yahoo 后缀形式保留，仅大小写统一。"""
    expected_ok = (
        (suffix.upper() == ".T" and len(base) in (4, 5))
        or (suffix.upper() in (".KS", ".KQ") and len(base) == 6)
        or (suffix.upper() in (".TW", ".TWO") and 4 <= len(base) <= 6)
    )
    result = normalize_stock_code(f"{base}{suffix}")
    if expected_ok:
        assert result == f"{base}{suffix.upper()}"
    else:
        assert result == f"{base}{suffix}"


@given(raw=_env_text)
@settings(max_examples=300, deadline=None)
def test_disabled_fetcher_names_parsing(raw):
    """禁用名单解析结果等于去空白后的非空词集合，不含空串或带空白项。"""
    old = os.environ.get("DISABLED_FETCHERS")
    os.environ["DISABLED_FETCHERS"] = raw
    try:
        names = _disabled_fetcher_names()
    finally:
        if old is None:
            os.environ.pop("DISABLED_FETCHERS", None)
        else:
            os.environ["DISABLED_FETCHERS"] = old
    expected = {token.strip() for token in raw.split(",") if token.strip()}
    assert names == expected
    assert all(name and name == name.strip() for name in names)


@given(error_type=st.one_of(st.none(), _text), error_reason=st.one_of(st.none(), _text))
@settings(max_examples=300, deadline=None)
def test_waf_throttled_only_for_httperror(error_type, error_reason):
    """非 HTTPError 一律判否；HTTPError 且原因含标记时为真，任意输入不抛异常。"""
    result = _is_waf_throttled(error_type, error_reason)
    assert isinstance(result, bool)
    if str(error_type or "") != "HTTPError":
        assert result is False
    else:
        assert result == any(marker in str(error_reason or "") for marker in _WAF_THROTTLE_MARKERS)


def test_waf_throttled_marker_detection():
    """已知限流文案返回 True，普通超时返回 False。"""
    assert _is_waf_throttled("HTTPError", "501 Server Error") is True
    assert _is_waf_throttled("HTTPError", "429 Too Many Requests") is True
    assert _is_waf_throttled("HTTPError", "ConnectTimeout") is False
    assert _is_waf_throttled(None, "Server Error") is False
