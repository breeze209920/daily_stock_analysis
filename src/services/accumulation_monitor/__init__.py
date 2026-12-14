# -*- coding: utf-8 -*-
"""吸筹秒级监控模块：盯「现价 vs 吸筹区间」的动作变化。

与 trading_monitor（LC × OHLC）并列，共用关注池与统一提醒总线。
默认关闭：DSA_ACCUM_MONITOR_ENABLED=true 启用。
"""

from src.services.accumulation_monitor.config import AccumMonitorConfig, load_config
from src.services.accumulation_monitor.engine import evaluate_action
from src.services.accumulation_monitor.service import (
    AccumulationMonitorService,
    get_service,
    reset_service_for_tests,
    start_accumulation_monitor,
    stop_accumulation_monitor,
)

__all__ = [
    "AccumMonitorConfig",
    "load_config",
    "AccumulationMonitorService",
    "get_service",
    "evaluate_action",
    "start_accumulation_monitor",
    "stop_accumulation_monitor",
    "reset_service_for_tests",
]
