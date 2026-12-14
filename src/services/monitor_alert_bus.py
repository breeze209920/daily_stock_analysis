# -*- coding: utf-8 -*-
"""统一提醒总线：交易监控 / 吸筹监控 / 持仓触价 三路信号共用一个通知出口与去重。

「打通对齐」的提醒层：无论信号来自哪条链路，都通过 :func:`emit` 发出，
统一做（1）冷却去重（2）分级路由（3）通知渠道调用，避免三套通知逻辑互相刷屏。

刻意保持轻量、无状态持久化：去重状态在进程内，重启即清零，与两条监控线程的
冷却语义一致；JSONL 留痕仍由各链路自己负责（保留各自的字段口径）。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_seen: Dict[str, float] = {}
_lock = threading.RLock()


def _key(source: str, code: str, action: str, level: str) -> str:
    return f"{source}|{code}|{action}|{level}"


def should_emit(
    source: str,
    code: str,
    action: str,
    level: str,
    cooldown_seconds: int,
    *,
    now: Optional[float] = None,
) -> bool:
    """冷却窗口内同 key 不重复提醒。等级越高不受低等级冷却压制（由调用方按 rank 判断）。"""
    ts = time.time() if now is None else now
    k = _key(source, code, action, level)
    with _lock:
        last = _seen.get(k, 0.0)
        if ts - last < cooldown_seconds:
            return False
        _seen[k] = ts
        # 顺手清理过期键，避免长期运行内存增长
        if len(_seen) > 2048:
            cutoff = ts - max(cooldown_seconds, 3600)
            for old_k, old_ts in list(_seen.items()):
                if old_ts < cutoff:
                    _seen.pop(old_k, None)
        return True


def emit(
    *,
    source: str,
    code: str,
    name: str = "",
    title: str,
    content: str,
    level: str = "warning",
    action: str = "",
    cooldown_seconds: int = 0,
    notify: bool = True,
    route_type: str = "alert",
) -> bool:
    """发一条统一提醒：先去重，再走现有通知渠道。返回是否真正发出。"""
    if cooldown_seconds > 0 and not should_emit(source, code, action, level, cooldown_seconds):
        return False
    if not notify:
        return False
    try:
        from src.notification import NotificationBuilder, NotificationService

        alert_type = {
            "critical": "error",
            "warning": "warning",
            "info": "info",
        }.get(level, "info")
        message = NotificationBuilder.build_simple_alert(
            title=title, content=content, alert_type=alert_type
        )
        NotificationService().send_with_results(message, route_type=route_type)
        return True
    except Exception as exc:  # noqa: BLE001 - 通知失败不影响监控主循环
        logger.warning("[MonitorAlertBus] 通知发送失败: %s", exc)
        return False


def reset_for_tests() -> None:
    with _lock:
        _seen.clear()
