# -*- coding: utf-8 -*-
"""吸筹监控提醒留痕（JSONL），实现与 trading_monitor.journal 一致。"""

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
        with _WRITE_LOCK:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AccumMonitor] 提醒写入失败: %s", exc)
        return False


def tail(path: Path, limit: int = 50) -> List[Dict[str, Any]]:
    if limit <= 0 or not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AccumMonitor] 读取提醒日志失败: %s", exc)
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
