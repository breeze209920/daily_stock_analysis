# -*- coding: utf-8 -*-
"""交易数据监控与智能提示 API。

- ``GET /trading-monitor/snapshot`` 最新一轮评测快照（LC / 偏差 / 匹配度 / 三级信号）
- ``GET /trading-monitor/alerts``   最近触发的提醒（JSONL 留痕 + 进程内增量）
- ``GET /trading-monitor/config``   当前生效的阈值与运行状态

所有接口沿用 ``{"success": true, "data": ...}`` 包装。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.services.trading_monitor import get_service, load_config

router = APIRouter()


@router.get("/snapshot", summary="交易监控最新快照")
def get_snapshot() -> dict:
    return {"success": True, "data": get_service().latest()}


@router.get("/alerts", summary="交易监控提醒记录")
def get_alerts(
    limit: int = Query(default=50, ge=1, le=500),
    source: str = Query(
        default="journal",
        pattern="^(journal|memory)$",
        description="journal=本地 JSONL 留痕；memory=本进程最近触发（重启清零）",
    ),
) -> dict:
    service = get_service()
    if source == "memory":
        items = service.recent_alerts(limit)
    else:
        items = service.journal_alerts(limit)
    return {
        "success": True,
        "data": {
            "items": items,
            "log_path": str(service.config.alert_log_path),
            "source": source,
        },
    }


@router.get("/config", summary="交易监控配置与运行状态")
def get_config() -> dict:
    config = load_config()
    service = get_service()
    return {
        "success": True,
        "data": {
            "enabled": config.enabled,
            "interval_ms": config.interval_ms,
            "thresholds": service.latest().get("thresholds"),
            "notify_strong": config.notify_strong,
            "alert_log_path": str(config.alert_log_path),
            "cooldown_seconds": config.cooldown_seconds,
        },
    }
