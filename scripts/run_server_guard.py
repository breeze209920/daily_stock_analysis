#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FastAPI 服务进程守护：``server.py`` 异常退出或健康检查失败时自动重启。

用法::

    python scripts/run_server_guard.py
    API_PORT=8001 python scripts/run_server_guard.py

设计:
- 子进程直接继承当前 stdout/stderr，日志仍落在启动重定向的同一个文件；
- 退出后按指数退避重启（默认 3s → 60s），稳定运行一段时间后重置退避；
- 窗口期内重启次数超过上限（默认 600s 内 20 次）则放弃并以非 0 退出，避免崩溃循环；
- 启动宽限期内不探测健康，之后周期性请求 ``/api/v1/health``，连续失败则判定僵死并重启；
- Ctrl+C / SIGTERM 会先转发给子进程，优雅退出后再结束守护。

所有参数均可通过环境变量覆盖，不写死端口与路径。
"""

from __future__ import annotations

import atexit
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_ENTRY_RAW = (os.getenv("SERVER_GUARD_ENTRY", "") or "server.py").strip()
SERVER_SCRIPT = Path(_ENTRY_RAW) if Path(_ENTRY_RAW).is_absolute() else ROOT / _ENTRY_RAW

LOG_PREFIX = "[server-guard]"


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


def _env_int(name: str, default: int, minimum: int = 0) -> int:
    return int(_env_float(name, float(default), float(minimum)))


# 重启策略
RESTART_DELAY = _env_float("SERVER_GUARD_RESTART_DELAY", 3.0, 0.5)
MAX_RESTART_DELAY = _env_float("SERVER_GUARD_MAX_DELAY", 60.0, RESTART_DELAY)
MAX_RESTARTS = _env_int("SERVER_GUARD_MAX_RESTARTS", 20, 1)
RESTART_WINDOW_S = _env_float("SERVER_GUARD_WINDOW_S", 600.0, 60.0)
STABLE_RESET_S = _env_float("SERVER_GUARD_STABLE_RESET_S", 180.0, 10.0)

# 健康探测
STARTUP_GRACE = _env_float("SERVER_GUARD_STARTUP_GRACE", 120.0, 0.0)
HEALTH_INTERVAL = _env_float("SERVER_GUARD_HEALTH_INTERVAL", 30.0, 5.0)
HEALTH_TIMEOUT = _env_float("SERVER_GUARD_HEALTH_TIMEOUT", 5.0, 1.0)
HEALTH_FAILS_TO_RESTART = _env_int("SERVER_GUARD_HEALTH_FAILS", 3, 1)
HEALTH_PATH = (os.getenv("SERVER_GUARD_HEALTH_PATH", "") or "/api/v1/health").strip()

# 日志：默认追加到 logs/server_guard.log，子进程输出一并写入；置空字符串可关闭文件日志。
_LOG_FILE_RAW = (os.getenv("SERVER_GUARD_LOG_FILE", "logs/server_guard.log") or "").strip()
LOG_FILE = (
    (Path(_LOG_FILE_RAW) if Path(_LOG_FILE_RAW).is_absolute() else ROOT / _LOG_FILE_RAW)
    if _LOG_FILE_RAW else None
)

# 日志轮转：按大小切分，默认单文件 20MB、保留 3 个历史备份（置 0 关闭轮转）。
# 子进程继承的是追加写句柄，Windows 下无法 rename，故采用「复制备份 + 原地截断」
# （logrotate copytruncate 同思路）：守护与子进程都以 O_APPEND 写入，截断后下一次
# 写入自然落到新 EOF，无需重启子进程。
LOG_MAX_BYTES = _env_int("SERVER_GUARD_LOG_MAX_BYTES", 20 * 1024 * 1024, 0)
LOG_BACKUP_COUNT = _env_int("SERVER_GUARD_LOG_BACKUPS", 3, 0)
LOG_ROTATE_CHECK_INTERVAL = 30.0  # 轮转检查最小间隔（秒），避免主循环每秒 stat

_stop_requested = False
_log_handle = None
_last_rotate_check = 0.0


def _rotate_log(force: bool = False) -> bool:
    """日志超过阈值时轮转（复制备份 + 原地截断），返回本次是否发生轮转。"""
    global _last_rotate_check
    if LOG_FILE is None or LOG_MAX_BYTES <= 0:
        return False
    now = time.time()
    if not force and now - _last_rotate_check < LOG_ROTATE_CHECK_INTERVAL:
        return False
    _last_rotate_check = now
    try:
        size = LOG_FILE.stat().st_size
    except OSError:
        return False
    if size < LOG_MAX_BYTES:
        return False
    try:
        if LOG_BACKUP_COUNT > 0:
            for idx in range(LOG_BACKUP_COUNT, 1, -1):
                src = LOG_FILE.with_name(f"{LOG_FILE.name}.{idx - 1}")
                dst = LOG_FILE.with_name(f"{LOG_FILE.name}.{idx}")
                if src.exists():
                    os.replace(src, dst)
            shutil.copyfile(LOG_FILE, LOG_FILE.with_name(f"{LOG_FILE.name}.1"))
        with open(LOG_FILE, "r+b") as handle:
            handle.truncate(0)
    except OSError as exc:
        print(f"{LOG_PREFIX} 日志轮转失败 {LOG_FILE}: {exc}", flush=True)
        return False
    return True


def _log(message: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {LOG_PREFIX} {message}"
    print(line, flush=True)
    if _log_handle is not None:
        try:
            _log_handle.write(line + "\n")
            _log_handle.flush()
        except (OSError, ValueError):
            pass


def _handle_signal(signum: int, _frame) -> None:  # noqa: ANN001 - signal 回调签名固定
    global _stop_requested
    _stop_requested = True
    _log(f"收到信号 {signum}，准备停止服务与守护进程")


def _probe_host() -> str:
    host = (os.getenv("API_HOST", "") or "0.0.0.0").strip()
    if host in ("0.0.0.0", "::", "[::]", ""):
        return "127.0.0.1"
    return host


def _probe_port() -> int:
    try:
        return int(os.getenv("API_PORT", "8000") or 8000)
    except ValueError:
        return 8000


def _health_ok() -> bool:
    url = f"http://{_probe_host()}:{_probe_port()}{HEALTH_PATH}"
    try:
        with urllib.request.urlopen(url, timeout=HEALTH_TIMEOUT) as response:
            return 200 <= int(response.status) < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _port_in_use() -> bool:
    """启动前探测端口是否已有监听，避免旧实例占用导致子进程反复崩溃。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            return sock.connect_ex((_probe_host(), _probe_port())) == 0
    except OSError:
        return False


