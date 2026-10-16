# -*- coding: utf-8 -*-
"""索引脚本共享实现：口径固定 + 防止"再复制一份"。

背景（2026-10-15 中控台质量核查 §3.2）
    ``scripts/generate_index_from_csv.py`` 与 ``scripts/generate_stock_index.py``
    各自维护了一份**逐字相同**的 ``normalize_name_for_pinyin`` / ``compress_index``
    （前者有测试、后者没有）。两个脚本写出的是**同一个**
    ``apps/dsa-web/public/stocks.index.json``：一份产物由两处口径决定，
    改了一处、另一处留着旧口径，前端只会看到"有时对、有时不对"。
    现已抽到 ``src/data/stock_index_format.py``；本文件既钉住口径，
    也守住"只有一份实现"（用 ``is`` 比对函数对象）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / 'scripts'))

import generate_index_from_csv  # noqa: E402
import generate_stock_index  # noqa: E402

from src.data import stock_index_format  # noqa: E402

# ── 名称归一化：口径固定 ────────────────────────────────────────────────


@pytest.mark.parametrize('raw, expected', [
    ('ST平安银行', '平安银行'),           # 风险警示前缀不属于股票名
    ('*ST海航', '海航'),
    ('N三花', '三花'),                     # 次新前缀同理
    ('ＡＢＣ科技', 'ABC科技'),             # 全角字符先做 NFKC 折叠
    ('XD贵州茅台', 'XD贵州茅台'),          # 除权前缀归另一个函数管，这里不动
    ('中国银行', '中国银行'),
    ('', ''),
    ('   ', ''),
])
def test_normalize_name_for_pinyin_pinned(raw, expected):
    assert stock_index_format.normalize_name_for_pinyin(raw) == expected


@pytest.mark.parametrize('raw', ['N', 'ST', '**ST海航'])
def test_normalize_name_for_pinyin_falls_back_to_original(raw):
    """整名就是前缀、或前缀连不成模式时不得返回空串——否则拼音索引键会塌成 ''。"""
    assert stock_index_format.normalize_name_for_pinyin(raw) == raw


def test_normalize_name_for_pinyin_strips_leading_ascii_n_from_us_names():
    """已知边界（保留原行为）：正则不看市场，美股名首字母 N 会被当次新前缀剥掉。

    NVIDIA → VIDIA 对美股没有实际影响（拼音字段本来就是给中文名用的），
    但这条边界要显式记下来：真要修得按市场分流，属口径变更而非常规重构。
    """
    assert stock_index_format.normalize_name_for_pinyin('NVIDIA') == 'VIDIA'


# ── 压缩格式：字段顺序就是前端契约，动一位就等于换 JSON 结构 ──────────────


def _item(**overrides):
    item = {
        'canonicalCode': '000001.SZ',
        'displayCode': '000001',
        'nameZh': '平安银行',
        'market': 'CN',
        'assetType': 'stock',
        'active': True,
    }
    item.update(overrides)
    return item


def test_compress_index_field_order_and_defaults():
    """10 个位置即前端数组契约：顺序错一位就会把「拼音」读成「别名」。"""
    row = stock_index_format.compress_index([_item()])[0]

    assert row == ['000001.SZ', '000001', '平安银行', None, None, [], 'CN', 'stock', True, 0]


def test_compress_index_keeps_pinyin_and_aliases_when_present():
    row = stock_index_format.compress_index([
        _item(pinyinFull='pinganyinhang', pinyinAbbr='payh',
              aliases=['平安'], popularity=88)
    ])[0]

    assert row[3] == 'pinganyinhang'
    assert row[4] == 'payh'
    assert row[5] == ['平安']
    assert row[9] == 88


def test_compress_index_is_row_wise_and_order_preserving():
    rows = stock_index_format.compress_index([
        _item(displayCode='000002', nameZh='万科A'),
        _item(displayCode='600519', nameZh='贵州茅台'),
    ])

    assert [row[1] for row in rows] == ['000002', '600519']
    assert all(isinstance(row, list) for row in rows)


# ── 只有一份实现 ───────────────────────────────────────────────────────


def test_both_scripts_use_the_shared_implementation():
    """两个脚本必须引用**同一个函数对象**：谁再抄一份，这里立刻变红。"""
    shared_pinyin = stock_index_format.normalize_name_for_pinyin
    shared_compress = stock_index_format.compress_index

    assert generate_index_from_csv.normalize_name_for_pinyin is shared_pinyin
    assert generate_index_from_csv.compress_index is shared_compress
    assert generate_stock_index.normalize_name_for_pinyin is shared_pinyin
    assert generate_stock_index.compress_index is shared_compress


def test_both_scripts_agree_on_output():
    """同输入同输出——"只有一份实现"的因果后果，顺手比一遍。"""
    items = [_item(), _item(displayCode='600519', nameZh='贵州茅台', popularity=99)]

    assert (generate_index_from_csv.compress_index(items)
            == generate_stock_index.compress_index(items))
    for name in ('ST平安银行', 'ＡＢＣ科技', '中国银行'):
        assert (generate_index_from_csv.normalize_name_for_pinyin(name)
                == generate_stock_index.normalize_name_for_pinyin(name))
