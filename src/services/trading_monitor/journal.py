# -*- coding: utf-8 -*-
"""提醒留痕：追加写本地 JSONL，供事后回溯与接口读取。

为什么用 JSONL 而不是 SQLite：提醒是**只追加**的事件流，量级远小于行情明细，
JSONL 写入不需要建表/迁移，出问题时用文本工具就能直接查看；同时写入失败只记日志，
绝不影响监控主循环。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

_WRITE_LOCK = threading.Lock()


def _retention_limits() -> tuple[int, int]:
    """返回 ``(max_lines, keep_files)``；两值均由环境变量控制，默认 0（关闭轮转）。

    为什么默认关闭：留痕是只追加事件流，历史语义不能被默默改写。全市场 1s 评测曾单日
    写入 19 万条、累计 1.1GB（2026-12-14 全链路评估 P2-6），但轮转会移动/删除历史文件，
    因此刻意设为 opt-in：显式配置 ``DSA_TRADING_MONITOR_JOURNAL_MAX_LINES`` > 0 才启用。
    """
    try:
        max_lines = int(os.getenv("DSA_TRADING_MONITOR_JOURNAL_MAX_LINES", "0") or 0)
    except (TypeError, ValueError):
        max_lines = 0
    try:
        keep_files = int(os.getenv("DSA_TRADING_MONITOR_JOURNAL_KEEP_FILES", "3") or 3)
    except (TypeError, ValueError):
        keep_files = 3
    return max(0, max_lines), max(0, keep_files)


def _rotate_if_needed(path: Path, max_lines: int, keep_files: int) -> None:
    """按行数轮转：主文件达到 max_lines 后改名归档，保留最近 keep_files 份。

    仅在锁内调用。归档名带序号 ``.1/.2/...``，序号越大越旧；超出的最旧文件删除。
    """
    if max_lines <= 0 or not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as handle:
            line_count = sum(1 for _ in handle)
    except OSError as exc:
        logger.warning("[TradingMonitor] 留痕轮转统计行数失败: %s", exc)
        return
    if line_count < max_lines:
        return
    # 先删除最旧归档，再把现有归档序号后移，最后把主文件改名为 .1
    oldest = path.with_name(f"{path.name}.{keep_files}")
    if keep_files > 0 and oldest.exists():
        try:
            oldest.unlink()
        except OSError as exc:
            logger.warning("[TradingMonitor] 删除最旧留痕归档失败: %s", exc)
    for idx in range(min(keep_files - 1, 64), 0, -1):
        src = path.with_name(f"{path.name}.{idx}")
        if src.exists():
            try:
                src.rename(path.with_name(f"{path.name}.{idx + 1}"))
            except OSError as exc:
                logger.warning("[TradingMonitor] 留痕归档改名失败: %s", exc)
    try:
        if keep_files > 0:
            path.rename(path.with_name(f"{path.name}.1"))
        else:
            path.unlink()
    except OSError as exc:
        logger.warning("[TradingMonitor] 留痕主文件轮转失败: %s", exc)


def append(path: Path, record: Dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        max_lines, keep_files = _retention_limits()
        with _WRITE_LOCK:
            _rotate_if_needed(path, max_lines, keep_files)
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
