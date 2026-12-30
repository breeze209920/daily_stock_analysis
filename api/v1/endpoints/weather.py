import logging
from typing import Any, Callable, Dict

from fastapi import APIRouter, Depends

from api.deps import get_system_config_service
from src.services.dashboard_features import weather_enabled
from src.services.market_weather import (
    clear_weather_cache,  # noqa: F401 - 保留兼容导入路径（测试与既有调用方）
    compute_market_weather,
    compute_selected_stocks,
)
from src.services.system_config_service import SystemConfigService

router = APIRouter()
logger = logging.getLogger(__name__)  # 审计 H3 第三批：降级留痕

# 架构重构 2026-12-19：天气计算/缓存清理已下沉到 services 唯一实现，
# websocket 与 system_cache_service 直接依赖 services；此处保留别名转发兼容
# endpoint 内部调用与既有测试 patch 点（weather_ep._compute_market_weather 等）。
_compute_market_weather = compute_market_weather
_compute_selected_stocks = compute_selected_stocks


def _weather_disabled_payload() -> Dict[str, Any]:
    """配置停用时的统一返回：HTTP 200 + 明确 disabled 标记，前端据此隐藏模块。

    不返回 503 是刻意的：大屏与首页天气卡会在首屏并发请求，报错会在界面上
    留下无意义的红色告警；停用是产品配置而不是故障。
    """
    return {
        "enabled": False,
        "status": "disabled",
        "description": "天气预测已按配置停用（DSA_WEATHER_ENABLED=false）",
        "temperature": None,
        "factors": {},
        "selected_stocks": [],
    }


@router.get("/current")
def get_current_weather(
    config_service: SystemConfigService = Depends(get_system_config_service),
) -> Dict[str, Any]:
    """当日大盘天气（市场级部分走**公共池**；自选展示条每用户单独算）。

    公共池：读全站共用的那一份快照（新鲜就直接回，过期单飞重算并写回），
    所以「谁先打开都不会白等一次计算」「谁刷新都会把最新结果留给所有人」。
    """
    from src.services import weather_pool

    if not weather_enabled():
        return _weather_disabled_payload()

    payload, pool_meta = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, _compute_market_weather)
    result = dict(payload)
    result["enabled"] = True
    result["selected_stocks"] = _compute_selected_stocks(config_service)
    result["pool"] = pool_meta
    return result


def _compute_forecast() -> Dict[str, Any]:
    """次日大盘预报（市场级，无用户输入）。公共池负责缓存，所以这里要真实重算。"""
    from src.services.market_weather_forecast_service import (
        get_market_weather_forecast_service,
    )

    return get_market_weather_forecast_service().get_next_day_forecast(refresh=True)


def weather_pool_jobs() -> Dict[str, Callable[[], Dict[str, Any]]]:
    """公共池后台刷新用的作业表（``api/app.py`` 启动时交给 scheduler）。"""
    from src.services import weather_pool

    if not weather_enabled():
        # 停用后不再后台计算，避免无谓的出站请求与 CPU 占用
        return {}

    return {
        weather_pool.KEY_CURRENT: _compute_market_weather,
        weather_pool.KEY_FORECAST: _compute_forecast,
    }


@router.get("/forecast")
def get_next_day_forecast(refresh: bool = False) -> Dict[str, Any]:
    """下一交易日 A 股大盘走势预测（方向 / 波动区间 / 量能 / 资金流向 / 情绪）。

    与 ``/current``（当日盘面温度计）互补：本接口基于已收盘数据给出**下一个交易日**
    的多维度预判，每个维度都带 ``score`` / ``weight`` / ``evidence`` / ``source`` /
    ``as_of``，并汇总 ``data_support``（完备度与缺失维度）。任一数据源缺失只降权剔除，
    不会臆造数值；数据严重不足时返回 ``status="insufficient_data"`` 而不是报错。
    """
    from src.services import weather_pool

    if not weather_enabled():
        return _weather_disabled_payload()

    if refresh:
        # 用户点了刷新：重算并**写回公共池**（别人下一次读就拿到这一份）
        payload, pool_meta = weather_pool.refresh_snapshot(weather_pool.KEY_FORECAST, _compute_forecast)
    else:
        payload, pool_meta = weather_pool.get_snapshot(weather_pool.KEY_FORECAST, _compute_forecast)
    result = dict(payload)
    result["enabled"] = True
    result["pool"] = pool_meta
    return result
