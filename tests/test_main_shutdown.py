# -*- coding: utf-8 -*-
"""优雅关闭链路回归测试（对应 ``main.serve_until_api_stops`` 等）。

锁定契约：
- 无 uvicorn 句柄时退回原有 sleep 循环，``KeyboardInterrupt`` 后返回 0（不触发 os._exit）；
- 有句柄时：收到 SIGINT/SIGTERM 置 ``uvicorn_server.should_exit=True``，等待线程退出后
  以 ``os._exit(0)`` 结束（绕过解释器终结阶段对非守护线程池的 join）。
"""

from __future__ import annotations

import pytest

import main


class _FakeServer:
    def __init__(self) -> None:
        self.should_exit = False

    def __repr__(self) -> str:  # pragma: no cover - 便于失败信息
        return f"_FakeServer(should_exit={self.should_exit})"


class _FakeThread:
    def __init__(self, *, alive: bool = True) -> None:
        self.alive = alive
        self.join_timeout = None

    def is_alive(self) -> bool:
        return self.alive

    def join(self, timeout=None) -> None:
        self.join_timeout = timeout
        self.alive = False


def test_install_shutdown_handler_sets_should_exit(monkeypatch):
    installed = {}
    monkeypatch.setattr(main.signal, "signal", lambda sig, handler: installed.setdefault(sig, handler))

    server = _FakeServer()
    main._install_api_shutdown_handlers(server)

    handler = installed[main.signal.SIGINT]
    handler(main.signal.SIGINT, None)
    assert server.should_exit is True
    assert main.signal.SIGTERM in installed


def test_serve_until_api_stops_without_handle_falls_back(monkeypatch):
    def _raise_interrupt(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(main.time, "sleep", _raise_interrupt)
    exited = []
    monkeypatch.setattr(main.os, "_exit", lambda code: exited.append(code))

    rc = main.serve_until_api_stops(None, None)

    assert rc == 0
    assert exited == []  # 无句柄时不应强制退出


def test_serve_until_api_stops_exits_after_thread_finishes(monkeypatch):
    installed = {}
    monkeypatch.setattr(main.signal, "signal", lambda sig, handler: installed.setdefault(sig, handler))
    exited = []
    monkeypatch.setattr(main.os, "_exit", lambda code: exited.append(code))

    server = _FakeServer()
    server.should_exit = True  # 直接进入关闭等待
    thread = _FakeThread(alive=True)

    rc = main.serve_until_api_stops(server, thread)

    assert rc == 0
    assert thread.join_timeout == main.API_SHUTDOWN_GRACE_SECONDS
    assert exited == [0]  # 绕过解释器终结强制退出


def test_serve_until_api_stops_waits_for_signal_then_exits(monkeypatch):
    installed = {}
    monkeypatch.setattr(main.signal, "signal", lambda sig, handler: installed.setdefault(sig, handler))
    exited = []
    monkeypatch.setattr(main.os, "_exit", lambda code: exited.append(code))

    server = _FakeServer()
    thread = _FakeThread(alive=True)

    sleep_calls = []

    def _sleep(_seconds):
        sleep_calls.append(_seconds)
        # 模拟运行中收到 SIGTERM：置 should_exit 使线程随之结束
        installed[main.signal.SIGTERM](main.signal.SIGTERM, None)
        thread.alive = False

    monkeypatch.setattr(main.time, "sleep", _sleep)

    rc = main.serve_until_api_stops(server, thread)

    assert rc == 0
    assert server.should_exit is True
    assert sleep_calls  # 确实经历过等待循环
    assert exited == [0]
