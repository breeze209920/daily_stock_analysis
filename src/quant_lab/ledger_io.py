# -*- coding: utf-8 -*-
"""quant_lab 台账的公共 JSONL 读取骨架。

历史上 shadow_score / validation_history / weight_versions 三份账本各自实现了
一份逐字相同的 ``_read_all``（17 行）。这里抽为单一份只读工具：**只负责读行、
跳过损坏行，不解析任何业务字段**，三处台账字段差异仍由各自模块处理。

诚实降级语义与历史实现一致：文件不存在、不可读、单行非法 JSON、非 dict 行
都跳过，不抛异常阻塞调用方。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def read_jsonl_ledger(path: Path) -> List[Dict[str, Any]]:
    """读取 JSONL 台账为 ``list[dict]``；缺失/损坏一律按空表降级。"""
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(item, dict):
                rows.append(item)
    except OSError:
        return []
    return rows