def _spawn() -> subprocess.Popen:
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    _log(f"启动服务: {sys.executable} {SERVER_SCRIPT.name}")
    return subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT)],
        cwd=str(ROOT),
        env=env,
        stdout=_log_handle,
        stderr=subprocess.STDOUT if _log_handle is not None else None,
    )


def _stop_child(proc: subprocess.Popen, reason: str) -> None:
    if proc.poll() is not None:
        return
    _log(f"{reason}，停止子进程 pid={proc.pid}")
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        _log("子进程未在 10s 内退出，强制结束")
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def main() -> int:
    global _log_handle

    # Windows 下中文日志在管道/重定向场景可能落到 cp936，统一成 UTF-8 避免乱码。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    if LOG_FILE is not None:
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            _log_handle = open(LOG_FILE, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - 进程级日志需常驻
            atexit.register(_log_handle.close)
            if _rotate_log(force=True):
                _log(f"启动时日志已超过 {LOG_MAX_BYTES} 字节，已轮转（保留 {LOG_BACKUP_COUNT} 个备份）")
        except OSError as exc:
            print(f"{LOG_PREFIX} 无法打开日志文件 {LOG_FILE}: {exc}", flush=True)

    if not SERVER_SCRIPT.is_file():
        _log(f"未找到入口文件: {SERVER_SCRIPT}")
        return 2

    if _port_in_use():
        _log(
            f"端口 {_probe_host()}:{_probe_port()} 已被占用，请先停止旧实例再启动守护"
        )
        return 3

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    restarts: list = []
    delay = RESTART_DELAY
    exit_code = 0

    while not _stop_requested:
        started_at = time.time()
        proc = _spawn()
        next_health = started_at + STARTUP_GRACE + HEALTH_INTERVAL
        health_fails = 0

        while not _stop_requested:
            code = proc.poll()
            if code is not None:
                exit_code = code
                break
            now = time.time()
            if now >= next_health:
                if _health_ok():
                    health_fails = 0
                else:
                    health_fails += 1
                    _log(f"健康检查失败 {health_fails}/{HEALTH_FAILS_TO_RESTART}")
                    if health_fails >= HEALTH_FAILS_TO_RESTART:
                        _stop_child(proc, "连续健康检查失败")
                        exit_code = -1
                        break
                next_health = now + HEALTH_INTERVAL
            if _rotate_log():
                _log(f"日志超过 {LOG_MAX_BYTES} 字节，已轮转（保留 {LOG_BACKUP_COUNT} 个备份）")
            time.sleep(1.0)

        if _stop_requested:
            _stop_child(proc, "守护进程退出")
            break

        ran_for = time.time() - started_at
        _log(f"服务退出 code={exit_code}，本次运行 {ran_for:.0f}s")

        now = time.time()
        restarts = [ts for ts in restarts if now - ts <= RESTART_WINDOW_S]
        if len(restarts) >= MAX_RESTARTS:
            _log(
                f"{RESTART_WINDOW_S:.0f}s 内已重启 {len(restarts)} 次，超过上限 "
                f"{MAX_RESTARTS}，停止守护以免崩溃循环"
            )
            return 1
        restarts.append(now)

        if ran_for >= STABLE_RESET_S:
            delay = RESTART_DELAY
        _log(f"{delay:.1f}s 后重启服务")
        deadline = time.time() + delay
        while not _stop_requested and time.time() < deadline:
            time.sleep(0.5)
        delay = min(MAX_RESTART_DELAY, max(RESTART_DELAY, delay * 2))

    _log("守护进程已退出")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
