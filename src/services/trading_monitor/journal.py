# -*- coding: utf-8 -*-
"""提醒留痕：追加写本地 JSONL，供事后回溯与接口读取。

为什么用 JSONL 而不是 SQLite：提醒是**只追加**的事件流，量级远小于行情明细，
JSONL 写入不需要建表/迁移，出问题时用文本工具就能直接查看；同时写入失败只记日志，
绝不影响监控主循环。
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

_WRITE_LOCK = threading.Lock()


def append(path: Path, record: Dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with _WRITE_LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        return True
    except Exception as exc:  # noqa: BLE001 - 留痕失败不能影响监控
        logger.warning("[TradingMonitor] 提醒写入失败: %s", exc)
        return False


def tail(path: Path, limit: int = 50) -> List[Dict[str, Any]]:
    """读取文件末尾 ``limit`` 条；损坏行直接跳过。"""
    if limit <= 0 or not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[TradingMonitor] 读取提醒日志失败: %s", exc)
        return []
    records: List[Dict[str, Any]] = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records
