# -*- coding: utf-8 -*-
"""跨平台单实例锁回归测试（API 端口锁 / 批处理任务锁共用）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from src.utils.single_instance import SingleInstanceLock, acquire_port_lock


def test_second_lock_fails_until_release(tmp_path):
    first = SingleInstanceLock("pytest_lock_a", lock_dir=tmp_path)
    second = SingleInstanceLock("pytest_lock_a", lock_dir=tmp_path)

    assert first.acquire() is True
    assert second.acquire() is False
    assert first.owner_pid() == str(os.getpid())
    # 跨进程也可读回持有者 PID（Windows 字节锁下从偏移 1 读取）
    assert second.owner_pid() == str(os.getpid())

    first.release()
    assert second.acquire() is True
    second.release()


def test_port_lock_rejects_duplicate_instance(tmp_path):
    held = acquire_port_lock(18000, lock_dir=tmp_path)
    assert held is not None
    try:
        assert acquire_port_lock(18000, lock_dir=tmp_path) is None
        other = acquire_port_lock(18001, lock_dir=tmp_path)
        assert other is not None
        other.release()
    finally:
        held.release()


def test_lock_held_by_other_process_is_detected(tmp_path):
    holder = (
        "import os, sys, time\n"
        "from src.utils.single_instance import SingleInstanceLock\n"
        "lock = SingleInstanceLock('pytest_lock_b', lock_dir=sys.argv[1])\n"
        "print(('ACQUIRED ' if lock.acquire() else 'BUSY ') + str(os.getpid()), flush=True)\n"
        "time.sleep(30)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder, str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        line = proc.stdout.readline().strip()
        assert line.startswith("ACQUIRED "), proc.stderr.read() if not line else line
        child_pid = line.split(" ", 1)[1]
        probe = SingleInstanceLock("pytest_lock_b", lock_dir=tmp_path)
        assert probe.acquire() is False
        assert probe.owner_pid() == child_pid
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
