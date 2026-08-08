from fastapi import APIRouter, HTTPException
from typing import List

from api.v1.schemas.broker import (
    BrokerAccountInfo,
    BrokerCancelRequest,
    BrokerEntrust,
    BrokerLoginRequest,
    BrokerLoginResponse,
    BrokerOrderRequest,
    BrokerOrderResponse,
    BrokerPosition,
    BrokerTrade,
)
from src.services.broker.ths_broker_service import BrokerNodeError, ths_service_instance
from src.services.broker.ths_risk_controller import RiskControlError

router = APIRouter()


def _handle(exc: BrokerNodeError) -> HTTPException:
    return HTTPException(status_code=502, detail=str(exc))


def _handle_risk(exc: RiskControlError) -> HTTPException:
    return HTTPException(status_code=429, detail=str(exc))


@router.post("/login", response_model=BrokerLoginResponse)
async def login_broker(req: BrokerLoginRequest):
    try:
        success = ths_service_instance.login(req)
        if success:
            return BrokerLoginResponse(
                success=True,
                message="Connected to THS broker node",
                token="mock-token-123",
            )
        return BrokerLoginResponse(success=False, message="Login failed, check node connectivity")
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.get("/account", response_model=BrokerAccountInfo)
async def get_account():
    try:
        return ths_service_instance.get_account_info()
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.get("/positions", response_model=List[BrokerPosition])
async def get_positions():
    try:
        return ths_service_instance.get_positions()
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.get("/orders", response_model=List[BrokerEntrust])
async def get_orders():
    """当日委托查询。"""
    try:
        return ths_service_instance.get_orders()
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.get("/trades", response_model=List[BrokerTrade])
async def get_trades():
    """当日成交查询。"""
    try:
        return ths_service_instance.get_trades()
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.post("/buy", response_model=BrokerOrderResponse)
async def buy(req: BrokerOrderRequest):
    """限价买入（真实委托）；auto_trade=true 时走服务端风控。"""
    try:
        return ths_service_instance.buy(req, auto_trade=req.auto_trade)
    except RiskControlError as exc:
        raise _handle_risk(exc)
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.post("/sell", response_model=BrokerOrderResponse)
async def sell(req: BrokerOrderRequest):
    """限价卖出（真实委托）；auto_trade=true 时走服务端风控。"""
    try:
        return ths_service_instance.sell(req, auto_trade=req.auto_trade)
    except RiskControlError as exc:
        raise _handle_risk(exc)
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.get("/risk")
async def risk_status():
    """服务端自动交易风控状态。"""
    return ths_service_instance.risk_status()


@router.post("/cancel", response_model=BrokerOrderResponse)
async def cancel(req: BrokerCancelRequest):
    """按委托编号撤单。"""
    try:
        return ths_service_instance.cancel_order(req)
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.post("/cancel-all", response_model=BrokerOrderResponse)
async def cancel_all():
    """撤销全部当日委托。"""
    try:
        return ths_service_instance.cancel_all_orders()
    except BrokerNodeError as exc:
        raise _handle(exc)


@router.post("/sync")
async def sync_positions():
    """刷新节点连接并校验账户可读，返回节点信息。"""
    try:
        ok = ths_service_instance.sync()
        return {
            "success": ok,
            "message": "Sync triggered" if ok else "Node not reachable",
            "node": ths_service_instance.node_info,
        }
    except BrokerNodeError as exc:
        raise _handle(exc)
