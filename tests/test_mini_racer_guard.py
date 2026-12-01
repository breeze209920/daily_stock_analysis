# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D3，#2587）：``src.core.mini_racer_guard`` 回归测试。

覆盖：并发调用串行化（任一时刻至多 1 线程进入守卫方法）、RLock 重入
（init 内再触发 eval）、幂等重复打点、close 不被包裹（防 ABBA 锁序反转）。
"""
from __future__ import annotations

import concurrent.futures
import threading
import time

from src.core import mini_racer_guard
from src.core.mini_racer_guard import patch_class


class FakeMiniRacer:
    def __init__(self) -> None:
        with self._state_lock:
            self._state["active"] += 1
            self._state["max_active"] = max(self._state["max_active"], self._state["active"])
        try:
            time.sleep(0.01)
            # init 持锁期间重入 eval（必须靠 RLock 而非 Lock 才不死锁）
            self.eval("init")
        finally:
            with self._state_lock:
                self._state["active"] -= 1

    def eval(self, code: str) -> str:
        return f"eval:{code}"

    def execute(self, expr: str) -> str:
        return self.eval(f"exec:{expr}")

    def call(self, fn: str, arg: int) -> str:
        return self.execute(f"{fn}({arg})")

    def close(self) -> None:  # 不应被包裹
        return None


def _fresh_patch(cls):
    """对类做干净打点（若已被此前用例包过先还原）。"""
    for name in mini_racer_guard._GUARDED_METHODS:
        orig = getattr(cls, name, None)
        if orig is not None and getattr(orig, mini_racer_guard._LOCKED_MARKER, False):
            setattr(cls, name, orig.__wrapped__)
    assert patch_class(cls) is True


def test_guard_serializes_concurrent_calls_and_allows_reentry() -> None:
    state = {"active": 0, "max_active": 0}
    state_lock = threading.Lock()

    cls = type(
        "FakeMR",
        (FakeMiniRacer,),
        {"_state": state, "_state_lock": state_lock},
    )
    _fresh_patch(cls)

    def worker(idx: int) -> str:
        mr = cls()
        return mr.call("fn", idx)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(8)))

    assert results == [f"eval:exec:fn({i})" for i in range(8)]
    # 串行化生效：任一时刻进入 __init__ 的线程数恒为 1
    assert state["max_active"] == 1


def test_guard_excludes_close_from_wrapping() -> None:
    cls = type("FakeMR2", (FakeMiniRacer,), {})
    _fresh_patch(cls)

    assert not getattr(cls.close, mini_racer_guard._LOCKED_MARKER, False)
    assert getattr(cls.eval, mini_racer_guard._LOCKED_MARKER, False)
    assert getattr(cls.execute, mini_racer_guard._LOCKED_MARKER, False)
    assert getattr(cls.call, mini_racer_guard._LOCKED_MARKER, False)
    assert getattr(cls.__init__, mini_racer_guard._LOCKED_MARKER, False)


def test_patch_class_is_idempotent() -> None:
    cls = type("FakeMR3", (FakeMiniRacer,), {})
    assert patch_class(cls) is True
    first_eval = cls.eval
    assert patch_class(cls) is True
    assert cls.eval is first_eval  # 不会二次包裹
