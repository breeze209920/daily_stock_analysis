"""Strategy lifecycle and version endpoints for the stock platform."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    StrategyAccountItem,
    StrategyCashLedgerItem,
    StrategyCommandItem,
    StrategyCommandRequest,
    StrategyCreateRequest,
    StrategyEquityCurve,
    StrategyInterventionReport,
    StrategyItem,
    StrategyPositionItem,
    StrategyTradeItem,
    StrategyVersionCreateRequest,
)
from src.stock_platform.cash import CashService
from src.stock_platform.commands import (
    StrategyCommandService,
    StrategyPlatformError,
    serialize_command,
    serialize_strategy,
)
from src.stock_platform.orders import OrderPlatformError
from src.stock_platform.performance import StrategyPerformanceService

router = APIRouter()


def _raise(exc: StrategyPlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


def _raise_order(exc: OrderPlatformError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("/{strategy_id}/account", response_model=StrategyAccountItem)
async def get_strategy_account(
    strategy_id: int,
    actor=Depends(require_platform_user),
) -> StrategyAccountItem:
    """策略资金账户：初始资金 / 可用余额 / 冻结资金。"""
    try:
        data = CashService().get_account(strategy_id=int(strategy_id), user_id=int(actor.id))
    except OrderPlatformError as exc:
        _raise_order(exc)
    return StrategyAccountItem(**data)


@router.get("/{strategy_id}/cash-ledger", response_model=list[StrategyCashLedgerItem])
async def list_strategy_cash_ledger(
    strategy_id: int,
    limit: int = 100,
    actor=Depends(require_platform_user),
) -> list[StrategyCashLedgerItem]:
    """策略资金流水（倒序，含每笔变动后的余额快照）。"""
    try:
        rows = CashService().list_ledger(
            strategy_id=int(strategy_id),
            user_id=int(actor.id),
            limit=int(limit),
        )
    except OrderPlatformError as exc:
        _raise_order(exc)
    return [StrategyCashLedgerItem(**row) for row in rows]


@router.get("/{strategy_id}/positions", response_model=list[StrategyPositionItem])
async def list_strategy_positions(
    strategy_id: int,
    actor=Depends(require_platform_user),
) -> list[StrategyPositionItem]:
    """策略持仓：数量、成本、现价、市值与浮盈。"""
    try:
        rows = StrategyPerformanceService().list_positions(
            strategy_id=int(strategy_id),
            user_id=int(actor.id),
        )
    except OrderPlatformError as exc:
        _raise_order(exc)
    return [StrategyPositionItem(**row) for row in rows]


@router.get("/{strategy_id}/trades", response_model=list[StrategyTradeItem])
async def list_strategy_trades(
    strategy_id: int,
    limit: int = 100,
    actor=Depends(require_platform_user),
) -> list[StrategyTradeItem]:
    """策略成交明细（倒序）。"""
    try:
        rows = StrategyPerformanceService().list_trades(
            strategy_id=int(strategy_id),
            user_id=int(actor.id),
            limit=int(limit),
        )
    except OrderPlatformError as exc:
        _raise_order(exc)
    return [StrategyTradeItem(**row) for row in rows]


@router.get("/{strategy_id}/equity", response_model=StrategyEquityCurve)
async def get_strategy_equity_curve(
    strategy_id: int,
    limit: int = 500,
    actor=Depends(require_platform_user),
) -> StrategyEquityCurve:
    """策略净值曲线（正序）与总收益 / 最大回撤 / 累计盈亏。"""
    try:
        data = StrategyPerformanceService().equity_curve(
            strategy_id=int(strategy_id),
            user_id=int(actor.id),
            limit=int(limit),
        )
    except OrderPlatformError as exc:
        _raise_order(exc)
    return StrategyEquityCurve(**data)


@router.get("/{strategy_id}/interventions", response_model=StrategyInterventionReport)
async def get_strategy_interventions(
    strategy_id: int,
    limit: int = 50,
    actor=Depends(require_platform_user),
) -> StrategyInterventionReport:
    """自动决策与人工干预对比：订单数、成交数、成交额、已实现盈亏。"""
    try:
        data = StrategyPerformanceService().intervention_report(
            strategy_id=int(strategy_id),
            user_id=int(actor.id),
            limit=int(limit),
        )
    except OrderPlatformError as exc:
        _raise_order(exc)
    return StrategyInterventionReport(**data)


@router.get("", response_model=list[StrategyItem])
async def list_strategies(actor=Depends(require_platform_user)) -> list[StrategyItem]:
    rows = StrategyCommandService().list_strategies(owner_id=int(actor.id))
    return [StrategyItem(**serialize_strategy(row)) for row in rows]


@router.post("", response_model=StrategyItem)
async def create_strategy(
    body: StrategyCreateRequest,
    actor=Depends(require_platform_user),
) -> StrategyItem:
    try:
        row = StrategyCommandService().create_strategy(
            owner_id=int(actor.id),
            name=body.name,
            market=body.market,
            symbol=body.symbol,
            description=body.description,
            execution_mode=body.execution_mode,
            broker_id=body.broker_id,
            initial_capital=body.initial_capital,
            config=body.config,
        )
    except StrategyPlatformError as exc:
        _raise(exc)
    return StrategyItem(**serialize_strategy(row))


@router.post("/{strategy_id}/versions")
async def create_strategy_version(
    strategy_id: int,
    body: StrategyVersionCreateRequest,
    actor=Depends(require_platform_user),
):
    try:
        row = StrategyCommandService().create_version(
            owner_id=int(actor.id),
            strategy_id=strategy_id,
            code=body.code,
            parameters=body.parameters,
            parameter_schema=body.parameter_schema,
        )
    except StrategyPlatformError as exc:
        _raise(exc)
    return {
        "id": int(row.id),
        "strategy_id": int(row.strategy_id),
        "version_no": int(row.version_no),
        "code_hash": row.code_hash,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.post("/{strategy_id}/commands", response_model=StrategyCommandItem)
async def enqueue_strategy_command(
    strategy_id: int,
    body: StrategyCommandRequest,
    actor=Depends(require_platform_user),
) -> StrategyCommandItem:
    try:
        row = StrategyCommandService().enqueue_command(
            actor=actor,
            strategy_id=strategy_id,
            command_type=body.command_type,
            idempotency_key=body.idempotency_key,
            payload=body.payload,
        )
    except StrategyPlatformError as exc:
        _raise(exc)
    return StrategyCommandItem(**serialize_command(row))

