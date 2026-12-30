# -*- coding: utf-8 -*-
"""通用数据结构小工具的属性测试（Hypothesis）。

覆盖 ``src/utils/data_processing.py`` 中的 ``split_csv``、``first_non_empty``、
``as_mapping``、``as_list``、``parse_json_mapping``：这些函数被配置解析与数据源适配广泛复用，
约束它们在任意输入下不抛异常、返回值形状稳定、去空白语义一致。
"""
from __future__ import annotations

import json
from collections.abc import Mapping

from hypothesis import given, settings
from hypothesis import strategies as st

from src.utils.data_processing import (
    as_list,
    as_mapping,
    first_non_empty,
    parse_json_mapping,
    split_csv,
)

_text = st.text(max_size=30)


@given(raw=_text)
@settings(max_examples=400, deadline=None)
def test_split_csv_items_are_stripped_non_empty_and_idempotent(raw):
    """拆分结果不含空串或带首尾空白的项，重新用逗号拼接后再拆结果不变。"""
    items = split_csv(raw)
    assert isinstance(items, list)
    assert all(item and item == item.strip() for item in items)
    assert split_csv(",".join(items)) == items
    assert split_csv("") == []
    assert split_csv(None) == []


@given(values=st.lists(st.one_of(st.none(), _text, st.integers(min_value=-10, max_value=10)), max_size=8))
@settings(max_examples=400, deadline=None)
def test_first_non_empty_returns_first_stripped_or_none(values):
    """返回第一个去空白后非空的字符串，全部为空时返回 None。"""
    expected = None
    for value in values:
        text = str(value or "").strip()
        if text:
            expected = text
            break
    result = first_non_empty(*values)
    assert result == expected
    if result is not None:
        assert result == result.strip() and result


@given(value=st.one_of(st.dictionaries(_text, _text), st.integers(), st.none(), st.lists(_text, max_size=3)))
@settings(max_examples=400, deadline=None)
def test_as_mapping_and_as_list_shapes(value):
    """映射输入返回等值 dict（新对象），列表输入返回原列表对象，其余回退空容器。"""
    mapping = as_mapping(value)
    assert isinstance(mapping, dict)
    if isinstance(value, Mapping):
        assert mapping == dict(value)
        assert mapping is not value
    else:
        assert mapping == {}

    listed = as_list(value)
    assert isinstance(listed, list)
    if isinstance(value, list):
        assert listed is value
    else:
        assert listed == []


@given(raw=_text)
@settings(max_examples=400, deadline=None)
def test_parse_json_mapping_total_and_object_only(raw):
    """任意文本不抛异常；只有合法 JSON 对象才返回 dict，其余返回 None。"""
    result = parse_json_mapping(raw)
    assert result is None or isinstance(result, dict)
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        assert result == parsed
    else:
        assert result is None


@given(payload=st.dictionaries(st.text(max_size=6), st.one_of(st.text(max_size=6), st.integers())))
@settings(max_examples=200, deadline=None)
def test_parse_json_mapping_round_trips_objects(payload):
    """合法 JSON 对象字符串原样还原为等价字典。"""
    assert parse_json_mapping(json.dumps(payload)) == payload
