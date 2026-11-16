# -*- coding: utf-8 -*-
"""模块自动验收闭环。

对「全市场台账」与「下一交易日预测」两个模块做：

1. **自检**（``checks``）：数据完整性、字段齐全性、时间戳有效性、计算结果合理性；
2. **自动修复**（``repair``）：台账缺失行补齐、事后核验回填、四价重算；
3. **审计**（``runner``）：每轮异常、修复动作、修复后结果都落 JSONL，可追溯；
4. **调度**（``start_acceptance_scheduler``）：API 进程内定时跑，无需人工触发。

对外统一入口见 :mod:`src.services.acceptance.runner`。
"""

from src.services.acceptance.checks import (
    MODULE_LABELS,
    MODULES,
    check_market_ledger,
    check_next_day_prediction,
)
from src.services.acceptance.runner import (
    get_status,
    list_audit,
    run_acceptance,
    start_acceptance_scheduler,
    stop_acceptance_scheduler,
    trigger_acceptance,
)

__all__ = [
    "MODULES",
    "MODULE_LABELS",
    "check_market_ledger",
    "check_next_day_prediction",
    "get_status",
    "list_audit",
    "run_acceptance",
    "start_acceptance_scheduler",
    "stop_acceptance_scheduler",
    "trigger_acceptance",
]
