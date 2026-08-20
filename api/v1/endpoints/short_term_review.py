# -*- coding: utf-8 -*-
"""
短线复盘七步数据 API
====================

- GET /api/v1/short-term-review/sentiment        整体七步复盘数据（聚合接口）
- GET /api/v1/short-term-review/limit-up-ladder  连板梯队详情
- GET /api/v1/short-term-review/dragon-tiger     龙虎榜资金流向
"""

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from src.services.short_term_review_service import ShortTermReviewService

router = APIRouter()


def _get_service() -> ShortTermReviewService:
    return ShortTermReviewService()


def _default_date() -> str:
    return datetime.now().strftime("%Y%m%d")


@router.get("/sentiment")
async def get_sentiment(
    date: Optional[str] = Query(default=None, description="交易日 YYYYMMDD，默认今日"),
    force: bool = Query(default=False, description="强制刷新，忽略30分钟缓存"),
):
    """
    获取完整的七步复盘数据（聚合接口）。

    包含：整体情绪、连板梯队、板块结构、资金流向、亏钱效应、重点标的。

    建议在每日 15:30 收盘后调用，数据约延迟 5-10 分钟。
    """
    date = date or _default_date()
    if len(date) != 8 or not date.isdigit():
        raise HTTPException(status_code=400, detail="date 格式错误，需为 YYYYMMDD")

    try:
        svc = _get_service()
        data = svc.get_daily_sentiment_data(date=date, force=force)
        return {"success": True, "data": data}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/limit-up-ladder")
async def get_limit_up_ladder(
    date: Optional[str] = Query(default=None, description="交易日 YYYYMMDD，默认今日"),
):
    """
    获取连板梯队详情（步骤2专用接口）。

    返回：
    - 各连板层级数量（ladder: {"1": 55, "2": 18, "3": 8}）
    - 梯队断层检测（gaps: [4]）
    - 最高连板标的列表（top_stocks）
    - 昨日高位股今日追踪（yesterday_high_pos_tracking）
    """
    date = date or _default_date()
    if len(date) != 8 or not date.isdigit():
        raise HTTPException(status_code=400, detail="date 格式错误，需为 YYYYMMDD")

    try:
        from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher
        fetcher = ShortTermSentimentFetcher()
        raw = fetcher.fetch_all_raw(date=date)
        svc = _get_service()
        ladder_data = svc._calc_limit_up_ladder(raw)
        return {"success": True, "date": date, "data": ladder_data}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/dragon-tiger")
async def get_dragon_tiger(
    date: Optional[str] = Query(default=None, description="交易日 YYYYMMDD，默认今日"),
):
    """
    获取龙虎榜资金流向数据（步骤4专用接口）。

    返回：
    - 净买额 TOP10 标的
    - 机构买入数量 vs 游资买入数量
    - 总上榜数量
    """
    date = date or _default_date()
    if len(date) != 8 or not date.isdigit():
        raise HTTPException(status_code=400, detail="date 格式错误，需为 YYYYMMDD")

    try:
        from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher
        fetcher = ShortTermSentimentFetcher()
        dt_raw = {"dragon_tiger": fetcher.fetch_dragon_tiger_board(date=date)}
        svc = _get_service()
        flow_data = svc._calc_capital_flow(dt_raw)
        return {"success": True, "date": date, "data": flow_data}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
