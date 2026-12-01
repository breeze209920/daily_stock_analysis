# -*- coding: utf-8 -*-
"""分钟级动态预测（盘中盯盘）供数 API
=====================================

- GET /api/v1/intraday/watch    盯盘快照：市场环境 + 个股分钟级预测/门槛/建议仓位（+今日已触发信号）
- GET /api/v1/intraday/signals  信号台账：最近若干自然日的执行信号
- GET /api/v1/intraday/deviation-guard/state|alerts  开盘后预测偏差校验状态与告警台账
- POST /api/v1/intraday/deviation-guard/run          手动执行「开盘 25 分钟校验 + 二次推演」

口径与算法见 ``docs/intraday-quant-standard.md``；服务实现见
``src/services/intraday_execution_service.py``。

设计要点（与「个股次日预测」卡片的固定预测严格区分）：
  · 这里给的是**分钟级动态预测**——未来数根 1m/5m K线的方向与执行纪律，
    随行情变化，不是收盘后生成、当天不再变的固定预测；
  · 只读：不产生信号、不落库、不触发通知；信号由盘中调度线程（``run_once``）产生；
  · 省数：服务层 TTL 缓存 + 单飞，且优先复用引擎圈刚算完的观测，
    面板轮询不会把分钟K/行情数据源打爆。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

router = APIRouter()

#: 单次请求最多允许显式指定的标的数（盯盘是逐只取分钟K + 行情，必须收敛）
MAX_CODES = 30

#: 偏差校验允许显式指定的标的数上限（与 guard 内部默认 max_codes 对齐）
MAX_DEVIATION_CODES = 100


#: 测试/联调注入点；生产环境保持 None，走 ``get_shared_service()``
_SERVICE: Optional[Any] = None


def _get_service():
    """模块级单例：与盘中调度线程共用同一实例（观测/快照缓存/运行状态才会互通）。"""
    if _SERVICE is not None:
        return _SERVICE
    from src.services.intraday_execution_service import get_shared_service

    return get_shared_service()


def _normalize_codes(codes: Optional[str], limit: int = MAX_CODES) -> List[str]:
    # 审计 M10：这是逗号分隔**列表解析器**（split/去重/上限截断），非单码规范化；
    # limit 是本 endpoint 的资源预算（MAX_CODES），与 value_assessment 的 200
    # 各自有意。不做单码校验委托（stock_code_utils 是校验语义，会拒绝裸代码
    # 之外的输入形态，不适用于此处"尽力而为"的列表解析）。
    seen: List[str] = []
    for raw in str(codes or "").split(","):
        code = raw.strip().upper()
        if code and code not in seen:
            seen.append(code)
    return seen[:limit]


@router.get("/watch")
async def get_intraday_watch(
    codes: Optional[str] = Query(
        default=None,
        description=f"逗号分隔股票代码（最多 {MAX_CODES} 只）；缺省=盯盘池（锁仓 + INTRADAY_WATCH_CODES）"),
    refresh: bool = Query(default=False, description="true 绕过 TTL 缓存强制重算（面板点「刷新」）"),
    include_signals: bool = Query(default=True, description="是否附带今日已触发的执行信号"),
    signals_limit: int = Query(default=20, ge=1, le=200, description="随包返回的信号条数上限"),
):
    """盯盘快照：市场环境 + 个股分钟级预测 + 运行状态（+今日信号）。

    只读接口：不产生信号、不落库、不触发通知。取数走服务层 TTL 缓存与单飞锁，
    并优先复用引擎圈（盘中调度）刚算完的观测，因此面板可以安全地按 30~60s 轮询。
    """
    service = _get_service()
    wanted = _normalize_codes(codes)
    try:
        snapshot = await run_in_threadpool(
            lambda: service.cached_watch_snapshot(wanted or None, force=refresh))
        status = service.status()
    except Exception as exc:  # noqa: BLE001
        logger.exception("[IntradayAPI] 盯盘快照失败")
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    payload: Dict[str, Any] = {
        "snapshot": snapshot,
        "status": status,
        "watch_count": len(snapshot.get("stocks") or []),
    }
    if include_signals:
        try:
            payload["signals"] = await run_in_threadpool(
                lambda: service.recent_signals(days=1, limit=signals_limit))
        except Exception as exc:  # noqa: BLE001 - 台账读取失败不影响快照主体
            logger.warning("[IntradayAPI] 今日信号读取失败: %s", exc)
            payload["signals"] = []
    return {"success": True, "data": payload}


@router.get("/signals")
async def get_intraday_signals(
    days: int = Query(default=1, ge=1, le=30, description="回看自然日数（1=仅今日）"),
    limit: int = Query(default=50, ge=1, le=200, description="条数上限"),
):
    """分钟级执行信号台账（只读，按时间倒序）。"""
    service = _get_service()
    try:
        items = await run_in_threadpool(lambda: service.recent_signals(days=days, limit=limit))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[IntradayAPI] 信号台账读取失败")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"success": True, "data": {"items": items, "count": len(items), "days": days}}


@router.get("/deviation-guard/state")
async def get_deviation_guard_state():
    """开盘后预测偏差校验的运行状态（开关、窗口、阈值、今日告警数）。"""
    from src.services.prediction_deviation_guard import status

    try:
        data = await run_in_threadpool(status)
    except Exception as exc:  # noqa: BLE001
        logger.exception("[IntradayAPI] 偏差校验状态读取失败")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"success": True, "data": data}


@router.get("/deviation-guard/alerts")
async def get_deviation_guard_alerts(
    trade_date: Optional[str] = Query(default=None, description="交易日 YYYY-MM-DD；缺省=最近 days 天"),
    days: int = Query(default=1, ge=1, le=30, description="回看自然日数（trade_date 缺省时生效）"),
    limit: int = Query(default=50, ge=1, le=200, description="条数上限"),
    codes: Optional[str] = Query(
        default=None,
        description="逗号分隔的 T+0 监控矩阵代码，仅返回这些标的的告警；缺省=当前用户全部告警"),
):
    """偏差告警台账（含二次推演结果，只读）。

    登录用户默认只返回自己的告警；显式传入 ``codes`` 时按监控矩阵过滤。
    """
    from src.services.prediction_deviation_guard import recent_alerts

    wanted = _normalize_codes(codes, MAX_DEVIATION_CODES)
    try:
        items = await run_in_threadpool(
            lambda: recent_alerts(
                trade_date=trade_date, days=days, limit=limit,
                codes=wanted if codes is not None else None))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[IntradayAPI] 偏差告警读取失败")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"success": True, "data": {"items": items, "count": len(items)}}


@router.post("/deviation-guard/run")
async def run_deviation_guard(
    codes: Optional[str] = Query(
        default=None,
        description=f"逗号分隔股票代码（最多 {MAX_DEVIATION_CODES} 只）；缺省=当前用户 T+0 监控矩阵/盯盘池"),
    notify: bool = Query(default=True, description="是否推送告警通知"),
    force: bool = Query(default=False, description="忽略 09:55 时间窗与当日已跑标记（排障用）"),
):
    """手动执行一轮「开盘 25 分钟预测校验 + 二次推演」。

    缺省检查范围由后端按当前登录用户的 T+0 实时监控矩阵自动解析。
    """
    from src.services.prediction_deviation_guard import run_guard

    wanted = _normalize_codes(codes, MAX_DEVIATION_CODES)
    try:
        result = await run_in_threadpool(
            lambda: run_guard(wanted or None, notify=notify, force=force))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[IntradayAPI] 偏差校验执行失败")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"success": True, "data": result}
