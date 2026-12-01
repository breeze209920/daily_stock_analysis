# -*- coding: utf-8 -*-
"""
个股价值时效评估 API

- GET  /stocks/value-assessments          最新评估（按代码批量，未评估补占位）
- POST /stocks/value-assessments/refresh  立即触发评估（异步后台执行）
- GET  /stocks/value-assessments/progress 评估实时进度（触发后轮询用）
- GET  /stocks/value-assessments/history  单只评估历史（评级迁移趋势）
- DELETE /stocks/value-assessments/running 强制复位运行状态（异常卡死时运维用）
"""

import asyncio
import logging
from typing import List, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from src.services.stock_value_service import (
    _GLOBAL_PROGRESS,
    _GLOBAL_RUNNING,
    StockValueService,
    current_assessment_session,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class ValueAssessmentRefreshRequest(BaseModel):
    codes: Optional[List[str]] = None
    session: Optional[str] = None
    force: bool = False


def _normalize_codes(codes: str) -> List[str]:
    # 审计 M10：列表解析器（split/去重/上限 200 为本 endpoint 资源预算，有意），
    # 非单码规范化，不委托 stock_code_utils（校验语义会拒绝列表解析的宽容需求）。
    seen: List[str] = []
    for raw in codes.split(","):
        code = raw.strip().upper()
        if code and code not in seen:
            seen.append(code)
    return seen[:200]


@router.get("/value-assessments")
async def get_value_assessments(codes: str = Query("", description="逗号分隔的股票代码，为空取个股栏全部")):
    service = StockValueService()
    if codes.strip():
        code_list = _normalize_codes(codes)
    else:
        code_list = [s["code"] for s in service.get_bar_stock_codes(limit=200)]
    if not code_list:
        return {"items": [], "last_updated_at": None, "session": current_assessment_session()}

    items = await service.get_latest_assessments(code_list)
    assessed_codes = {item.get("code") for item in items}
    placeholders = [
        {
            "code": code,
            "name": code,
            "rating": None,
            "rating_label": None,
            "decision": None,
            "decision_label": None,
            "score": None,
            "stale": True,
            "data_status": "pending",
            "hold_signal": "尚未评估，等待开盘/收盘评估窗口或手动刷新",
            "sell_signal": "",
        }
        for code in code_list
        if code not in assessed_codes
    ]
    last_updated_at = None
    timestamps = [i.get("assessed_at") for i in items if i.get("assessed_at")]
    if timestamps:
        last_updated_at = max(timestamps)

    return {
        "items": items + placeholders,
        "last_updated_at": last_updated_at,
        "session": current_assessment_session(),
        "is_running": _GLOBAL_RUNNING,
        "progress": _GLOBAL_PROGRESS if _GLOBAL_RUNNING else None,
    }


@router.get("/value-assessments/progress")
async def get_assessment_progress():
    """实时评估进度，供前端轮询使用（评估进行中每 2s 轮询一次即可）"""
    return {
        "is_running": _GLOBAL_RUNNING,
        "progress": _GLOBAL_PROGRESS if _GLOBAL_RUNNING else None,
    }


@router.post("/value-assessments/refresh")
async def refresh_value_assessments(payload: ValueAssessmentRefreshRequest):
    service = StockValueService()
    codes = payload.codes or None
    session = payload.session or None
    force = payload.force
    # 全局核查 2026-12-01 P7：create_task 只持弱引用——任务可能被 GC，
    # 且丢弃返回值意味着任务早期异常无人观察（is_running 可能永久卡死）。
    # 强引用持有 + done_callback 观察异常。
    task = asyncio.create_task(
        service.assess_bar_stocks(session=session, codes=codes, force=force)
    )
    _BG_ASSESS_TASKS.add(task)
    task.add_done_callback(_observe_assess_task)
    return {
        "status": "accepted",
        "message": "价值评估已在后台启动，请轮询 /progress 查看进度",
        "force": force,
    }


# 后台评估任务的强引用集（asyncio 只持弱引用，不持会被 GC）
_BG_ASSESS_TASKS: set = set()


def _observe_assess_task(task: "asyncio.Task") -> None:
    """任务收尾：释放强引用；异常（含服务早于 try 保护失败的）必须留痕。"""
    _BG_ASSESS_TASKS.discard(task)
    if task.cancelled():
        logger.warning("[ValueAssessment] 后台评估任务被取消")
        return
    exc = task.exception()
    if exc is not None:
        logger.error(
            "[ValueAssessment] 后台评估任务异常退出（若 is_running 卡死可用 "
            "DELETE /value-assessments/running 强制复位）: %s",
            exc,
            exc_info=exc,
        )


@router.delete("/value-assessments/running")
async def force_release_assessment_running():
    """强制复位评估运行状态（紧急解锁用，对齐 market-review 的 force-release）。

    场景：后台评估任务异常退出但 ``_GLOBAL_RUNNING`` 未复位（/progress 永远
    显示运行中）时，调用此接口复位。正常运行中的评估不应调用（不会中断正在
    跑的协程，但会让守卫失效导致并发双跑）。
    """
    from src.services.stock_value_service import force_reset_running

    result = force_reset_running()
    logger.warning("[ValueAssessment] force-release: was_running=%s", result["was_running"])
    return {
        "status": "released",
        "was_running": result["was_running"],
        "message": "价值评估运行状态已强制复位",
    }


@router.get("/value-assessments/history")
async def value_assessment_history(
    code: str = Query(..., description="股票代码"),
    days: int = Query(10, ge=1, le=60, description="返回最近 N 个交易日评估记录"),
):
    service = StockValueService()
    items = await service.get_assessment_history(code, days=days)
    return {"items": items}


@router.get("/value-assessments/daily-review")
async def get_daily_review(
    date: Optional[str] = Query(None, description="交易日期，格式 YYYY-MM-DD，默认今日"),
    format: str = Query("json", description="返回格式：json（默认）或 markdown"),
):
    """收盘价值评估日报：汇总当日评估统计、评级变化 Top5、持仓股摘要。"""
    service = StockValueService()
    data = await service.generate_daily_review_report(trade_date=date)
    if format == "markdown":
        from src.reports import render_daily_review
        return {"markdown": render_daily_review(data), "trade_date": data.get("trade_date")}
    return data


@router.get("/value-assessments/holdings-report")
async def get_holdings_report(
    date: Optional[str] = Query(None, description="交易日期，格式 YYYY-MM-DD，默认今日"),
    format: str = Query("json", description="返回格式：json（默认）或 markdown"),
):
    """持仓专项评估报告：对当前持仓个股生成价值分析、风险评估、操作建议。"""
    service = StockValueService()
    data = await service.generate_holdings_report(trade_date=date)
    if format == "markdown":
        from src.reports import render_holdings_report
        return {"markdown": render_holdings_report(data), "trade_date": data.get("trade_date")}
    return data


@router.get("/value-assessments/cycle")
async def get_assessment_cycle(
    date: Optional[str] = Query(None, description="交易日期，格式 YYYY-MM-DD，默认今日"),
):
    """评估周期状态：查询指定交易日盘前+收盘评估是否均已完成。"""
    service = StockValueService()
    return await service.get_cycle_summary(trade_date=date)

