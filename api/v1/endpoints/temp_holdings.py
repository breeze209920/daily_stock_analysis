# -*- coding: utf-8 -*-
"""每日强度前5「临时待确认持仓」API（/api/v1/temp-holdings，按登录用户隔离）。

接口
    GET    ""              当日候选（自动跨日失效 + 按需生成当日强度前5，幂等）
    GET    "/confirmed"    已确认持仓（跨日保留，仅标记不下单）
    GET    "/history"      失效/忽略历史
    POST   "/{code}/confirm"  确认（body: amount, quantity），按计划均价联动写入真实持仓
    POST   "/{code}/undo"     撤销确认，并同步删除对应真实持仓
    POST   "/{code}/ignore"   忽略
    GET    "/candidate/{code}"  按代码取候选详情（供个股中控详情页）
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from api.deps import require_platform_user
from src.stock_platform.temp_holdings import PlatformUserTempHoldingsService

router = APIRouter()


class ConfirmRequest(BaseModel):
    amount: float = Field(..., gt=0, description="计划金额（元）")
    quantity: float = Field(..., gt=0, description="计划股数")


@router.get("/candidate/{code}", summary="按代码取候选详情（个股中控详情页）")
async def get_candidate(code: str, actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return await run_in_threadpool(_get_candidate_sync, code, actor)


def _get_candidate_sync(code: str, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    item = service.get_by_code(int(actor.id), code)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "candidate_not_found"})
    return {"success": True, "item": item}


@router.get("", summary="当日强度前5临时持仓（自动失效+生成）")
async def get_today(actor=Depends(require_platform_user)) -> Dict[str, Any]:
    return await run_in_threadpool(_get_today_sync, actor)


def _get_today_sync(actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    return {"success": True, **service.ensure_today(int(actor.id))}


@router.get("/confirmed", summary="已确认持仓（跨日保留，仅标记）")
async def get_confirmed(
    limit: int = Query(100, ge=1, le=500),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_get_confirmed_sync, limit, actor)


def _get_confirmed_sync(limit: int, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    return {"success": True, "items": service.confirmed_holdings(int(actor.id), limit=limit)}


@router.get("/history", summary="失效/忽略历史")
async def get_history(
    limit: int = Query(50, ge=1, le=500),
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_get_history_sync, limit, actor)


def _get_history_sync(limit: int, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    return {"success": True, "items": service.history(int(actor.id), limit=limit)}


@router.post("/{code}/confirm", summary="确认一只候选（仅标记，不下单）")
async def confirm_candidate(
    code: str,
    body: ConfirmRequest,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_confirm_candidate_sync, code, body, actor)


def _confirm_candidate_sync(code: str, body: ConfirmRequest, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    try:
        item = service.confirm(int(actor.id), code, body.amount, body.quantity)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "candidate_not_pending"})
    return {"success": True, "item": item}


@router.post("/{code}/undo", summary="撤销确认，恢复待确认")
async def undo_candidate(
    code: str,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_undo_candidate_sync, code, actor)


def _undo_candidate_sync(code: str, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    item = service.undo_confirm(int(actor.id), code)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "candidate_not_confirmed"})
    return {"success": True, "item": item}


@router.post("/{code}/ignore", summary="忽略一只候选")
async def ignore_candidate(
    code: str,
    actor=Depends(require_platform_user),
) -> Dict[str, Any]:
    return await run_in_threadpool(_ignore_candidate_sync, code, actor)


def _ignore_candidate_sync(code: str, actor) -> Dict[str, Any]:
    service = PlatformUserTempHoldingsService()
    item = service.ignore(int(actor.id), code)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "candidate_not_pending"})
    return {"success": True, "item": item}
