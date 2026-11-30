# -*- coding: utf-8 -*-
"""MiniRacer(V8) 构造并发保护。

背景（Windows WER + 复现实验确认）：
    py_mini_racer 0.14.1 的 ``MiniRacer()`` 会调用 ``dll.mr_init_context()`` 创建
    V8 isolate。多个工作线程同时创建 isolate 时，V8 partition address space 的
    configurable pool 初始化存在竞态，DLL 内触发：

        [FATAL:partition_address_space.cc(243)]
        Check failed: !IsConfigurablePoolInitialized()

    随后以 0x80000003（Windows breakpoint）直接把整个进程打掉，Python 层无法捕获，
    日志里也不会留下 traceback。

做法：
    在进程内串行化 ``MiniRacer.__init__``（仅构造阶段，毫秒级，不包含 JS 求值）。
    akshare 中所有会用到 V8 的接口（stock_cyq_em / stock_dividend_cninfo /
    stock_hold_management_detail_cninfo / tool_trade_date_hist_sina 等）都会因此
    经过同一把锁，避免首次并发创建 isolate 的竞态窗口。

幂等：重复调用 ``install()`` 不会重复包裹。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_installed = False


def install() -> bool:
    """给 ``py_mini_racer.MiniRacer.__init__`` 套上进程级串行化锁（幂等）。

    Returns:
        True 表示保护已生效（或此前已生效）；False 表示 py_mini_racer 不可用。
    """
    global _installed
    if _installed:
        return True
    try:
        from py_mini_racer import _mini_racer as _mr_module
    except Exception:  # noqa: BLE001 - 缺少依赖时不应影响主流程
        return False

    original_init: Any = _mr_module.MiniRacer.__init__

    def _serialized_init(self: Any, *args: Any, **kwargs: Any) -> None:
        with _LOCK:
            original_init(self, *args, **kwargs)

    _mr_module.MiniRacer.__init__ = _serialized_init
    _installed = True
    logger.info("[MiniRacerGuard] 已串行化 V8 isolate 构造（规避并发初始化原生崩溃）")
    return True
