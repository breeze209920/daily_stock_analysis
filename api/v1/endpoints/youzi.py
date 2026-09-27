"""Youzi, seat, wealthy-investor and private-fund holdings API."""

from __future__ import annotations

from fastapi import APIRouter, Query

from src.services.youzi_analysis_service import get_youzi_overview, get_youzi_stock

router = APIRouter()


@router.get("/overview", summary="全量游资席位、牛散私募与共同持仓")
def youzi_overview(
    force: bool = Query(False, description="忽略缓存并重新拉取公开数据"),
):
    return get_youzi_overview(force=force)


@router.get("/stocks/{code}", summary="单只股票的游资、席位与牛散私募持仓")
def youzi_stock(code: str):
    return get_youzi_stock(code)
