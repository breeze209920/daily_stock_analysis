# -*- coding: utf-8 -*-
"""次日预测口径解析。

系统设置里的 ``FORECAST_ENGINE_MODE`` 决定整条次日预测链路只使用一种口径：

- ``kronos``：Kronos 面板口径；
- ``engine``：本系统确定性引擎；
- ``random``：EWMA 波动率随机游走基线。

口径是**单选且严格**的：选中的口径不可用时直接失败，不再静默降级到其他口径。
本模块只读环境变量，不依赖 torch / service，可安全用于 API、批量任务与测试。
"""

from __future__ import annotations

import os

FORECAST_ENGINE_MODE_ENV = "FORECAST_ENGINE_MODE"

MODE_KRONOS = "kronos"
MODE_ENGINE = "engine"
MODE_RANDOM = "random"

ALLOWED_FORECAST_MODES = (MODE_KRONOS, MODE_ENGINE, MODE_RANDOM)
DEFAULT_FORECAST_MODE = MODE_KRONOS

#: 口径 → ``predict_ohlc`` / 留存链路的档位名。
#: ``panel`` 是 Kronos 面板档的历史命名，台账落库时统一归一为 ``kronos``。
_MODE_TO_TIER = {
    MODE_KRONOS: "panel",
    MODE_ENGINE: "engine",
    MODE_RANDOM: "random",
}


def get_forecast_mode() -> str:
    """返回当前生效的预测口径；非法值回退到默认口径。"""
    raw = str(os.getenv(FORECAST_ENGINE_MODE_ENV, DEFAULT_FORECAST_MODE) or "").strip().lower()
    return raw if raw in ALLOWED_FORECAST_MODES else DEFAULT_FORECAST_MODE


def resolve_forecast_tier() -> str:
    """把当前口径映射为预测档位：``panel`` / ``engine`` / ``random``。"""
    return _MODE_TO_TIER[get_forecast_mode()]
