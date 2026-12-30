# -*- coding: utf-8 -*-
"""代码口径与枚举参数归一的属性测试（Hypothesis）。

覆盖两条历史修复对应的不变量：
- ``next_day_ledger._canonical_code``：6 位代码去后缀、幂等、输出大写、前缀式指数码不动；
- ``ledger_four_price_rank`` 的 tier / basis / accuracy 归一：结果落在合法集合、幂等、大小写无关。
"""
from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from src.services import ledger_four_price_rank as rank
from src.services.kronos import next_day_ledger as ndl

_SUFFIXES = (".SH", ".SZ", ".BJ", ".SS", ".sh", ".sz", ".bj", ".ss")
_text = st.text(max_size=20)
_digits6 = st.text(alphabet="0123456789", min_size=6, max_size=6)


@given(code=_text)
@settings(max_examples=400, deadline=None)
def test_canonical_code_is_idempotent_and_uppercase(code):
    """任意输入归一次与归两次结果相同，且输出始终为大写。"""
    once = ndl._canonical_code(code)
    assert ndl._canonical_code(once) == once
    assert once == once.upper()


@given(base=_digits6, suffix=st.sampled_from(_SUFFIXES), pad=st.text(alphabet=" \t", max_size=2))
@settings(max_examples=300, deadline=None)
def test_canonical_code_strips_suffix_only_for_six_digit_base(base, suffix, pad):
    """6 位数字代码带交易所后缀时必须剥成裸代码，首尾空白不影响结果。"""
    assert ndl._canonical_code(f"{pad}{base}{suffix}{pad}") == base
    assert ndl._canonical_code(f"{pad}{base}{pad}") == base


@given(base=st.text(alphabet="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=12),
       suffix=st.sampled_from(_SUFFIXES))
@settings(max_examples=400, deadline=None)
def test_canonical_code_keeps_non_six_digit_bases(base, suffix):
    """非 6 位数字的代码带后缀时原样保留（含指数前缀式），只做去空白与大写。"""
    raw = f"{base}{suffix}"
    result = ndl._canonical_code(raw)
    expected = raw.strip().upper()
    if len(base) == 6 and base.isdigit():
        assert result == base
    else:
        assert result == expected


@given(value=st.one_of(st.none(), _text))
@settings(max_examples=300, deadline=None)
def test_tier_basis_accuracy_normalization(value):
    """枚举参数归一后落在合法集合内、幂等，且与大小写和空白无关。"""
    tier = rank._normalize_tier(value)
    assert tier in rank.TIER_FILTERS
    assert rank._normalize_tier(tier) == tier
    if isinstance(value, str):
        assert rank._normalize_tier(f"  {value.upper()}  ") == tier

    basis = rank._normalize_basis(value)
    assert basis in rank._BASIS_FIELDS
    assert rank._normalize_basis(basis) == basis

    accuracy = rank._normalize_accuracy(value)
    assert accuracy in rank.ACCURACY_FILTERS
    assert rank._normalize_accuracy(accuracy) == accuracy


def test_normalization_defaults_and_accepted_values():
    """未知值回落到默认口径，合法值大小写不敏感。"""
    assert rank._normalize_tier(None) == "all"
    assert rank._normalize_tier("bogus") == "all"
    assert rank._normalize_tier(" STRICT ") == "strict"
    assert rank._normalize_basis(None) == "prev_close"
    assert rank._normalize_accuracy("bogus") == "all"
    assert rank._normalize_accuracy(" HIGH ") == "high"
