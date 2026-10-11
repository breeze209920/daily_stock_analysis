# -*- coding: utf-8 -*-
"""甲乙综合评分 API
==================

- GET /api/v1/jiayi-score/snapshot   全量快照（含元信息、权重、评级档）
- GET /api/v1/jiayi-score/stocks     按代码批量取（供列表页/详情页）
- GET /api/v1/jiayi-score/meta       仅元信息（数据时间/覆盖情况）
- POST /api/v1/jiayi-score/refresh   手动触发重算（同步，供排障）

口径与算法见 ``src/services/quant/jiayi_composite_score.py``；该模块已在 docstring
中写明四维权重、评级档位与数据来源，保证「评分计算逻辑可追溯」。
"""

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query

from src.services.quant.jiayi_composite_score import (
    get_composite_snapshot,
    lookup_scores,
    refresh_composite_snapshot,
    snapshot_meta,
)

router = APIRouter()


@router.get("/meta")
async def get_meta():
    """快照元信息：数据时间、覆盖数量、TTL、权重与评级档。"""
    try:
        return {"success": True, "data": snapshot_meta()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/snapshot")
async def get_snapshot(force: bool = Query(default=False, description="强制重算（慢）")):
    """全量综合评分快照。默认读缓存，毫秒级返回。"""
    try:
        snap = get_composite_snapshot(force=force)
        return {"success": bool(snap.get("items")), "data": snap}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/stocks")
async def get_stocks(
    codes: str = Query(..., description="股票代码，逗号分隔，如 600825,002733"),
):
    """按代码批量取综合评分；未收录的代码不会出现在返回里。"""
    wanted: List[str] = [c.strip() for c in codes.split(",") if c.strip()]
    if not wanted:
        raise HTTPException(status_code=400, detail="codes 不能为空")
    try:
        items = lookup_scores(wanted)
        meta = snapshot_meta()
        return {
            "success": True,
            "data": {"items": items, "missing": [c for c in wanted if c not in items]},
            "meta": meta,
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/refresh")
async def post_refresh(force: bool = Query(default=True)):
    """同步触发一次重算（批量预测较慢，仅供排障/手动补算）。"""
    try:
        # 后台线程重算，立即返回；60s 级模型推理绝不放请求路径（2026-10-10 事故教训）。
        result = refresh_composite_snapshot(force=True, async_refresh=True)
        return {"success": True, **result}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
