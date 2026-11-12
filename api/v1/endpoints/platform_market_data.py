"""Normalized equity market data endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from api.deps import require_platform_user
from api.v1.schemas.equity_market import (
    EquityBarItem,
    EquityKLineResponse,
    EquityQuoteResponse,
    EquityStoredKLineResponse,
)
from data_provider.equity.base import EquityDataError
from data_provider.equity.service import EquityMarketDataService
from src.stock_platform.instruments import resolve_instrument

router = APIRouter()


@lru_cache(maxsize=1)
def _service() -> EquityMarketDataService:
    """进程内共享实例。

    `EquityMarketDataService` 的 K 线/报价缓存是实例级 dict，若每个请求都新建
    实例，缓存永远不会命中，中控台每次打开都要重新外呼行情源。
    """
    return EquityMarketDataService()


def _bar_item(bar, *, market: str, symbol: str) -> EquityBarItem:
    timestamp = int(bar.timestamp_utc)
    if hasattr(bar, "trade_date") and getattr(bar, "trade_date") is not None:
        trade_date = bar.trade_date.isoformat()
    else:
        timezone_info = ZoneInfo(resolve_instrument(market, symbol).timezone)
        trade_date = datetime.fromtimestamp(timestamp, tz=timezone.utc).astimezone(
            timezone_info
        ).date().isoformat()
    return EquityBarItem(
        timestamp_utc=timestamp,
        trade_date=trade_date,
        open=float(bar.open),
        high=float(bar.high),
        low=float(bar.low),
        close=float(bar.close),
        volume=float(bar.volume or 0.0),
        amount=float(bar.amount) if bar.amount is not None else None,
        source=bar.source,
    )


@router.get("/quote", response_model=EquityQuoteResponse)
async def get_equity_quote(
    market: str = Query(..., min_length=2, max_length=16),
    symbol: str = Query(..., min_length=1, max_length=64),
    _actor=Depends(require_platform_user),
) -> EquityQuoteResponse:
    try:
        quote = await run_in_threadpool(
            _service().get_quote, market=market, symbol=symbol
        )
    except EquityDataError as exc:
        raise HTTPException(
            status_code=502,
            detail={"error": exc.code, "message": str(exc)},
        ) from exc
    return EquityQuoteResponse(**quote.to_dict())


@router.get("/kline", response_model=EquityKLineResponse)
async def get_equity_kline(
    market: str = Query(..., min_length=2, max_length=16),
    symbol: str = Query(..., min_length=1, max_length=64),
    timeframe: str = Query("1D", min_length=1, max_length=16),
    limit: int = Query(300, ge=1, le=5000),
    before_time: Optional[int] = Query(None, ge=1),
    after_time: Optional[int] = Query(None, ge=1),
    _actor=Depends(require_platform_user),
) -> EquityKLineResponse:
    try:
        bars = await run_in_threadpool(
            _service().get_klines,
            market=market,
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
        )
    except EquityDataError as exc:
        raise HTTPException(
            status_code=502,
            detail={"error": exc.code, "message": str(exc)},
        ) from exc
    return EquityKLineResponse(
        market=market,
        symbol=symbol,
        timeframe=timeframe,
        bars=[_bar_item(bar, market=market, symbol=symbol) for bar in bars],
        total=len(bars),
    )


@router.get("/stored-kline", response_model=EquityStoredKLineResponse)
async def get_stored_equity_kline(
    market: str = Query(..., min_length=2, max_length=16),
    symbol: str = Query(..., min_length=1, max_length=64),
    timeframe: str = Query("1D", min_length=1, max_length=16),
    limit: int = Query(300, ge=1, le=5000),
    before_time: Optional[int] = Query(None, ge=1),
    after_time: Optional[int] = Query(None, ge=1),
    _actor=Depends(require_platform_user),
) -> EquityStoredKLineResponse:
    rows = _service().get_stored_bars(
        market=market,
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
        before_time=before_time,
        after_time=after_time,
    )
    return EquityStoredKLineResponse(
        market=market,
        symbol=symbol,
        timeframe=timeframe,
        bars=[_bar_item(row, market=market, symbol=symbol) for row in rows],
        total=len(rows),
    )
