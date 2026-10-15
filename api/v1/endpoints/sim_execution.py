# -*- coding: utf-8 -*-
"""人机协同交易：执行质量对比分析 + 人工下单智能校验/推荐（新增只读与纯校验接口）。

与 ``api/v1/endpoints/sim.py`` 的关系：
    交易写操作（下单/撤单/撮合）仍在 ``sim.py``；本模块只提供**只读分析**与**无副作用校验**，
    单独成文件以便与下单链路解耦、便于灰度与单测。

接口：
    GET  /api/v1/sim/accounts/{account_id}/execution-comparison  人工 vs 自动 执行质量对比
    POST /api/v1/sim/accounts/{account_id}/order-advice          下单前校验与委托类型推荐
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from api.v1.endpoints.sim import require_platform_user
from src.sim_trading.accounts import SimAccountError
from src.sim_trading.execution_analytics import SimExecutionAnalyticsService
from src.sim_trading.order_advisor import OrderIntent, evaluate_order
from src.sim_trading.orders import SimOrderError, SimOrderService

logger = logging.getLogger(__name__)

router = APIRouter()


class ExecutionComparisonResponse(BaseModel):
    """人工 vs 自动执行质量对比（结构见 execution_analytics.summarize_execution）。"""

    model_config = ConfigDict(extra="allow")


class OrderAdviceRequest(BaseModel):
    symbol: str = Field(..., description="6 位 A 股代码")
    side: str = Field("buy", description="buy / sell")
    quantity: float = Field(..., description="委托数量（买入需 100 股整数倍）")
    order_type: str = Field("market", description="market / limit")
    limit_price: Optional[float] = Field(None, description="限价单必填")
    name: str = Field("", description="标的名称（用于 ST 涨跌停口径）")


def _raise(exc: Exception) -> None:
    raise HTTPException(
        status_code=getattr(exc, "status_code", 400),
        detail={"error": getattr(exc, "code", "error"), "message": str(exc)},
    ) from exc


@router.get(
    "/accounts/{account_id}/execution-comparison",
    response_model=ExecutionComparisonResponse,
)
async def execution_comparison(
    account_id: int,
    days: int = 0,
    limit: int = 5000,
    actor=Depends(require_platform_user),
) -> ExecutionComparisonResponse:
    """人工执行与自动执行的成交效率/滑点/成功率对比（含按方向·委托类型·标的维度）。"""
    try:
        payload = SimExecutionAnalyticsService().comparison(
            account_id=account_id,
            user_id=int(actor.id),
            days=max(0, int(days)),
            limit=max(1, min(int(limit), 20000)),
        )
    except SimAccountError as exc:
        _raise(exc)
    return ExecutionComparisonResponse(**payload)


@router.post("/accounts/{account_id}/order-advice")
async def order_advice(
    account_id: int,
    body: OrderAdviceRequest,
    actor=Depends(require_platform_user),
) -> dict[str, Any]:
    """下单前校验：数量/价格合法性 + 资金与持仓校验 + 委托类型推荐 + 风险提示。"""
    user_id = int(actor.id)
    service = SimOrderService()
    try:
        account = service.account_snapshot(account_id=account_id, user_id=user_id)
        positions = service.list_positions(account_id=account_id, user_id=user_id)
    except (SimAccountError, SimOrderError) as exc:
        _raise(exc)

    from src.sim_trading.pricing import fetch_reference_bar

    try:
        bar = fetch_reference_bar(body.symbol) or {}
    except Exception as exc:  # noqa: BLE001 - 取不到行情时交给校验层报错
        logger.info("[order-advice] %s 行情不可用: %s", body.symbol, exc)
        bar = {}

    held = 0.0
    for position in positions:
        if str(position.get("symbol")) == str(body.symbol):
            held = float(position.get("quantity") or 0)
            break

    # 注意口径：账户序列化字段名是 ``cash_available``（不是 available_cash/cash），
    # 早前的实现读错键会让"可用资金"恒为 0 → 所有买入都被误判为资金不足。
    cash_available = float(account.get("cash_available") or 0.0)
    advice = evaluate_order(
        OrderIntent(
            symbol=body.symbol,
            side=body.side,
            quantity=float(body.quantity or 0),
            reference_price=float(bar.get("price") or 0.0),
            order_type=body.order_type,
            name=body.name,
            limit_price=body.limit_price,
            prev_close=float(bar.get("prev_close") or 0.0) or None,
            available_cash=cash_available,
            position_quantity=held,
        )
    )
    payload = {
        "ok": advice.ok,
        "errors": advice.errors,
        "warnings": advice.warnings,
        "recommended_order_type": advice.recommended_order_type,
        "recommended_quantity": advice.recommended_quantity,
        "reasons": advice.reasons,
        "estimated_notional": advice.estimated_notional,
        "estimated_fee": advice.estimated_fee,
        "reference_price": advice.reference_price,
        "limit_band": advice.limit_band,
        "checks": advice.checks,
        "market_available": bool(bar.get("price")),
        "holding_quantity": held,
        "available_cash": cash_available,
        "cash_frozen": float(account.get("cash_frozen") or 0.0),
    }
    return payload
