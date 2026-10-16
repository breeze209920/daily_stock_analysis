# -*- coding: utf-8 -*-
"""股票补全索引的共享格式定义（两个生成脚本共用一份口径）。

2026-10-15 抽自 ``scripts/generate_index_from_csv.py`` 与
``scripts/generate_stock_index.py``——这两个文件此前**逐字相同地各存了一份**
``normalize_name_for_pinyin`` / ``compress_index``，而它们写出的是同一个产物
``apps/dsa-web/public/stocks.index.json``。同一份 JSON 由两处口径决定，
改一处忘一处就会出现"有时对、有时不对"；现在只有这里的这一份。

只放**纯函数**：不 import 脚本、不做 IO、不看 argv，任何脚本都能安全引入。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List


def normalize_name_for_pinyin(name: str) -> str:
    """归一化股票名，避免特殊前缀与全角字符污染拼音索引。

    先把全角折叠成半角（NFKC），再去掉 ``ST`` / ``*ST`` / ``N`` 这类前缀，
    最后做一次"别把名字洗成空串"的兜底（整名就是前缀时返回原名）。

    已知边界（保留原行为，未改）：正则不看市场，美股名首字母为 ``N`` 时会被当成
    次新前缀剥掉（``NVIDIA`` → ``VIDIA``）。这些名字本来也不进中文字段，
    真要修得按市场分流，属口径变更而非常规重构。
    """
    normalized = unicodedata.normalize('NFKC', name).strip()

    # Strip common A-share prefixes while preserving the core name.
    normalized = re.sub(r'^(?:\*?ST|N)+', '', normalized, flags=re.IGNORECASE)

    return normalized.strip() or unicodedata.normalize('NFKC', name).strip()


def compress_index(index: List[Dict[str, Any]]) -> List[List]:
    """把索引压成数组格式以缩小文件体积（前端按下标读取，顺序即契约）。

    10 个位置依次是：canonicalCode / displayCode / nameZh / pinyinFull /
    pinyinAbbr / aliases / market / assetType / active / popularity。
    """
    compressed = []
    for item in index:
        compressed.append([
            item["canonicalCode"],
            item["displayCode"],
            item["nameZh"],
            item.get("pinyinFull"),
            item.get("pinyinAbbr"),
            item.get("aliases", []),
            item["market"],
            item["assetType"],
            item["active"],
            item.get("popularity", 0),
        ])
    return compressed
