# -*- coding: utf-8 -*-
"""
===================================
日志配置模块 - 统一的日志系统初始化
===================================

职责：
1. 提供统一的日志格式和配置常量
2. 支持控制台 + 文件（常规/调试）三层日志输出
3. 自动降低第三方库日志级别
"""

import logging
import os
import re
import sys
import time
from contextvars import ContextVar
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import List, Optional, Tuple

# 请求级关联标识（由 api/middlewares/request_context.py 在请求进入时写入）。
# 放在 logging_config 而不是 api 层，是为了让 src/ 下的日志过滤器不反向依赖 api/。
_request_id_var: ContextVar[Optional[str]] = ContextVar("dsa_request_id", default=None)


def get_request_id() -> Optional[str]:
    """获取当前请求的 request_id；不在请求上下文中时返回 None。"""
    return _request_id_var.get()


def set_request_id(request_id: Optional[str]):
    """绑定 request_id 到当前上下文，返回可用于还原的 token。"""
    return _request_id_var.set(request_id)


def reset_request_id(token) -> None:
    """按 token 还原 request_id 上下文，避免跨请求串号。"""
    _request_id_var.reset(token)


class RequestIdFilter(logging.Filter):
    """为每条日志注入 request_id 字段。

    不在请求上下文中的记录（启动日志、定时任务日志）统一填 "-"，
    保证 LOG_FORMAT 里的 ``%(request_id)s`` 永远不会因缺字段而格式化失败。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


LOG_FORMAT = (
    "%(asctime)s | %(levelname)-8s | %(name)s | %(pathname)s:%(lineno)d | %(message)s"
    " | rid=%(request_id)s"
)
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_ALLOWED_LOG_LEVELS = {
    'DEBUG': logging.DEBUG,
    'INFO': logging.INFO,
    'WARNING': logging.WARNING,
    'ERROR': logging.ERROR,
    'CRITICAL': logging.CRITICAL,
}
_DEFAULT_LITELLM_LOG_LEVEL = 'WARNING'


class RelativePathFormatter(logging.Formatter):
    """自定义 Formatter，输出相对路径而非绝对路径"""

    def __init__(self, fmt=None, datefmt=None, relative_to=None):
        super().__init__(fmt, datefmt)
        self.relative_to = Path(relative_to) if relative_to else Path.cwd()

    def format(self, record):
        # 将绝对路径转为相对路径
        try:
            record.pathname = str(Path(record.pathname).relative_to(self.relative_to))
        except ValueError:
            # 如果无法转换为相对路径，保持原样
            pass
        return super().format(record)



# 默认需要降低日志级别的第三方库
#
# 为什么 pymongo 必须在列：根 logger 被固定为 DEBUG（见 setup_logging），第三方库会跟着
# 产生海量 DEBUG 记录——pymongo 的 `_debug_log` 是**每个 Mongo 操作一条**，而进程里的
# Mongo 操作密度极高（行情回填、任务状态、池子 upsert…）。这些记录即便最终被 handler
# 级别挡掉，也要走一遍「建 record → 遍历 handler → 过 filter/formatter」，挂了 Loki
# handler 时还会被格式化并推到远端。2026-10-16 线上抓栈：热点线程正卡在
# `pymongo.logger:_debug_log → loki_logger:_log → logging.handle` 这条链上
# （进程 280+ 线程、盘中 CPU 长期 0.6~1.4 核 / 2 vCPU）。
DEFAULT_QUIET_LOGGERS = [
    'urllib3',
    'sqlalchemy',
    'google',
    'httpx',
    'httpcore',  # httpx 底层连接库，DEBUG 下逐字节记录请求头/体，噪音极大
    'pymongo',
    'pymongo.command',
    'pymongo.connection',
    'pymongo.serverSelection',
    'pymongo.topology',
    'asyncio',
    'apscheduler',
    'APScheduler',
    'matplotlib',
    'PIL',
]

LITELLM_LOGGERS = [
    'LiteLLM',
    'LiteLLM Router',
    'LiteLLM Proxy',
    'litellm',
]


# ── 日志留存（2026-10-30 VER-4）────────────────────────────────────────────────
# 线上曾出现 416M / 54 个日志文件：文件名按日期命名（``api_server_20261030.log``），
# ``RotatingFileHandler`` 只在单个文件内按大小轮转，**跨日不做清理**，于是每天的
# ``.log`` 与 ``.log.1/.2/.3`` 一直堆着；系统 logrotate 的 glob 是 ``logs/*.log``，
# 匹配不到 ``.log.1`` 这类轮转名，等于完全没接管。这里在启动时按 mtime 清理。
_LOG_DEBUG_FILE_ENABLED_ENV = "LOG_DEBUG_FILE_ENABLED"
_LOG_RETENTION_DAYS_ENV = "LOG_RETENTION_DAYS"
_DATED_LOG_RE = re.compile(r"^.*_\d{8}\.log(?:\.\d+|-.*)?$")


def _env_flag(name: str, default: bool = False) -> bool:
    """读取布尔型环境变量：空值/无法识别时回退默认值。"""
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def _env_positive_int(name: str, default: int) -> int:
    try:
        value = int((os.getenv(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default
    return max(0, value)


def _prune_old_logs(log_dir: Path, retention_days: int) -> int:
    """删除超过 ``retention_days`` 天的按日期命名的历史日志，返回删除个数。

    只碰「名字里带 ``_YYYYMMDD.log``」的文件（含 ``.log.1`` 轮转备份与
    ``.log-<date>`` 改名备份），``longbridge_sdk.log``、``server.log`` 这类
    无日期的文件一律不动；同时用 **mtime** 判定新旧，避免误删长驻进程仍在写的
    旧日期文件（Linux 下删除未关闭文件会让那部分日志静默消失）。
    """
    if retention_days <= 0:
        return 0
    cutoff = time.time() - retention_days * 86400
    removed = 0
    try:
        entries = list(log_dir.glob("*.log*"))
    except OSError:
        return 0
    for path in entries:
        if not _DATED_LOG_RE.match(path.name):
            continue
        try:
            if path.is_dir() or path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _resolve_litellm_log_level(raw_level: Optional[str] = None) -> Tuple[int, Optional[str]]:
    """Resolve LiteLLM logger level from env, returning invalid raw value if any."""
    if raw_level is None:
        raw_level = os.getenv('LITELLM_LOG_LEVEL', '')

    normalized = (raw_level or '').strip().upper()
    if not normalized:
        normalized = _DEFAULT_LITELLM_LOG_LEVEL

    level = _ALLOWED_LOG_LEVELS.get(normalized)
    if level is None:
        return _ALLOWED_LOG_LEVELS[_DEFAULT_LITELLM_LOG_LEVEL], raw_level
    return level, None


def setup_logging(
    log_prefix: str = "app",
    log_dir: str = "./logs",
    console_level: Optional[int] = None,
    debug: bool = False,
    extra_quiet_loggers: Optional[List[str]] = None,
) -> None:
    """
    统一的日志系统初始化

    配置三层日志输出：
    1. 控制台：根据 debug 参数或 console_level 设置级别
    2. 常规日志文件：INFO 级别，10MB 轮转，保留 5 个备份
    3. 调试日志文件：DEBUG 级别，20MB 轮转，保留 3 个备份（单日上限约 80MB）
       默认**不落盘**，需要时用 ``LOG_DEBUG_FILE_ENABLED=1``（或 ``debug=True``）开启

    另外在启动时按 ``LOG_RETENTION_DAYS``（默认 7 天）清理历史的按日期日志，
    避免跨日堆叠（见 :func:`_prune_old_logs`）。

    Args:
        log_prefix: 日志文件名前缀（如 "api_server" -> api_server_20240101.log）
        log_dir: 日志文件目录，默认 ./logs
        console_level: 控制台日志级别（可选，优先于 debug 参数）
        debug: 是否启用调试模式（控制台输出 DEBUG 级别，并强制开启调试日志文件）
        extra_quiet_loggers: 额外需要降低日志级别的第三方库列表
    """
    # 确定控制台日志级别
    if console_level is not None:
        level = console_level
    else:
        level = logging.DEBUG if debug else logging.INFO

    # 创建日志目录
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    retention_days = _env_positive_int(_LOG_RETENTION_DAYS_ENV, 7)
    pruned = _prune_old_logs(log_path, retention_days)

    # 日志文件路径（按日期分文件）
    today_str = datetime.now().strftime('%Y%m%d')
    log_file = log_path / f"{log_prefix}_{today_str}.log"
    debug_log_file = log_path / f"{log_prefix}_debug_{today_str}.log"
    debug_file_enabled = debug or _env_flag(_LOG_DEBUG_FILE_ENABLED_ENV)

    # 配置根 logger
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)  # 根 logger 设为 DEBUG，由 handler 控制输出级别

    # 清除已有 handler，避免重复添加
    if root_logger.handlers:
        root_logger.handlers.clear()
    # 创建相对路径 Formatter（相对于项目根目录）
    project_root = Path.cwd()
    rel_formatter = RelativePathFormatter(
        LOG_FORMAT, LOG_DATE_FORMAT, relative_to=project_root
    )
    # 三个 handler 统一挂请求 ID 过滤器，避免 LOG_FORMAT 缺字段导致格式化异常
    request_id_filter = RequestIdFilter()
    # Handler 1: 控制台输出
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(rel_formatter)
    console_handler.addFilter(request_id_filter)
    root_logger.addHandler(console_handler)

    # Handler 2: 常规日志文件（INFO 级别，10MB 轮转）
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5,
        encoding='utf-8'
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(rel_formatter)
    file_handler.addFilter(request_id_filter)
    root_logger.addHandler(file_handler)

    # Handler 3: 调试日志文件（DEBUG 级别，包含所有详细信息）
    # 默认关闭：线上实测每天约 80MB（4×20MB），是 400M+ 日志堆叠的主因；
    # 排查问题时用 LOG_DEBUG_FILE_ENABLED=1 或 --debug 显式开启。
    if debug_file_enabled:
        debug_handler = RotatingFileHandler(
            debug_log_file,
            maxBytes=20 * 1024 * 1024,  # 20MB（曾为 50MB，单日膨胀至 200MB+，已收敛）
            backupCount=3,
            encoding='utf-8'
        )
        debug_handler.setLevel(logging.DEBUG)
        debug_handler.setFormatter(rel_formatter)
        debug_handler.addFilter(request_id_filter)
        root_logger.addHandler(debug_handler)

    # 降低第三方库的日志级别
    quiet_loggers = DEFAULT_QUIET_LOGGERS.copy()
    if extra_quiet_loggers:
        quiet_loggers.extend(extra_quiet_loggers)

    for logger_name in quiet_loggers:
        logging.getLogger(logger_name).setLevel(logging.WARNING)

    litellm_level, invalid_litellm_level = _resolve_litellm_log_level()
    for logger_name in LITELLM_LOGGERS:
        logging.getLogger(logger_name).setLevel(litellm_level)

    # 输出初始化完成信息（使用相对路径）
    try:
        rel_log_path = log_path.resolve().relative_to(project_root)
    except ValueError:
        rel_log_path = log_path

    try:
        rel_log_file = log_file.resolve().relative_to(project_root)
    except ValueError:
        rel_log_file = log_file

    try:
        rel_debug_log_file = debug_log_file.resolve().relative_to(project_root)
    except ValueError:
        rel_debug_log_file = debug_log_file

    logging.info(f"日志系统初始化完成，日志目录: {rel_log_path}")
    logging.info(f"常规日志: {rel_log_file}")
    if debug_file_enabled:
        logging.info(f"调试日志: {rel_debug_log_file}")
    else:
        logging.info(
            "调试日志未开启（默认不落盘，排查时设 LOG_DEBUG_FILE_ENABLED=1 或 --debug）"
        )
    if pruned:
        logging.info(f"已清理 {pruned} 个超过 {retention_days} 天的历史日志")
    if invalid_litellm_level is not None:
        logging.warning(
            "LITELLM_LOG_LEVEL=%r 无效，已回退为 %s；可选值：%s",
            invalid_litellm_level,
            _DEFAULT_LITELLM_LOG_LEVEL,
            ", ".join(_ALLOWED_LOG_LEVELS),
        )
