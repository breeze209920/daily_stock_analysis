# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - 主调度程序
===================================

职责：
1. 协调各模块完成股票分析流程
2. 实现低并发的线程池调度
3. 全局异常处理，确保单股失败不影响整体
4. 提供命令行入口

使用方式：
    python main.py              # 正常运行
    python main.py --debug      # 调试模式
    python main.py --dry-run    # 仅获取数据不分析

交易理念（已融入分析）：
- 严进策略：不追高，乖离率 > 5% 不买入
- 趋势交易：只做 MA5>MA10>MA20 多头排列
- 效率优先：关注筹码集中度好的股票
- 买点偏好：缩量回踩 MA5/MA10 支撑
"""
from __future__ import annotations

import json
import multiprocessing
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import apscheduler  # noqa: F401
except ImportError:
    pass

from dotenv import dotenv_values

from src.config import setup_env

_INITIAL_PROCESS_ENV = dict(os.environ)
setup_env()

# 进程级保护：串行化 py_mini_racer(V8) 的 isolate 构造，规避并发初始化原生崩溃。
from src.core.mini_racer_guard import install as _install_mini_racer_guard  # noqa: E402

_install_mini_racer_guard()

# 代理配置 - 通过 USE_PROXY 环境变量控制，默认关闭
# GitHub Actions 环境自动跳过代理配置
if os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("USE_PROXY", "false").lower() == "true":
    # 本地开发环境，启用代理（可在 .env 中配置 PROXY_HOST 和 PROXY_PORT）
    proxy_host = os.getenv("PROXY_HOST", "127.0.0.1")
    proxy_port = os.getenv("PROXY_PORT", "10809")
    proxy_url = f"http://{proxy_host}:{proxy_port}"
    os.environ["http_proxy"] = proxy_url
    os.environ["https_proxy"] = proxy_url

if os.getenv("DSA_PACKAGED_ALPHASIFT_IMPORT_PROBE") == "1":
    import importlib
    import sys

    try:
        importlib.import_module("alphasift.dsa_adapter")
    except Exception as exc:  # noqa: BLE001 - 启动早期 logger 未就绪，错误输出到 stderr（审计 H3 第八批）
        print(f"ERROR: packaged AlphaSift adapter import failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print("OK: packaged AlphaSift adapter import succeeded")
    sys.exit(0)

import argparse
import logging
import sys
import time
from datetime import datetime

from src.config import Config, get_config
from src.logging_config import setup_logging
from src.services.stock_code_utils import resolve_index_stock_code_for_analysis
from src.services.stock_list_parser import split_stock_list
from src.webui_frontend import prepare_webui_frontend_assets

logger = logging.getLogger(__name__)
_RUNTIME_ENV_FILE_KEYS = set()
_PUBLIC_BIND_HOSTS = frozenset({"0.0.0.0", "::", "[::]", "*"})


def _get_active_env_path() -> Path:
    env_file = os.getenv("ENV_FILE")
    if env_file:
        return Path(env_file)
    return Path(__file__).resolve().parent / ".env"


def _is_public_bind_host(host: str) -> bool:
    return (host or "").strip().lower() in _PUBLIC_BIND_HOSTS


def _warn_if_public_webui_without_auth(host: str) -> None:
    if not _is_public_bind_host(host):
        return

    from src.auth import is_auth_enabled

    if is_auth_enabled():
        return
    logger.warning(
        "WEBUI_HOST=%s binds the Web UI to a public interface while "
        "ADMIN_AUTH_ENABLED=false. Keep this service behind a trusted network "
        "boundary or enable admin authentication before exposing it.",
        host,
    )


def _read_active_env_values() -> Optional[Dict[str, str]]:
    env_path = _get_active_env_path()
    if not env_path.exists():
        return {}

    try:
        values = dotenv_values(env_path)
    except Exception as exc:  # pragma: no cover - defensive branch  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
        logger.warning("读取配置文件 %s 失败，继续沿用当前环境变量: %s", env_path, exc)
        return None

    return {
        str(key): "" if value is None else str(value)
        for key, value in values.items()
        if key is not None
    }


_ACTIVE_ENV_FILE_VALUES = _read_active_env_values() or {}
_RUNTIME_ENV_FILE_KEYS = {
    key for key in _ACTIVE_ENV_FILE_VALUES
    if key not in _INITIAL_PROCESS_ENV
}

# setup_env() already ran at import time above.
_env_bootstrapped = True


def _bootstrap_environment() -> None:
    """Load .env and apply optional local proxy settings.

    Guarded to be idempotent so it can safely be called from lazy-import
    paths used by API / bot consumers.
    """
    global _env_bootstrapped
    if _env_bootstrapped:
        return

    from src.config import setup_env

    setup_env()

    if os.getenv("GITHUB_ACTIONS") != "true" and os.getenv("USE_PROXY", "false").lower() == "true":
        proxy_host = os.getenv("PROXY_HOST", "127.0.0.1")
        proxy_port = os.getenv("PROXY_PORT", "10809")
        proxy_url = f"http://{proxy_host}:{proxy_port}"
        os.environ["http_proxy"] = proxy_url
        os.environ["https_proxy"] = proxy_url

    _env_bootstrapped = True


def _setup_bootstrap_logging(debug: bool = False) -> None:
    """Initialize stderr-only logging before config is loaded.

    File handlers are deferred until ``config.log_dir`` is known (via the
    subsequent ``setup_logging()`` call) so that healthy runs never create
    log files in a hard-coded directory.
    """
    level = logging.DEBUG if debug else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    if not any(
        isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is sys.stderr
        for h in root.handlers
    ):
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(level)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root.addHandler(handler)


def _setup_runtime_logging(log_dir: str, debug: bool = False) -> bool:
    """Switch to configured logging, falling back to console on file I/O errors."""
    try:
        setup_logging(log_prefix="stock_analysis", debug=debug, log_dir=log_dir)
        return True
    except OSError as exc:
        logger.warning(
            "文件日志初始化失败，已降级为控制台日志输出；日志目录 %r 当前不可写或不可创建: %s。"
            "官方 Docker 镜像启动入口会自动修复默认挂载目录权限；若仍失败，"
            "请检查是否使用了 --user、只读挂载、rootless Docker 或 NFS 等限制写入的环境。",
            log_dir,
            exc,
        )
        return False


def _get_stock_analysis_pipeline():
    """Lazily import StockAnalysisPipeline for external consumers.

    Also ensures env/proxy bootstrap has run so that API / bot consumers
    that never call ``main()`` still get ``USE_PROXY`` applied.
    """
    _bootstrap_environment()
    from src.core.pipeline import StockAnalysisPipeline as _Pipeline

    return _Pipeline


class _LazyPipelineDescriptor:
    """Descriptor that resolves StockAnalysisPipeline on first attribute access."""

    _resolved = None

    def __set_name__(self, owner, name):
        self._name = name

    def __get__(self, obj, objtype=None):
        if self._resolved is None:
            self._resolved = _get_stock_analysis_pipeline()
        return self._resolved


class _ModuleExports:
    StockAnalysisPipeline = _LazyPipelineDescriptor()


_exports = _ModuleExports()


def __getattr__(name: str):
    if name == "StockAnalysisPipeline":
        return _exports.StockAnalysisPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _reload_env_file_values_preserving_overrides() -> None:
    """Refresh `.env`-managed env vars without clobbering process env overrides."""
    global _RUNTIME_ENV_FILE_KEYS

    latest_values = _read_active_env_values()
    if latest_values is None:
        return

    managed_keys = {
        key for key in latest_values
        if key not in _INITIAL_PROCESS_ENV
    }

    for key in _RUNTIME_ENV_FILE_KEYS - managed_keys:
        os.environ.pop(key, None)

    for key in managed_keys:
        os.environ[key] = latest_values[key]

    _RUNTIME_ENV_FILE_KEYS = managed_keys


from src.cli.parser import parse_arguments

# 审计 M17：分析编排器下沉至 src/core/analysis_orchestration（CLI/定时/bot 共用）。
# 保留名字转发：main 内部调用点、run_scheduled_analysis 与既有测试的
# patch("main.run_full_analysis") 均继续生效。
from src.core.analysis_orchestration import (  # noqa: E402
    _run_market_review_with_shared_lock,
    run_full_analysis,
)


def run_scheduled_analysis(
    config: Config,
    args: argparse.Namespace,
    stock_codes: Optional[List[str]] = None,
) -> bool:
    """Run scheduled analysis with failures propagated to the scheduler."""
    return run_full_analysis(config, args, stock_codes, raise_errors=True)


def _run_analysis_with_runtime_scheduler_lock(
    config: Config,
    args: argparse.Namespace,
    stock_codes: Optional[List[str]] = None,
) -> None:
    from src.services.runtime_scheduler import run_with_global_analysis_lock

    # Keep startup/triggered analysis in sync with API runtime scheduler and
    # run-now entrypoint. Blocking is expected here because startup paths should
    # wait for an in-flight job before returning a response.
    run_with_global_analysis_lock(
        task_runner=run_full_analysis,
        config=config,
        args=args,
        stock_codes=stock_codes,
        blocking=True,
    )


def _port_has_live_listener(host: str, port: int, timeout: float = 0.3) -> bool:
    """探测目标端口是否已有服务在监听（含另一个本系统实例）。

    为什么需要它：``start_api_server`` 的 ``bind`` 预检设置了 ``SO_REUSEADDR``，
    在 Windows 上该选项允许两个进程重复绑定同一个 LISTENING 端口；结果是第二个
    实例能"启动成功"却抢不到流量，但它的整套后台调度线程照常运行，与第一个实例
    重复抓数/精算，负载翻倍并把事件循环拖垮（前端表现为「网络连接异常 / 请求超时」）。
    ``bind`` 预检仍保留用于挡住非本系统的其他占用；这里再加一层 connect 探测，
    专门识别"已有活服务"并拒绝启动重复实例。

    探测是尽力而为：连接失败、超时或任何异常都视为"无活服务"，不影响正常首次启动。
    """
    import socket

    # 通配地址不能用于 connect，回落到回环地址探测本机监听。
    probe_host = host
    if host in ("0.0.0.0", "::", ""):
        probe_host = "127.0.0.1" if ":" not in host else "::1"
    probe = socket.socket(
        socket.AF_INET6 if ":" in probe_host else socket.AF_INET,
        socket.SOCK_STREAM,
    )
    try:
        probe.settimeout(timeout)
        probe.connect((probe_host, port))
        return True
    except (OSError, AttributeError):
        # AttributeError 兼容只实现了 bind/close 的测试替身；生产 socket 不会触发。
        return False
    finally:
        probe.close()


_HELD_SERVER_LOCKS: list = []


def start_api_server(host: str, port: int, config: Config) -> Tuple[Any, threading.Thread]:
    """
    在后台线程启动 FastAPI 服务

    Args:
        host: 监听地址
        port: 监听端口
        config: 配置对象

    Returns:
        ``(uvicorn_server, thread)``：供调用方监督优雅关闭使用。
    """
    import socket
    import threading

    import uvicorn

    probe = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        # 允许复用 TIME_WAIT 端口，避免 kill 旧进程后立即重启报 Address already in use
        if hasattr(probe, "setsockopt"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, port))
    except OSError as exc:
        raise RuntimeError(f"FastAPI port is not available: {host}:{port}") from exc
    finally:
        probe.close()

    # 二次探测：bind 成功后仍可能有活服务在监听（Windows SO_REUSEADDR 语义）。
    # 拒绝启动第二个实例，避免重复后台调度把事件循环拖垮。
    if _port_has_live_listener(host, port):
        raise RuntimeError(
            f"FastAPI port already has a live listener: {host}:{port} "
            "(另一个服务实例正在运行，拒绝重复启动)"
        )

    # 文件级单实例锁：端口探测存在竞态（0.0.0.0 与 127.0.0.1 可同时 bind），
    # 用进程级文件锁保证同一端口只有一个 API 实例持有写库资格。
    from src.utils.single_instance import acquire_port_lock

    instance_lock = acquire_port_lock(port)
    if instance_lock is None:
        raise RuntimeError(
            f"Another API server instance is already running on port {port} "
            "(data/.server_%s.lock 被占用，拒绝重复启动)" % port
        )
    _HELD_SERVER_LOCKS.append(instance_lock)

    level_name = (config.log_level or "INFO").lower()
    use_config_signal_handlers = True
    uvicorn_kwargs = {
        "host": host,
        "port": port,
        "log_level": level_name,
        # 保持连接超时：比多数反向代理 read_timeout(60s) 宽裕，
        # 防止 SSE 长连接被代理层意外切断触发 502。
        "timeout_keep_alive": 75,
        # 优雅关闭超时：给正在执行的任务留出清理时间即可。
        # 该值直接决定发布重启时网关 502 窗口的长短（实测 10s 会让停机阶段占满
        # 整个窗口），压到 3s 后长请求提前结束、前端靠 1s/3s 重试自愈。
        "timeout_graceful_shutdown": 3,
    }
    # Import the ASGI app object in the calling thread instead of handing uvicorn
    # the "api.app:app" import string. With the string, uvicorn imports the app
    # lazily inside the server thread, and that import (litellm + the full app
    # tree, ~10s+ on constrained hosts) runs inside the startup probe window
    # below, tripping the 3.0s timeout and causing a restart loop on slower
    # machines. Importing first keeps the heavy work out of the probe window;
    # genuine import failures still surface immediately to the caller.
    from api.app import app as fastapi_app

    try:
        uvicorn_config = uvicorn.Config(
            fastapi_app,
            install_signal_handlers=False,
            **uvicorn_kwargs,
        )
    except TypeError:
        # Older uvicorn versions do not accept install_signal_handlers in
        # Config; fall back and only disable signal handling via Server attribute
        # when it's a boolean flag.
        use_config_signal_handlers = False
        uvicorn_config = uvicorn.Config(
            fastapi_app,
            **uvicorn_kwargs,
        )
    uvicorn_server = uvicorn.Server(config=uvicorn_config)
    if not use_config_signal_handlers:
        install_signal_handlers = getattr(uvicorn_server, "install_signal_handlers", None)
        if isinstance(install_signal_handlers, bool):
            uvicorn_server.install_signal_handlers = False

    startup_error: list[BaseException] = []

    def run_server():
        try:
            uvicorn_server.run()
        except Exception as exc:  # noqa: BLE001 - surface startup issues to caller promptly
            startup_error.append(exc)

    thread = threading.Thread(target=run_server, daemon=True, name="uvicorn-server")
    thread.start()

    timeout_seconds = 300.0
    wait_deadline = time.time() + timeout_seconds
    while time.time() < wait_deadline:
        if startup_error:
            raise RuntimeError(
                f"FastAPI server failed to start: {host}:{port}; {startup_error[0]}"
            )
        if uvicorn_server.started:
            logger.info(f"FastAPI 服务已启动: http://{host}:{port}")
            return uvicorn_server, thread
        if not thread.is_alive():
            break
        time.sleep(0.05)

    if startup_error:
        raise RuntimeError(f"FastAPI server failed to start: {host}:{port}; {startup_error[0]}")
    if uvicorn_server.started:
        logger.info(f"FastAPI 服务已启动: http://{host}:{port}")
        return uvicorn_server, thread
    if not thread.is_alive():
        raise RuntimeError(f"FastAPI 服务器启动后立即退出: {host}:{port}")

    raise RuntimeError(f"FastAPI 服务在 {timeout_seconds:.1f}s 内未完成启动: {host}:{port}")


# 优雅关闭预算（秒）：需大于 uvicorn 的 timeout_graceful_shutdown(3s)、
# 又要小于 systemd 的 TimeoutStopSec(30s)，避免落回 SIGKILL。
# 原为 12s（配合 10s 的 uvicorn 超时），实测发布重启的 502 窗口近一半耗在这里。
API_SHUTDOWN_GRACE_SECONDS = 5.0


def _flush_logging_handlers() -> None:
    """退出前尽力刷新日志与标准流，避免强制退出丢日志。"""
    import logging

    for handler in list(logging.getLogger().handlers):
        try:
            handler.flush()
        except Exception:  # noqa: BLE001 - 退出阶段尽力而为
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001 - 退出阶段尽力而为
            pass


def _install_api_shutdown_handlers(uvicorn_server: Any) -> None:
    """在主线程安装 SIGINT/SIGTERM 处理器，请求 uvicorn 走优雅关闭。

    为什么不能只依赖默认 KeyboardInterrupt：主线程一抛 KeyboardInterrupt 就会
    直接进入解释器终结，uvicorn 的 lifespan shutdown（取消后台任务、关闭连接池）
    根本不会执行；而终结阶段会 join 默认线程池里仍在跑的同步取数线程（20~48s），
    卡满 systemd TimeoutStopSec 后被 SIGKILL。
    """
    def _handler(signum, _frame):
        logger.info("收到信号 %s，请求 uvicorn 优雅关闭 …", signum)
        try:
            uvicorn_server.should_exit = True
        except Exception:  # noqa: BLE001 - 关闭阶段尽力而为
            pass

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            # 非主线程 / 平台不支持的信号：忽略，退回默认行为
            pass


def serve_until_api_stops(
    api_server: Optional[Any],
    api_thread: Optional[threading.Thread],
) -> int:
    """驻留等待 API 服务结束。

    - 拿到 ``(uvicorn_server, thread)``（``start_api_server`` 的返回值）时：
      安装信号处理器 → 置 ``should_exit`` 触发 uvicorn 优雅关闭（lifespan 清理
      会真正执行）→ 有界等待线程退出 → ``os._exit(0)`` 绕过解释器终结阶段对非
      守护线程池的 join，避免被 systemd SIGKILL。
    - 没有句柄时（例如测试中 mock 掉 ``start_api_server``）：退回原有 sleep 循环，
      保持行为不变。
    """
    if api_server is None or api_thread is None:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            logger.info("\n用户中断，程序退出")
        return 0

    _install_api_shutdown_handlers(api_server)
    try:
        while api_thread.is_alive() and not getattr(api_server, "should_exit", False):
            time.sleep(0.2)
        if api_thread.is_alive():
            api_thread.join(timeout=API_SHUTDOWN_GRACE_SECONDS)
        if api_thread.is_alive():
            logger.warning(
                "FastAPI 优雅关闭在 %.1fs 内未完成，强制退出（避免 systemd SIGKILL）",
                API_SHUTDOWN_GRACE_SECONDS,
            )
        else:
            logger.info("FastAPI 服务已优雅关闭")
    except KeyboardInterrupt:
        logger.info("\n用户中断，程序退出")
    finally:
        _flush_logging_handlers()

    # 关键：绕过解释器终结。否则会 join 默认线程池里仍在跑的同步取数线程，
    # 卡满 systemd TimeoutStopSec 后被 SIGKILL。此处退出码 0 表示正常关闭。
    os._exit(0)
    return 0  # pragma: no cover - os._exit 不会返回


def _is_truthy_env(var_name: str, default: str = "true") -> bool:
    """Parse common truthy / falsy environment values."""
    value = os.getenv(var_name, default).strip().lower()
    return value not in {"0", "false", "no", "off"}


def start_bot_stream_clients(config: Config) -> None:
    """Start bot stream clients when enabled in config."""
    # 启动钉钉 Stream 客户端
    if config.dingtalk_stream_enabled:
        try:
            from bot.platforms import DINGTALK_STREAM_AVAILABLE, start_dingtalk_stream_background
            if DINGTALK_STREAM_AVAILABLE:
                if start_dingtalk_stream_background():
                    logger.info("[Main] Dingtalk Stream client started in background.")
                else:
                    logger.warning("[Main] Dingtalk Stream client failed to start.")
            else:
                logger.warning("[Main] Dingtalk Stream enabled but SDK is missing.")
                logger.warning("[Main] Run: pip install dingtalk-stream")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.error(f"[Main] Failed to start Dingtalk Stream client: {exc}", exc_info=True)

    # 启动飞书 Stream 客户端
    if getattr(config, 'feishu_stream_enabled', False):
        try:
            from bot.platforms import FEISHU_SDK_AVAILABLE, start_feishu_stream_background
            if FEISHU_SDK_AVAILABLE:
                if start_feishu_stream_background():
                    logger.info("[Main] Feishu Stream client started in background.")
                else:
                    logger.warning("[Main] Feishu Stream client failed to start.")
            else:
                logger.warning("[Main] Feishu Stream enabled but SDK is missing.")
                logger.warning("[Main] Run: pip install lark-oapi")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.error(f"[Main] Failed to start Feishu Stream client: {exc}", exc_info=True)


def _resolve_scheduled_stock_codes(stock_codes: Optional[List[str]]) -> Optional[List[str]]:
    """Scheduled runs should always read the latest persisted watchlist."""
    if stock_codes is not None:
        logger.warning(
            "定时模式下检测到 --stocks 参数；计划执行将忽略启动时股票快照，并在每次运行前重新读取最新的 STOCK_LIST。"
        )
    return None


def _reload_runtime_config() -> Config:
    """Reload config from the latest persisted `.env` values for scheduled runs."""
    _reload_env_file_values_preserving_overrides()
    Config.reset_instance()
    from src.agent_core.settings import reset_settings_cache

    reset_settings_cache()  # 审计 M19b：agent_core 子配置缓存同步失效
    return get_config()


def _build_schedule_time_provider(default_schedule_time: str):
    """Read the latest schedule time directly from the active config file.

    Fallback order:
    1. Process-level env override (set before launch) → honour it.
    2. Persisted config file value (written by WebUI) → use it.
    3. Documented system default ``"18:00"`` → always fall back here so
       that clearing SCHEDULE_TIME in WebUI correctly resets the schedule.
    """
    from src.core.config_manager import ConfigManager

    _SYSTEM_DEFAULT_SCHEDULE_TIME = "18:00"
    manager = ConfigManager()

    def _provider() -> str:
        if "SCHEDULE_TIME" in _INITIAL_PROCESS_ENV:
            return os.getenv("SCHEDULE_TIME", default_schedule_time)

        config_map = manager.read_config_map()
        schedule_time = (config_map.get("SCHEDULE_TIME", "") or "").strip()
        if schedule_time:
            return schedule_time
        return _SYSTEM_DEFAULT_SCHEDULE_TIME

    return _provider


def _build_schedule_times_provider(default_schedule_time: str):
    """Read the latest SCHEDULE_TIMES with SCHEDULE_TIME fallback."""
    from src.core.config_manager import ConfigManager
    from src.scheduler import normalize_schedule_times

    _SYSTEM_DEFAULT_SCHEDULE_TIME = "18:00"
    manager = ConfigManager()

    def _provider():
        if "SCHEDULE_TIMES" in _INITIAL_PROCESS_ENV:
            return normalize_schedule_times(
                os.getenv("SCHEDULE_TIMES", ""),
                fallback_time=os.getenv("SCHEDULE_TIME", default_schedule_time),
            )
        if "SCHEDULE_TIME" in _INITIAL_PROCESS_ENV:
            return normalize_schedule_times(
                os.getenv("SCHEDULE_TIMES", ""),
                fallback_time=os.getenv("SCHEDULE_TIME", default_schedule_time),
            )

        config_map = manager.read_config_map()
        schedule_time = (config_map.get("SCHEDULE_TIME", "") or "").strip() or _SYSTEM_DEFAULT_SCHEDULE_TIME
        return normalize_schedule_times(
            config_map.get("SCHEDULE_TIMES", ""),
            fallback_time=schedule_time,
        )

    return _provider


def main() -> int:
    """
    主入口函数

    Returns:
        退出码（0 表示成功）
    """
    # 解析命令行参数
    args = parse_arguments()

    # 在配置加载前先初始化 bootstrap 日志，确保早期失败也能落盘
    try:
        _setup_bootstrap_logging(debug=args.debug)
    except Exception as exc:  # noqa: BLE001 - 日志初始化降级（回退 basicConfig）（审计 H3 第八批）
        logging.basicConfig(
            level=logging.DEBUG if getattr(args, "debug", False) else logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            stream=sys.stderr,
        )
        logger.warning("Bootstrap 日志初始化失败，已回退到 stderr: %s", exc)

    # 加载配置（在 bootstrap logging 之后执行，确保异常有日志）
    try:
        config = get_config()
    except Exception as exc:
        logger.exception("加载配置失败: %s", exc)
        return 1

    # 配置日志（输出到控制台和文件）
    try:
        _setup_runtime_logging(config.log_dir, debug=args.debug)
    except Exception as exc:
        logger.exception("切换到配置日志目录失败: %s", exc)
        return 1

    logger.info("=" * 60)
    logger.info("A股自选股智能分析系统 启动")
    logger.info(f"运行时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("=" * 60)

    # 验证配置
    warnings = config.validate()
    for warning in warnings:
        logger.warning(warning)

    if getattr(args, "check_notify", False):
        from src.services.notification_diagnostics import (
            format_notification_diagnostics,
            run_notification_diagnostics,
        )

        result = run_notification_diagnostics(config)
        print(format_notification_diagnostics(result))
        return 0 if result.ok else 1

    # 解析股票列表（统一为大写 Issue #355）
    stock_codes = None
    if args.stocks:
        stock_codes = [
            resolve_index_stock_code_for_analysis(c)
            for c in split_stock_list(args.stocks)
            if (c or "").strip()
        ]
        logger.info(f"使用命令行指定的股票列表: {stock_codes}")
    elif getattr(args, 'screener', False):
        try:
            from src.services.quant_screening_service import QuantScreeningService
            logger.info("============== 启动企业级 DuckDB 量化全市场选股 ==============")
            qs_service = QuantScreeningService()
            screened_codes = qs_service.run_daily_screening()
            if screened_codes:
                stock_codes = screened_codes
                logger.info(f"DuckDB Screener 选股完成，最终入选标的: {stock_codes}")
            else:
                logger.warning("DuckDB Screener 未能选出股票，回退到系统默认池")
        except Exception as e:
            logger.exception(f"DuckDB Screener 执行失败: {e}")

    # === 处理 --webui / --webui-only 参数，映射到 --serve / --serve-only ===
    if args.webui:
        args.serve = True
    if args.webui_only:
        args.serve_only = True

    # 兼容旧版 WEBUI_ENABLED 环境变量
    if config.webui_enabled and not (args.serve or args.serve_only):
        args.serve = True

    # === 启动 Web 服务 (如果启用) ===
    start_serve = (args.serve or args.serve_only) and os.getenv("GITHUB_ACTIONS") != "true"

    # 兼容旧版 WEBUI_HOST/WEBUI_PORT：如果用户未通过 --host/--port 指定，则使用旧变量
    if start_serve:
        if args.host == '0.0.0.0' and os.getenv('WEBUI_HOST'):
            args.host = os.getenv('WEBUI_HOST')
        if args.port == 8000 and os.getenv('WEBUI_PORT'):
            args.port = int(os.getenv('WEBUI_PORT'))
        _warn_if_public_webui_without_auth(args.host)

    bot_clients_started = False
    api_server_handle: Optional[Tuple[Any, threading.Thread]] = None
    if start_serve:
        from src.services.runtime_scheduler import (
            CLI_SCHEDULER_OWNER_ENV,
            RUNTIME_SCHEDULER_ARGS_ENV,
            RUNTIME_SCHEDULER_FORCE_ENABLED_ENV,
            RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV,
            RUNTIME_SCHEDULER_SUPPRESS_START_ENV,
            RuntimeSchedulerHandoff,
            set_runtime_scheduler_handoff,
        )

        # The API runtime scheduler owns schedules once the Web/API service starts.
        # This keeps Web settings, status, and run-now actions attached to the real
        # scheduler instead of a separate CLI loop.
        os.environ.pop(CLI_SCHEDULER_OWNER_ENV, None)
        suppress_start = bool(args.serve_only)
        if args.serve_only:
            os.environ[RUNTIME_SCHEDULER_SUPPRESS_START_ENV] = "true"
        else:
            os.environ.pop(RUNTIME_SCHEDULER_SUPPRESS_START_ENV, None)
        runtime_schedule_requested = not args.serve_only and (
            args.schedule or config.schedule_enabled
        )
        force_enabled = not args.serve_only and bool(args.schedule)
        if not args.serve_only and args.schedule:
            os.environ[RUNTIME_SCHEDULER_FORCE_ENABLED_ENV] = "true"
        else:
            os.environ.pop(RUNTIME_SCHEDULER_FORCE_ENABLED_ENV, None)
        runtime_run_immediately: Optional[bool] = None
        if runtime_schedule_requested:
            runtime_run_immediately = config.schedule_run_immediately
            if getattr(args, 'no_run_immediately', False):
                runtime_run_immediately = False
            os.environ[RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV] = (
                "true" if runtime_run_immediately else "false"
            )
        else:
            os.environ.pop(RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV, None)
        scheduler_handoff_args = {
            "no_notify": bool(getattr(args, "no_notify", False)),
            "no_market_review": bool(getattr(args, "no_market_review", False)),
            "dry_run": bool(getattr(args, "dry_run", False)),
            "force_run": bool(getattr(args, "force_run", False)),
            "single_notify": bool(getattr(args, "single_notify", False)),
            "no_context_snapshot": bool(getattr(args, "no_context_snapshot", False)),
            "workers": getattr(args, "workers", None),
        }
        # 审计 M9：同进程交接走显式 handoff（env 写入保留一个版本做兼容回落）
        os.environ[RUNTIME_SCHEDULER_ARGS_ENV] = json.dumps(scheduler_handoff_args)
        set_runtime_scheduler_handoff(
            RuntimeSchedulerHandoff(
                suppress_start=suppress_start,
                force_enabled=force_enabled,
                run_immediately=runtime_run_immediately,
                args=scheduler_handoff_args,
            )
        )
        if not prepare_webui_frontend_assets():
            logger.warning("前端静态资源未就绪，继续启动 FastAPI 服务（Web 页面可能不可用）")
        try:
            api_server_handle = start_api_server(host=args.host, port=args.port, config=config)
            bot_clients_started = True
        except Exception as e:
            logger.exception(f"启动 FastAPI 服务失败: {e}")
            if args.serve_only:
                return 1
            start_serve = False

    if bot_clients_started:
        start_bot_stream_clients(config)

    # === 仅 Web 服务模式：不自动执行分析 ===
    if args.serve_only:
        logger.info("模式: 仅 Web 服务")
        logger.info(f"Web 服务运行中: http://{args.host}:{args.port}")
        logger.info("通过 /api/v1/analysis/analyze 接口触发分析")
        logger.info(f"API 文档: http://{args.host}:{args.port}/docs")
        logger.info("按 Ctrl+C 退出...")

        # Kronos 模型后台预热：首次预测请求无需再等待 30-60s 的模型加载。
        # 可用环境变量控制：KRONOS_PRELOAD=0 关闭；KRONOS_MODEL_TYPE=kronos-mini 选择规格。
        if os.environ.get("KRONOS_PRELOAD", "1") != "0":
            def _preload_kronos() -> None:
                try:
                    from src.services.kronos.service import forecast_service
                    model_type = os.environ.get("KRONOS_MODEL_TYPE", "kronos-mini")
                    logger.info("[Kronos] 后台预热模型: %s", model_type)
                    ok = forecast_service._lazy_load(model_type)
                    logger.info("[Kronos] 预热%s: %s", "成功" if ok else "失败(降级规则引擎)", model_type)
                except Exception:
                    logger.exception("[Kronos] 预热异常（已忽略，首次预测时仍会重试加载）")

            threading.Thread(target=_preload_kronos, daemon=True, name="kronos-preload").start()

        # 监督 uvicorn 优雅关闭（见 serve_until_api_stops 说明），避免被 SIGKILL。
        server_pair = api_server_handle or (None, None)
        return serve_until_api_stops(server_pair[0], server_pair[1])

    try:
        # 模式0: 回测
        if getattr(args, 'backtest', False):
            from src.cli.runner import run_backtest_mode
            return run_backtest_mode(args)

        # 模式0.5: 价值评估（盘前/收盘批量评估）
        if getattr(args, 'value_assess', False):
            # 交易日门控检查（--check-trading-day）
            if getattr(args, 'check_trading_day', False):
                import datetime as _dt

                from src.core.trading_calendar import is_market_open
                today = _dt.date.today()
                if not is_market_open('cn', check_date=today):
                    logger.info("[价值评估] 今日（%s）为非交易日，跳过评估。", today)
                    return 2  # exit code 2：非交易日跳过，与工作流约定一致
            session = getattr(args, 'session', None)
            logger.info("[价值评估] 启动批量评估，session=%s", session or "auto")
            import asyncio as _asyncio

            from src.services.stock_value_service import StockValueService as _SVS
            _svc = _SVS()
            result = _asyncio.run(_svc.assess_bar_stocks(session=session, force=True))
            logger.info("[价值评估] 完成：%s", result)
            # 标记本次 session 已运行
            _asyncio.run(_svc.mark_session_run(session or "close"))
            return 0

        # 模式0.6: 生成收盘日报
        if getattr(args, 'generate_daily_review', False):
            logger.info("[价值评估] 生成收盘日报...")
            import asyncio as _asyncio

            from src.reports import render_daily_review
            from src.services.stock_value_service import StockValueService as _SVS
            _svc = _SVS()
            data = _asyncio.run(_svc.generate_daily_review_report())
            md = render_daily_review(data)
            trade_date = data.get("trade_date", "")
            # 打印到日志
            logger.info("\n%s", md)
            # 尝试推送到通知渠道（如有配置）
            try:
                from src.notification import NotificationService
                ns = NotificationService(config)
                # 全局核查 2026-12-01：原 ns.send_text(...) 调用了不存在的
                # 方法（NotificationService 仅 send/send_with_results/
                # send_to_context），AttributeError 被 except 捕获且只记
                # debug——日报推送一直静默失败。改用主通道 send()。
                ns.send(f"📊 {trade_date} 价值评估日报\n\n" + md[:2000])
                logger.info("[价值评估] 日报已推送至通知渠道")
            except Exception as _e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.debug("[价值评估] 通知推送跳过：%s", _e)
            return 0

        # 模式1: 仅大盘复盘
        if args.market_review:
            from src.cli.runner import run_market_review_mode
            return run_market_review_mode(config, args, _run_market_review_with_shared_lock)


        # 模式2: 定时任务模式
        if args.schedule or config.schedule_enabled:
            if start_serve:
                logger.info("模式: Web/API runtime scheduler")
                logger.info(f"Web 服务运行中: http://{args.host}:{args.port}")
                logger.info("Web/API runtime scheduler 已接管定时任务，保存设置会作用于当前进程")
                logger.info("按 Ctrl+C 退出...")
                server_pair = api_server_handle or (None, None)
                return serve_until_api_stops(server_pair[0], server_pair[1])

            logger.info("模式: 定时任务")
            logger.info(f"每日执行时间: {config.schedule_time}")

            # Determine whether to run immediately:
            # Command line arg --no-run-immediately overrides config if present.
            # Otherwise use config (defaults to True).
            should_run_immediately = config.schedule_run_immediately
            if getattr(args, 'no_run_immediately', False):
                should_run_immediately = False

            logger.info(f"启动时立即执行: {should_run_immediately}")

            from src.scheduler import run_with_schedule
            scheduled_stock_codes = _resolve_scheduled_stock_codes(stock_codes)
            schedule_time_provider = _build_schedule_time_provider(config.schedule_time)
            schedule_times_provider = _build_schedule_times_provider(config.schedule_time)

            def scheduled_task():
                runtime_config = _reload_runtime_config()
                
                final_stock_codes = scheduled_stock_codes
                if getattr(args, 'screener', False):
                    try:
                        from src.services.quant_screening_service import QuantScreeningService
                        logger.info("============== 启动企业级 DuckDB 量化全市场选股 (定时任务) ==============")
                        qs_service = QuantScreeningService()
                        screened_codes = qs_service.run_daily_screening()
                        if screened_codes:
                            final_stock_codes = screened_codes
                            logger.info(f"DuckDB Screener 选股完成，最终入选标的: {final_stock_codes}")
                    except Exception as e:
                        logger.exception(f"量化选股执行失败: {e}")
                
                run_full_analysis(runtime_config, args, final_stock_codes)

            background_tasks = []
            if getattr(config, 'agent_event_monitor_enabled', False):
                from src.services.alert_worker import AlertWorker

                interval_minutes = max(1, getattr(config, 'agent_event_monitor_interval_minutes', 5))
                alert_worker = AlertWorker(config_provider=_reload_runtime_config, price_debounce_count=3)

                def event_monitor_task():
                    stats = alert_worker.run_once()
                    triggered_count = stats.get("triggered", 0)
                    if triggered_count:
                        logger.info("[EventMonitor] 本轮触发 %d 条提醒", triggered_count)

                background_tasks.append({
                    "task": event_monitor_task,
                    "interval_seconds": interval_minutes * 60,
                    "run_immediately": True,
                    "name": "agent_event_monitor",
                })

            if getattr(config, "intraday_execution_enabled", False):
                from src.services.intraday_execution_service import IntradayExecutionService

                intraday_executor = IntradayExecutionService()
                interval_seconds = getattr(config, "intraday_execution_interval_seconds", 60)

                def intraday_monitor_task():
                    stats = intraday_executor.run_once()
                    if stats.get("signals"):
                        logger.info("[IntradayExec] 本轮盯盘产生 %d 条执行信号", stats.get("signals"))

                background_tasks.append({
                    "task": intraday_monitor_task,
                    "interval_seconds": interval_seconds,
                    "run_immediately": False,
                    "name": "intraday_execution_monitor",
                })

            # 开盘后 25 分钟预测偏差校验 + 二次推演（交易日 09:55 固定任务，60s 轮询负责当日补跑）
            deviation_guard_task = None
            deviation_guard_time = None
            try:
                from src.services.prediction_deviation_guard import (
                    is_enabled,
                    run_if_due,
                    trigger_time_label,
                )

                if is_enabled():
                    def _deviation_guard_task():
                        # 固定 09:55 任务与 60s 轮询在 guard 模块内共用一把非阻塞锁，
                        # 同一轮只会有一个执行者，不会重复推送告警。
                        stats = run_if_due(notify=True)
                        reason = stats.get("skipped_reason")
                        if reason:
                            logger.debug("[DeviationGuard] 跳过: %s", reason)
                        elif stats.get("alerts"):
                            logger.info(
                                "[DeviationGuard] 本轮告警 %d 条（critical %d / warn %d）",
                                stats.get("alerts"), stats.get("critical"), stats.get("warn"))

                    deviation_guard_task = _deviation_guard_task
                    deviation_guard_time = trigger_time_label()
                    background_tasks.append({
                        "task": deviation_guard_task,
                        "interval_seconds": 60,
                        "run_immediately": False,
                        "name": "prediction_deviation_guard",
                    })
            except Exception as exc:  # noqa: BLE001 - 调度注册失败不阻断主流程
                logger.warning("[DeviationGuard] 调度注册失败: %s", exc)

            additional_daily_tasks = []
            if deviation_guard_task is not None and deviation_guard_time:
                # 固定任务时间与校验窗口共用同一口径（PREDICTION_DEVIATION_GUARD_TIME）
                additional_daily_tasks.append({
                    "task": deviation_guard_task,
                    "times": [deviation_guard_time],
                    "name": "prediction_deviation_guard_fixed",
                })
            if getattr(config, "sparrow_auto_screen_enabled", False):
                from src.services.sparrow_schedule import run_sparrow_screen_scheduled

                def sparrow_screen_task():
                    run_sparrow_screen_scheduled(
                        notify=getattr(config, "sparrow_auto_screen_notify", True),
                    )

                additional_daily_tasks.append({
                    "task": sparrow_screen_task,
                    "times": [getattr(config, "sparrow_auto_screen_time", "14:45") or "14:45"],
                    "name": "sparrow_auto_screen",
                })

            schedule_kwargs = {
                "task": scheduled_task,
                "schedule_time": config.schedule_time,
                "run_immediately": should_run_immediately,
                "background_tasks": background_tasks,
                "additional_daily_tasks": additional_daily_tasks,
                "schedule_time_provider": schedule_time_provider,
            }
            if hasattr(config, "schedule_times"):
                schedule_kwargs["schedule_times"] = config.schedule_times
                schedule_kwargs["schedule_times_provider"] = schedule_times_provider
            run_with_schedule(**schedule_kwargs)
            return 0

        # 模式3: 正常单次运行
        if config.run_immediately:
            _run_analysis_with_runtime_scheduler_lock(config, args, stock_codes)
        else:
            logger.info("配置为不立即运行分析 (RUN_IMMEDIATELY=false)")

        logger.info("\n程序执行完成")

        # 如果启用了服务且是非定时任务模式，保持程序运行
        keep_running = start_serve and not (args.schedule or config.schedule_enabled)
        if keep_running:
            logger.info("API 服务运行中 (按 Ctrl+C 退出)...")
            try:
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                pass

        return 0

    except KeyboardInterrupt:
        logger.info("\n用户中断，程序退出")
        return 130

    except Exception as e:
        logger.exception(f"程序执行失败: {e}")
        return 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
