# -*- coding: utf-8 -*-
"""
短线复盘七步数据 API
====================

- GET /api/v1/short-term-review/sentiment        整体七步复盘数据（聚合接口）
- GET /api/v1/short-term-review/limit-up-ladder  连板梯队详情
- GET /api/v1/short-term-review/dragon-tiger     龙虎榜资金流向
"""

import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from src.services.short_term_review_service import ShortTermReviewService
from src.utils.simple_ttl_cache import TTLCache

logger = logging.getLogger(__name__)

router = APIRouter()

# 连板梯队：每次都要重新抓上游 + 重算（实测 ~4.2s / 304KB），而同一交易日内几十秒内的
# 结果几乎一样。页面每次刷新都会打这个接口，缓存 45s 后从 4.2s 变成毫秒级（2026-10-17）。
_LADDER_CACHE = TTLCache(ttl_seconds=45, max_entries=8)

# 注意：以下三个接口内部都是阻塞式网络抓取（akshare / requests），必须声明为同步 ``def``，
# 由 FastAPI 放进线程池执行。写成 ``async def`` 会占住事件循环，上游行情源一卡，
# 整个 API（含登录、健康检查）都会无响应，前端就会报「无法连接服务器」。

def _get_service() -> ShortTermReviewService:
    return ShortTermReviewService()


def _default_date() -> str:
    return datetime.now().strftime("%Y%m%d")


@router.get("/sentiment")
def get_sentiment(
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
def get_limit_up_ladder(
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

    cached = _LADDER_CACHE.get(date)
    if cached is not None:
        return cached

    try:
        from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher
        fetcher = ShortTermSentimentFetcher()
        raw = fetcher.fetch_all_raw(date=date)
        svc = _get_service()
        ladder_data = svc._calc_limit_up_ladder(raw)
        _attach_composite_scores(ladder_data)
        payload = {"success": True, "date": date, "data": ladder_data}
        _LADDER_CACHE.set(date, payload)
        return payload
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _attach_composite_scores(ladder_data: dict) -> None:
    """为打板个股注入「甲乙综合评分」并按综合评分降序重排。

    评分快照由后台任务批量预计算（批量预测很慢，不能在请求里现算），此处**只读缓存**；
    快照不可用时保持原有「潜力分」顺序，不影响梯队主功能。
    """
    boards = ladder_data.get("board_stocks")
    if not boards:
        return
    try:
        from src.services.quant.jiayi_composite_score import lookup_scores, snapshot_meta
        from src.services.short_term_review_service import evaluate_four_price_consistency

        scores = lookup_scores([str(b.get("code") or "") for b in boards])
        for board in boards:
            item = scores.get(str(board.get("code") or ""))
            if not item:
                continue
            board["prediction"] = item.get("prediction")
            # 四价（Kronos 融合口径）与涨停概率（打板分类口径）来自不同模型，
            # 并排容易被误读成互相印证；这里显式标注矛盾/弱支持，只增字段不改预测值。
            check = evaluate_four_price_consistency(
                code=str(board.get("code") or ""),
                name=str(board.get("name") or ""),
                limit_up_prob=board.get("limit_up_prob"),
                base_prob=board.get("limit_up_prob_base"),
                prediction=item.get("prediction"),
            )
            if check:
                board["four_price_check"] = check
            board["composite_score"] = item.get("composite_score")
            board["rating"] = item.get("rating")
            board["rating_label"] = item.get("rating_label")
            board["score_dimensions"] = item.get("dimensions")
            board["score_reasons"] = item.get("reasons")
            board["missing_dimensions"] = item.get("missing_dimensions")
            # 结构化基本面（PE/PB/ROE/股息率/市值），供列表页与详情页直接展示与追溯
            board["fundamentals"] = item.get("fundamentals")
        # 综合评分优先、潜力分兜底：保证「按综合评分从高到低」且未评分标的排在后面
        boards.sort(
            key=lambda x: (x.get("composite_score") if x.get("composite_score") is not None else -1,
                           x.get("promote_score") or 0),
            reverse=True,
        )
        ladder_data["composite_meta"] = snapshot_meta()
    except Exception as exc:  # noqa: BLE001 - 评分不可用不得影响梯队主功能
        logger.warning("[short-term-review] 综合评分注入失败，保持原排序: %s", exc)


@router.get("/dragon-tiger")
def get_dragon_tiger(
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
