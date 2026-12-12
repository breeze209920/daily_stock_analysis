# -*- coding: utf-8 -*-
"""交易数据监控与智能提示模块。

职责边界：
    · LC 实时追踪（低→收 / 低→高）；
    · 实际 OHLC 与当日预测 OHLC 的偏差率 / 匹配度；
    · 基于 LC + 偏差 + 策略规则的三级提醒（普通偏差预警 / 关键点位确认 / 强交易信号）；
    · 提醒 JSONL 留痕与强信号通知。

默认关闭，通过 ``DSA_TRADING_MONITOR_ENABLED=true`` 启用；配置项见 ``config.py``。
"""

from src.services.trading_monitor.config import MonitorConfig, load_config
from src.services.trading_monitor.engine import (
    ACTION_ENTRY,
    ACTION_EXIT,
    ACTION_WATCH,
    LEVEL_DEVIATION_WARN,
    LEVEL_KEY_CONFIRM,
    LEVEL_NORMAL,
    LEVEL_STRONG_SIGNAL,
    evaluate,
)
from src.services.trading_monitor.service import (
    TradingMonitorService,
    get_service,
    is_trading_session,
    reset_service_for_tests,
    start_trading_monitor,
    stop_trading_monitor,
)

__all__ = [
    "MonitorConfig",
    "load_config",
    "TradingMonitorService",
    "get_service",
    "start_trading_monitor",
    "stop_trading_monitor",
    "reset_service_for_tests",
    "is_trading_session",
    "evaluate",
    "LEVEL_NORMAL",
    "LEVEL_DEVIATION_WARN",
    "LEVEL_KEY_CONFIRM",
    "LEVEL_STRONG_SIGNAL",
    "ACTION_WATCH",
    "ACTION_ENTRY",
    "ACTION_EXIT",
]
