# -*- coding: utf-8 -*-
"""主力资金行为监测：吸筹区间识别与早期预警。

职责边界：
    · 日线量价多因子打分，识别主力吸筹阶段（不伪造资金流，统一用有符号成交额代理）；
    · 区间强度分级（weak / medium / strong）与起止时段；
    · 前瞻回溯验证（5/10/20 日收益、突破/回撤、命中率）；
    · 最近 N 日新出现的连续吸筹日 → 早期预警信号。

阈值见 ``config.py``，均可用 ``DSA_CAPITAL_ACCUM_*`` 环境变量覆盖。
"""

from src.services.capital_accumulation.config import AccumulationConfig, load_config
from src.services.capital_accumulation.engine import detect
from src.services.capital_accumulation.service import (
    CapitalAccumulationService,
    get_service,
    reset_service_for_tests,
)

__all__ = [
    "AccumulationConfig",
    "load_config",
    "detect",
    "CapitalAccumulationService",
    "get_service",
    "reset_service_for_tests",
]
