# -*- coding: utf-8 -*-
"""甲乙综合评分 API
==================

- GET /api/v1/jiayi-score/snapshot   全量快照（含元信息、权重、评级档）
- GET /api/v1/jiayi-score/stocks     按代码批量取（供列表页/详情页）
- GET /api/v1/jiayi-score/live       固定预测四价 × 实时动态高低收（含偏差与风险提示）
- GET /api/v1/jiayi-score/meta       仅元信息（数据时间/覆盖情况）
- POST /api/v1/jiayi-score/refresh   手动触发重算（同步，供排障）

口径与算法见 ``src/services/quant/jiayi_composite_score.py``；该模块已在 docstring
中写明四维权重、评级档位与数据来源，保证「评分计算逻辑可追溯」。
"""

from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from src.services.next_day_live_monitor import build_live_monitor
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


@router.get("/live")
async def get_live_monitor(
    codes: str = Query(..., description="股票代码，逗号分隔（最多 20 只）"),
    band_warn_pct: float = Query(
        default=0.3, ge=0.0, le=5.0,
        description="实时价距预测区间上下沿不足该比例（%）时给「接近」提示"),
):
    """固定预测四价 × 实时动态高低收：给「甲乙K线分析预测」卡片的动态行供数。

    口径（与卡片上方的固定预测严格区分）：
        · 固定预测：来自评分快照，**只读**（绝不触发构建）；目标交易日 = 下一交易日；
        · 实时动态：来自实时行情（自带 10s TTL 缓存），属于**当前交易日**；
        · 只有两者交易日相同才给「偏移 / 区间位置 / 是否突破」的对照，
          否则并列展示并提示口径不同日（见 next_day_live_monitor 的说明）。

    性能：本接口不触发任何模型推理；行情走 10s 缓存，单只冷启动约 1~3s，
    故行情取数放线程池执行，不阻塞事件循环。
    """
    wanted: List[str] = [c.strip().upper() for c in codes.split(",") if c.strip()][:20]
    if not wanted:
        raise HTTPException(status_code=400, detail="codes 不能为空")

    try:
        items = lookup_scores(wanted)   # 只读快照，未收录的代码不会出现在返回里

        from src.services.kline_service import fetch_realtime_quote

        quotes = await run_in_threadpool(
            lambda: {c: fetch_realtime_quote(c) for c in wanted})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    from datetime import datetime

    fetched_at = datetime.now().isoformat()
    payload = []
    missing: List[str] = []
    for code in wanted:
        item = items.get(code)
        if not item:
            missing.append(code)
            continue
        quote = quotes.get(code)
        quote_dict = quote.model_dump() if hasattr(quote, "model_dump") else (quote or {})
        payload.append({
            "stock_code": code,
            "stock_name": (item.get("name") or quote_dict.get("stock_name")),
            "prediction": item.get("prediction") or {},
            "prediction_trade_date": item.get("trade_date"),
            "monitor": build_live_monitor(
                item.get("prediction") or {}, quote_dict, band_warn_pct=band_warn_pct),
        })

    return {
        "success": True,
        "data": {"items": payload, "missing": missing, "fetched_at": fetched_at},
    }


@router.post("/refresh")
async def post_refresh(force: bool = Query(default=True)):
    """同步触发一次重算（批量预测较慢，仅供排障/手动补算）。"""
    try:
        # 后台线程重算，立即返回；60s 级模型推理绝不放请求路径（2026-10-10 事故教训）。
        result = refresh_composite_snapshot(force=True, async_refresh=True)
        return {"success": True, **result}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
