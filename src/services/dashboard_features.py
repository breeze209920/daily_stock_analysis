# -*- coding: utf-8 -*-
"""智能体盯盘大屏的可配置能力开关。

约定（遵循仓库「不配置可运行，配置后增强」原则）：

- 所有开关默认开启，未配置任何环境变量时大屏功能完整可用；
- 关闭只影响对应模块的取数与推送，不阻断页面其它模块；
- 环境变量读取放在服务层，路由与 WebSocket 共用同一判定，避免前后端语义漂移。

环境变量：

- ``DSA_WEATHER_ENABLED``      大盘天气 / 次日预报（默认 ``true``）
- ``DSA_CRAWLER_ENABLED``      蜘蛛爬虫（沿用 ``crawler._enabled``，默认 ``true``）
- ``DSA_WEEKLY_REPORT_ENABLED`` 个股周报（默认 ``true``）
- ``DSA_OHLC_FORECAST_ENABLED`` OHLC 四价预测（默认 ``true``）
"""

from __future__ import annotations

import os

from src.config import parse_env_bool

_WEATHER_ENV = "DSA_WEATHER_ENABLED"
_WEEKLY_ENV = "DSA_WEEKLY_REPORT_ENABLED"
_FORECAST_ENV = "DSA_OHLC_FORECAST_ENABLED"


def weather_enabled() -> bool:
    """天气预测是否启用。缺省启用，配置为 falsey 值时停用取数与推送。"""
    return parse_env_bool(os.getenv(_WEATHER_ENV), default=True)


def weekly_report_enabled() -> bool:
    return parse_env_bool(os.getenv(_WEEKLY_ENV), default=True)


def ohlc_forecast_enabled() -> bool:
    return parse_env_bool(os.getenv(_FORECAST_ENV), default=True)


def crawler_enabled() -> bool:
    """爬虫开关复用 ``api.v1.endpoints.crawler`` 的既有判定，避免出现两套语义。"""
    try:
        from api.v1.endpoints.crawler import _enabled

        return bool(_enabled())
    except Exception:  # noqa: BLE001 - 判定失败按可用处理，保持页面可用
        return True


def capabilities() -> dict:
    """大屏能力清单：前端据此决定天气/爬虫/周报面板是否渲染与订阅。"""
    return {
        "schema_version": 1,
        "ohlc_schema_version": 1,
        "weather_enabled": weather_enabled(),
        "crawler_enabled": crawler_enabled(),
        "weekly_report_enabled": weekly_report_enabled(),
        "ohlc_forecast_enabled": ohlc_forecast_enabled(),
        "themes": ["dark", "light"],
        "default_theme": "dark",
    }
