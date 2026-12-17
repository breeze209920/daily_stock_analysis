# -*- coding: utf-8 -*-
"""统一监控门面（阶段 3 路由收敛）。

旧 ``/trading-monitor/*`` 与 ``/accumulation-monitor/*`` 保持原样；本模块新增
``/monitor/{domain}/snapshot|alerts|config`` 三条统一路径。域特有端点（trading
的 universe / strong-signals）继续留在原路由——其中 strong-signals 属于用户
尚未提交的漂移实现，本轮不复制、不暴露为新契约。

响应沿用统一 ``ApiResponse`` 包：``{success,message,data}``；旧路由的
``{success,data}`` 仍可正常消费。
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from api.v1.schemas.common import ApiResponse, ok
from src.services.accumulation_monitor import get_service as get_accumulation_service
from src.services.accumulation_monitor import load_config as load_accumulation_config
from src.services.trading_monitor import get_service as get_trading_service
from src.services.trading_monitor import load_config as load_trading_config
from src.services.trading_monitor.universe import UniverseProvider

MonitorDomain = Literal["trading", "accumulation"]

router = APIRouter()


def _service(domain: MonitorDomain):
    return get_trading_service() if domain == "trading" else get_accumulation_service()


def _config(domain: MonitorDomain):
    return load_trading_config() if domain == "trading" else load_accumulation_config()


@router.get(
    "/{domain}/snapshot",
    response_model=ApiResponse[dict],
    summary="统一监控快照（trading / accumulation）",
    operation_id="unified_monitor_snapshot",
)
def unified_snapshot(domain: MonitorDomain) -> dict:
    return ok(_service(domain).latest(), message=domain)


@router.get(
    "/{domain}/alerts",
    response_model=ApiResponse[dict],
    summary="统一监控提醒记录",
    operation_id="unified_monitor_alerts",
)
def unified_alerts(
    domain: MonitorDomain,
    limit: int = Query(default=50, ge=1, le=500),
    source: str = Query(default="journal", pattern="^(journal|memory)$"),
) -> dict:
    service = _service(domain)
    items = service.recent_alerts(limit) if source == "memory" else service.journal_alerts(limit)
    return ok(
        {
            "items": items,
            "log_path": str(service.config.alert_log_path),
            "source": source,
            "domain": domain,
        },
        message=domain,
    )


@router.get(
    "/{domain}/config",
    response_model=ApiResponse[dict],
    summary="统一监控配置与运行状态",
    operation_id="unified_monitor_config",
)
def unified_config(domain: MonitorDomain) -> dict:
    service = _service(domain)
    config = _config(domain)
    thresholds = service.latest().get("thresholds") if domain == "trading" else None
    payload: dict[str, Any] = {
        "domain": domain,
        "enabled": config.enabled,
        "interval_ms": config.interval_ms,
        "universe_mode": config.universe_mode,
        "include_holdings": config.include_holdings,
        "include_picks": config.include_picks,
        "picks_limit": config.picks_limit,
        "watch_codes": config.watch_codes,
        "cooldown_seconds": config.cooldown_seconds,
        "notify_strong": config.notify_strong,
        "alert_log_path": str(config.alert_log_path),
    }
    if domain == "trading":
        payload["thresholds"] = thresholds
    else:
        payload["min_grade"] = config.min_grade
        payload["zone_touch_pct"] = config.zone_touch_pct
    return ok(payload, message=domain)


@router.get(
    "/trading/universe",
    response_model=ApiResponse[dict],
    summary="监控关注池（trading 域特有）",
    operation_id="unified_monitor_trading_universe",
)
def unified_trading_universe(
    refresh: bool = Query(default=False, description="true=跳过缓存立即重建"),
) -> dict:
    config = load_trading_config()
    service = get_trading_service()
    if service.config != config:
        service.config = config
    if getattr(service.universe_provider, "config", None) != config:
        service.universe_provider = UniverseProvider(config)
    payload = service.universe_provider.get(refresh=refresh).as_dict()
    payload["config"] = {
        "include_holdings": config.include_holdings,
        "include_picks": config.include_picks,
        "picks_limit": config.picks_limit,
        "watch_codes": config.watch_codes,
    }
    return ok(payload, message="trading")
