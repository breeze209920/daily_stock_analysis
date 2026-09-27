"""Strategy backtest endpoints for the stock platform."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from api.deps import require_platform_user
from src.stock_platform.backtest import (
    BacktestPlatformError,
    StockBacktestService,
    serialize_backtest_equity,
    serialize_backtest_run,
    serialize_backtest_trade,
)
from src.stock_platform.strategy_engine import StrategyExecutionError

router = APIRouter()


class BacktestRunRequest(BaseModel):
    strategy_id: int = Field(..., ge=1)
    strategy_version_id: Optional[int] = Field(None, ge=1)
    timeframe: str = Field("1D", min_length=1, max_length=16)
    limit: int = Field(500, ge=2, le=5000)
    start_time: Optional[int] = Field(None, ge=1)
    end_time: Optional[int] = Field(None, ge=1)
    initial_capital: float = Field(100000.0, gt=0)
    fee_rate: float = Field(0.0005, ge=0, le=0.1)
    slippage_rate: float = Field(0.0005, ge=0, le=0.1)
    timeout_seconds: float = Field(5.0, ge=0.1, le=30.0)


def _raise(exc: Exception) -> None:
    if isinstance(exc, BacktestPlatformError):
        status_code = exc.status_code
        code = exc.code
    else:
        status_code = 422
        code = "strategy_execution_failed"
    raise HTTPException(
        status_code=status_code,
        detail={"error": code, "message": str(exc)},
    ) from exc


@router.post("")
async def run_backtest(
    body: BacktestRunRequest,
    actor=Depends(require_platform_user),
):
    try:
        row = await run_in_threadpool(
            StockBacktestService().run_backtest,
            actor=actor,
            strategy_id=body.strategy_id,
            version_id=body.strategy_version_id,
            timeframe=body.timeframe,
            limit=body.limit,
            start_time=body.start_time,
            end_time=body.end_time,
            initial_capital=body.initial_capital,
            fee_rate=body.fee_rate,
            slippage_rate=body.slippage_rate,
            timeout_seconds=body.timeout_seconds,
        )
    except (BacktestPlatformError, StrategyExecutionError) as exc:
        _raise(exc)
    return serialize_backtest_run(row)


@router.get("")
async def list_backtests(
    strategy_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=500),
    actor=Depends(require_platform_user),
):
    rows = StockBacktestService().list_runs(
        actor=actor,
        strategy_id=strategy_id,
        limit=limit,
    )
    return {"items": [serialize_backtest_run(row) for row in rows], "total": len(rows)}


@router.get("/{run_id}")
async def get_backtest(
    run_id: int,
    actor=Depends(require_platform_user),
):
    service = StockBacktestService()
    try:
        row = service.get_run(actor=actor, run_id=run_id)
    except BacktestPlatformError as exc:
        _raise(exc)
    return {
        **serialize_backtest_run(row),
        "trades": [serialize_backtest_trade(trade) for trade in service.get_trades(run_id=run_id)],
        "equity": [serialize_backtest_equity(item) for item in service.get_equity(run_id=run_id)],
    }

