# -*- coding: utf-8 -*-
"""吸筹秒级监控 API。

- GET /accumulation-monitor/snapshot  最新一轮评测快照
- GET /accumulation-monitor/alerts    提醒记录（journal / memory）
- GET /accumulation-monitor/config    当前配置与运行状态
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.services.accumulation_monitor import get_service, load_config

router = APIRouter()


@router.get("/snapshot", summary="吸筹监控最新快照")
def get_snapshot() -> dict:
    return {"success": True, "data": get_service().latest()}


@router.get("/alerts", summary="吸筹监控提醒记录")
def get_alerts(
    limit: int = Query(default=50, ge=1, le=500),
    source: str = Query(default="journal", pattern="^(journal|memory)$"),
) -> dict:
    service = get_service()
    items = service.recent_alerts(limit) if source == "memory" else service.journal_alerts(limit)
    return {
        "success": True,
        "data": {
            "items": items,
            "log_path": str(service.config.alert_log_path),
            "source": source,
        },
    }


@router.get("/config", summary="吸筹监控配置与运行状态")
def get_config() -> dict:
    config = load_config()
    return {
        "success": True,
        "data": {
            "enabled": config.enabled,
            "interval_ms": config.interval_ms,
            "universe_mode": config.universe_mode,
            "include_holdings": config.include_holdings,
            "include_picks": config.include_picks,
            "picks_limit": config.picks_limit,
            "watch_codes": config.watch_codes,
            "min_grade": config.min_grade,
            "zone_touch_pct": config.zone_touch_pct,
            "cooldown_seconds": config.cooldown_seconds,
            "notify_strong": config.notify_strong,
            "alert_log_path": str(config.alert_log_path),
        },
    }
