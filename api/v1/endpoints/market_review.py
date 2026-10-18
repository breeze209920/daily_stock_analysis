# -*- coding: utf-8 -*-
"""开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）API。

- GET  /market-review/latest             最近一次综合研判报告
- GET  /market-review/history            历史报告列表
- GET  /market-review/industry-heatmap   全行业分类热力图（行业等权涨跌幅）
- POST /market-review/run                手动触发/强制刷新当日综合研判
"""

from datetime import date
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel

from src.services.industry_heatmap_service import build_industry_heatmap
from src.services.industry_hierarchy_service import build_industry_force_graph
from src.services.industry_flow_service import build_industry_flow_graph
from src.services.market_force_map_service import (
    build_snapshot_background,
    latest_trade_date,
    load_snapshot,
)
from src.services.market_review_service import MarketReviewAsOfError, MarketReviewService

router = APIRouter()


def get_market_review_service() -> MarketReviewService:
    return MarketReviewService()


class RunMarketReviewRequest(BaseModel):
    record_date: Optional[date] = None
    force: bool = False
    # 指定时点生成研判，如 "2026-09-26 09:19"；今日时点即时生成不落库，历史时点回放落库记录
    as_of: Optional[str] = None


@router.get("/latest")
async def get_latest_market_review(
    service: MarketReviewService = Depends(get_market_review_service),
):
    rows = service.get_latest(limit=1)
    if not rows:
        return {"success": True, "data": None, "message": "今日尚无综合研判报告，可手动触发"}
    return {"success": True, "data": rows[0]}


@router.get("/history")
async def get_market_review_history(
    limit: int = 7,
    service: MarketReviewService = Depends(get_market_review_service),
):
    limit = max(1, min(int(limit), 30))
    return {"success": True, "data": service.get_latest(limit=limit)}


@router.get("/industry-heatmap")
async def get_industry_heatmap(
    trade_date: Optional[date] = None,
    min_members: int = 3,
    code: str = "",
):
    """全行业分类热力图：仓库日线全市场逐票行情按 ``stock_basic`` 行业等权聚合。

    ``min_members`` 过滤成分股过少的行业（默认 3），``trade_date`` 缺省取仓库最新交易日。
    ``code`` 可选：顺带回传该股所属行业（供控制台「行业板块」维度使用，纯读同一份词典）。
    仓库被盘后写入占用 / 词典不可用时返回 ``success=False`` 而不抛错，前端渲染提示文案。
    """
    return await build_industry_heatmap(
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
        stock_code=code or "",
    )


@router.get("/industry-force-graph")
async def get_industry_force_graph(
    trade_date: Optional[date] = None,
    min_members: int = 3,
):
    """行业势力图：申万一级 -> 二级行业层级 x 仓库日线当日行情。

    与 ``industry-heatmap`` 的口径（等权涨跌幅 / 成交额 / 涨跌家数 / 领涨领跌）一致，
    只是改走具备父子层级的申万分类；层级词典缺失或仓库不可用时返回 ``success=False``。
    """
    return await build_industry_force_graph(
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
    )


@router.get("/industry-capital-flow")
async def get_industry_capital_flow(
    trade_date: Optional[date] = None,
    min_members: int = 3,
    period: str = "1d",
):
    """行业资金流向（动态势力图）：节点权重 + 迁移矩阵 + 周期切换。

    口径见 ``src/services/industry_flow_service.py``：
    ``net_flow_yi = amount_yi × change_pct / 100``（推导值，非逐笔主力资金）。
    """
    return await build_industry_flow_graph(
        period=period,
        trade_date=trade_date.isoformat() if trade_date else None,
        min_members=min_members,
    )


@router.get("/market-force-map")
async def get_market_force_map():
    """全维市场势力图：参与主体/交易行为/异动/基本面 -> 行业 -> 个股。"""
    snapshot = load_snapshot()
    if snapshot is None:
        return {
            "success": False,
            "data": None,
            "message": "市场势力图快照尚未生成，请先触发刷新",
        }
    return {"success": True, "data": snapshot}


@router.post("/market-force-map/refresh", status_code=202)
async def refresh_market_force_map(background_tasks: BackgroundTasks):
    """后台重建快照；外部数据抓取较慢，不阻塞当前请求。"""
    snapshot = load_snapshot() or {}
    trade_date = snapshot.get("trade_date") or latest_trade_date()
    background_tasks.add_task(build_snapshot_background, str(trade_date))
    return {
        "success": True,
        "message": "市场势力图刷新已启动",
        "trade_date": str(trade_date),
    }


@router.post("/run")
async def run_market_review(
    req: RunMarketReviewRequest,
    service: MarketReviewService = Depends(get_market_review_service),
):
    try:
        import asyncio

        result = await asyncio.to_thread(
            service.run_analysis,
            record_date=req.record_date,
            force=req.force,
            as_of=req.as_of,
        )
        return {"success": True, "data": result}
    except MarketReviewAsOfError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc))
