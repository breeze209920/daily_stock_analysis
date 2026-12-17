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
from src.services.trading_monitor.universe import UniverseProvider

router = APIRouter()


@router.get("/universe", summary="关注池：持仓 ∪ 四价选股 ∪ 自选盯盘（打通对齐数据源）")
def get_universe(refresh: bool = Query(default=False, description="true=跳过缓存立即重建")) -> dict:
    """返回当前关注池代码、来源标签与计数。复用服务层缓存，避免前端每次都读库/台账。"""
    config = load_config()
    service = get_service()
    # provider 持有 service 构造时的配置；若环境变量在运行期变化，必须一并对齐，
    # 否则会出现「config 说 focused，universe 却仍按 all 构建为空」的自相矛盾。
    if service.config != config:
        service.config = config
    if getattr(service.universe_provider, "config", None) != config:
        service.universe_provider = UniverseProvider(config)
    universe = service.universe_provider.get(refresh=refresh)
    payload = universe.as_dict()
    payload["config"] = {
        "include_holdings": config.include_holdings,
        "include_picks": config.include_picks,
        "picks_limit": config.picks_limit,
        "watch_codes": config.watch_codes,
    }
    return {"success": True, "data": payload}


@router.get("/snapshot", summary="交易监控最新快照")
def get_snapshot() -> dict:
    return {"success": True, "data": get_service().latest()}


@router.get("/strong-signals", summary="全市场所有个股 · 强交易信号（只读按需扫描）")
def get_strong_signals(
    top_n: int | None = Query(default=None, ge=1, le=500, description="只返回前 N 只；不传=全部"),
    refresh: bool = Query(default=False, description="true=跳过短 TTL 缓存立即重扫全市场"),
) -> dict:
    """独立于 focused 后台线程的只读通路：扫全市场当日预测 ∩ 实时行情，
    仅返回 strong_signal，按 LC 低→收排序。不写留痕、不发通知。"""
    return {
        "success": True,
        "data": get_service().all_market_strong_signals(top_n=top_n, refresh=refresh),
    }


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
            "universe_mode": config.universe_mode,
            "include_holdings": config.include_holdings,
            "include_picks": config.include_picks,
            "picks_limit": config.picks_limit,
            "watch_codes": config.watch_codes,
        },
    }
