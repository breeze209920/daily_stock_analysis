# -*- coding: utf-8 -*-
"""共享的「护栏 / 降级原因」提取函数回归。

2026-10-15 中控台质量扫描发现：这段逻辑原先在 `api/v1/endpoints/analysis.py` 与
`api/v1/endpoints/history.py` 里逐字各写一份，改动必漏一处。收敛到
`src/utils/data_processing.extract_guardrail_reason` 后，用它自己的单测锁住语义。
"""

from __future__ import annotations

import pytest

from src.utils.data_processing import extract_guardrail_reason


@pytest.mark.parametrize('key', [
    'guardrail_reason',
    'downgrade_reason',
    'decision_score_guardrail_reason',
])
def test_top_level_keys_are_supported(key):
    assert extract_guardrail_reason({key: '数据不足，已降级'}) == '数据不足，已降级'


def test_metadata_fallback():
    assert extract_guardrail_reason(
        {'metadata': {'downgrade_reason': '置信度不足'}}) == '置信度不足'
    # 顶层为空值时应继续看 metadata，而不是直接返回 None
    assert extract_guardrail_reason(
        {'guardrail_reason': '', 'metadata': {'guardrail_reason': '命中硬风险'}}) == '命中硬风险'


def test_top_level_takes_precedence_over_metadata():
    assert extract_guardrail_reason({
        'downgrade_reason': '顶层原因',
        'metadata': {'guardrail_reason': '元数据原因'},
    }) == '顶层原因'


@pytest.mark.parametrize('raw,expected', [
    (None, None),
    ('not-a-dict', None),
    ({}, None),
    ({'guardrail_reason': '   '}, None),          # 纯空白视为缺失
    ({'metadata': 'not-a-dict'}, None),
    ({'metadata': {}}, None),
])
def test_missing_shapes_return_none(raw, expected):
    assert extract_guardrail_reason(raw) == expected


def test_values_are_trimmed_and_stringified():
    assert extract_guardrail_reason({'guardrail_reason': 123}) == '123'
    assert extract_guardrail_reason({'guardrail_reason': '  原因  '}) == '原因'
