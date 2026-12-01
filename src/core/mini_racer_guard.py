# -*- coding: utf-8 -*-
"""MiniRacer(V8) 线程安全保护。

背景（Windows WER + 复现实验确认）：
    py_mini_racer 0.14.1 的 ``MiniRacer()`` 会调用 ``dll.mr_init_context()`` 创建
    V8 isolate。多个工作线程同时创建 isolate 时，V8 partition address space 的
    configurable pool 初始化存在竞态，DLL 内触发：

        [FATAL:partition_address_space.cc(243)]
        Check failed: !IsConfigurablePoolInitialized()

    随后以 0x80000003（Windows breakpoint）直接把整个进程打掉，Python 层无法捕获，
    日志里也不会留下 traceback。

上游移植（2026-12-01 D3，ZhuLinsen/daily_stock_analysis #2587，commit bd7b7679）：
    mini-racer wheel 内置的 V8 以 ``--single-threaded`` 编译并共享 PartitionAlloc /
    pointer-compression sandbox——不仅 isolate **构造**，跨线程并发的 JS **求值**
    （eval/execute/call）同样可能触发原生断言（#2586 / PyMiniRacer#100）。
    因此 guard 从"仅串行化构造"升级为"串行化 isolate 入口方法全集合"：
    ``__init__`` / ``eval`` / ``execute`` / ``call`` 共享一把进程级 RLock
    （可重入，覆盖 init 内部再触发 eval 的嵌套场景）。

    ``close`` / ``__del__`` 刻意不包（上游同款理由）：py_mini_racer 用内部后台
    事件循环线程驱动 ``eval()``，GC 终结/``close()`` 里再抢同一把锁存在 ABBA
    锁序反转风险。

做法：
    akshare 中所有会用到 V8 的接口（stock_cyq_em / stock_dividend_cninfo /
    stock_hold_management_detail_cninfo / tool_trade_date_hist_sina 等）都会
    因此经过同一把锁，规避并发创建与并发求值的竞态窗口。

幂等：重复调用 ``install()`` 不会重复包裹。
"""

from __future__ import annotations

import functools
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_PATCH_LOCK = threading.Lock()
_GUARDED_METHODS = ("__init__", "eval", "execute", "call")
_LOCKED_MARKER = "_dsa_mini_racer_locked"
_installed = False


def _is_fully_patched(mini_racer_cls: type) -> bool:
    for method_name in _GUARDED_METHODS:
        orig = getattr(mini_racer_cls, method_name, None)
        if callable(orig) and not getattr(orig, _LOCKED_MARKER, False):
            return False
    return True


def _make_locked_wrapper(orig: Any) -> Any:
    def _locked(self: Any, *args: Any, **kwargs: Any) -> Any:
        with _LOCK:
            return orig(self, *args, **kwargs)

    try:
        functools.wraps(orig)(_locked)
    except (AttributeError, TypeError):
        pass
    setattr(_locked, _LOCKED_MARKER, True)
    return _locked


def patch_class(mini_racer_cls: Any) -> bool:
    """对给定类打点：串行化 ``_GUARDED_METHODS`` 入口方法（幂等）。

    公开入口，便于对任意类（含测试替身）套用同一保护语义。
    """
    if not isinstance(mini_racer_cls, type):
        return False
    if _is_fully_patched(mini_racer_cls):
        return True

    patched = []
    # 打点自身用独立 _PATCH_LOCK（而非 _LOCK）：install 可能从请求中间件等处
    # 重复触发，不应阻塞在某个线程正在执行的 JS 求值上。
    with _PATCH_LOCK:
        for method_name in _GUARDED_METHODS:
            orig = getattr(mini_racer_cls, method_name, None)
            if not callable(orig) or getattr(orig, _LOCKED_MARKER, False):
                continue
            setattr(mini_racer_cls, method_name, _make_locked_wrapper(orig))
            patched.append(method_name)
    return True


def install() -> bool:
    """给 ``py_mini_racer.MiniRacer`` 的 isolate 入口方法套上进程级串行化锁（幂等）。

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

    cls = _mr_module.MiniRacer
    if not patch_class(cls):
        return _is_fully_patched(cls)

    _installed = True
    logger.info(
        "[MiniRacerGuard] 已串行化 V8 isolate 入口（%s），规避并发初始化/求值原生崩溃",
        "/".join(_GUARDED_METHODS),
    )
    return True
