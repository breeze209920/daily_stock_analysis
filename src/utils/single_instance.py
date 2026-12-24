# -*- coding: utf-8 -*-
"""跨平台单实例锁：防止同一端口启动多个 API 服务进程。

背景：2026-12-24 冒烟发现 ``run_server_guard.py`` 托管的 ``server.py`` 与手工
启动的 ``main.py --serve-only`` 可同时监听 8000（0.0.0.0 与 127.0.0.1 在
Windows 下可并存），两个进程共享同一批 SQLite 文件并互相争锁，导致
``database is locked`` 500 与内存翻倍。

实现：对 ``data/.server_<key>.lock`` 加进程级非阻塞文件锁（POSIX flock /
Windows msvcrt.locking），锁文件写入持有者 PID 便于排障。锁随进程退出自动释放。
"""

from __future__ import annotations

import atexit
import os
from pathlib import Path
from typing import Optional


def _default_lock_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "data"


class SingleInstanceLock:
    """基于文件锁的单实例保护。"""

    def __init__(self, name: str, lock_dir: Optional[Path] = None) -> None:
        safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in str(name))
        base = Path(lock_dir) if lock_dir is not None else _default_lock_dir()
        self.path = base / f".{safe_name}.lock"
        self._handle = None
        self._released = False

    def _try_lock(self, handle) -> bool:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def acquire(self) -> bool:
        """尝试获取锁；成功返回 True，已被其他进程持有返回 False。"""
        if self._handle is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = open(self.path, "a+b")  # noqa: SIM115 - 锁句柄需持有到进程退出
        except OSError:
            # Windows 上 mscrvt.locking 锁定字节 0 后，其他进程连 open("a+b")
            # 都可能被拒绝（PermissionError）；这与「已有实例持锁」等价，返回 False
            # 让启动方走优雅拒绝，而不是崩溃。
            return False
        if not self._try_lock(handle):
            handle.close()
            return False
        try:
            # 第 0 字节留作锁定位，PID 从偏移 1 开始写——Windows 的字节区间锁会拒绝
            # 其他进程读取被锁区间（含字节 0），写在第 1 字节起才能被 owner_pid 读回。
            handle.seek(0)
            handle.truncate()
            handle.write(b"\x00" + str(os.getpid()).encode("ascii"))
            handle.flush()
        except OSError:
            pass
        self._handle = handle
        self._released = False
        atexit.register(self.release)
        return True

    def release(self) -> None:
        if self._released or self._handle is None:
            return
        self._released = True
        handle = self._handle
        self._handle = None
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            handle.close()
        except OSError:
            pass

    def owner_pid(self) -> Optional[str]:
        """读取锁文件中的持有者 PID（仅用于错误提示，可能为空）。"""
        try:
            with open(self.path, "rb") as handle:
                handle.seek(1)
                raw = handle.read()
        except OSError:
            return None
        text = raw.decode("utf-8", "ignore").strip("\x00 \r\n\t")
        return text or None


def acquire_port_lock(port: int, lock_dir: Optional[Path] = None) -> Optional[SingleInstanceLock]:
    """按端口获取单实例锁；成功返回锁对象，失败返回 None。"""
    lock = SingleInstanceLock(f"server_{int(port)}", lock_dir=lock_dir)
    return lock if lock.acquire() else None
