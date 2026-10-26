# -*- coding: utf-8 -*-
"""公共池报告接口：**任何账户点开个股都能直接看到**的分析（跨用户共享）。

设计取舍（2026-10-16 用户诉求）：
  · 分析历史按用户分库 → 别的账户跑过的报告本账户看不到，点开只能重新提交任务；
  · 这里把"最新一份报告"暴露成一个跨用户可读的池子：点开即渲染，不再等待；
  · 报告旧了也不阻塞浏览（``stale=true`` 只作提示），用户可一键"更新分析"重跑并写回池子。
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.deps import get_database_manager
from src.services import pool_analysis_cache as pool
from src.storage import DatabaseManager

logger = logging.getLogger(__name__)
router = APIRouter()

# 首屏会为每张卡片并发点开公共池报告，同一只票常被连点多次。
# 这里按 code 做 30s TTL 缓存：报告本身由后台预热写入，30s 内的重复读取没必要再查库。
_POOL_REPORT_TTL = 30.0
_pool_report_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
_pool_report_lock = threading.Lock()


def _cached_pool_report(code: str) -> Dict[str, Any]:
    now = time.monotonic()
    with _pool_report_lock:
        hit = _pool_report_cache.get(code)
        if hit is not None and now - hit[0] < _POOL_REPORT_TTL:
            return hit[1]

    row = pool.get_pool_report(code)
    if not row:
        # 记一次"点开却没有"——下一次池预热会优先补这只票（浏览即预热）
        pool.note_pool_miss(code)
        return {"available": False, "code": code, "message": "公共池还没有这只票的报告"}

    payload = {
        "available": True,
        "pool_id": row.get("pool_id"),
        "code": row.get("stock_code"),
        "name": row.get("stock_name"),
        "generated_at": row.get("generated_at"),
        "age_seconds": row.get("age_seconds"),
        "stale": row.get("stale"),
        "source": row.get("source"),
        "model": row.get("model"),
        "report": row.get("report"),
    }
    with _pool_report_lock:
        _pool_report_cache[code] = (now, payload)
        if len(_pool_report_cache) > 800:
            for key in list(_pool_report_cache.keys())[:160]:
                _pool_report_cache.pop(key, None)
    return payload


class PoolWarmupRequest(BaseModel):
    """预热请求：不传 codes 时用四价台账最新目标日的全量样本作为候选池。"""

    codes: Optional[List[str]] = Field(default=None, description="显式候选代码（缺省用台账全量样本）")
    limit: Optional[int] = Field(default=None, ge=1, le=500, description="本轮最多提交多少只")
    max_age_hours: Optional[float] = Field(default=None, ge=0, le=720, description="超过多久视为过期需重跑")
    force: Optional[bool] = Field(default=None, description="绕过队列预算闸（运维手动预热用）")


class PoolBackfillRequest(BaseModel):
    """回填请求：把各用户库 / 全局库里已有的分析搬进公共池（不用重新分析）。"""

    max_codes: Optional[int] = Field(default=400, ge=1, le=5000, description="最多搬多少只（按代码去重）")
    per_db_limit: Optional[int] = Field(default=400, ge=1, le=5000, description="每个库最多回看多少条记录")


@router.get("/analysis", summary="按代码取公共池里的个股分析（有则直接可看）")
def get_pool_analysis(
    code: str = Query(..., description="股票代码，如 600519 / 003816"),
) -> Dict[str, Any]:
    return _cached_pool_report(code)


@router.get("/analysis/list", summary="公共池个股列表（「个股栏」把池报告并进列表用）")
def get_pool_analysis_list(
    limit: int = Query(120, ge=1, le=500, description="最多返回多少只（最新在前）"),
    keyword: Optional[str] = Query(None, description="按代码/名称过滤"),
    codes: Optional[str] = Query(
        None,
        description=(
            "额外两路来源（逗号分隔）：本账户看过的池报告 + 本账户自己有个股记录的代码；"
            "即使已掉出最新 N 只也要带回来，与最新 N 只按代码去重"
        ),
    ),
    priority: bool = Query(
        None,
        description=(
            "再并上预热优先级头（榜单→选股成果→自选→最近点开过），即「按优先级取 N」；"
            "不传则跟随服务端开关 POOL_BAR_PRIORITY_ENABLED（默认关，覆盖率上台阶后再开）"
        ),
    ),
) -> Dict[str, Any]:
    wanted = [c.strip() for c in str(codes or "").split(",") if c.strip()]
    # 开关放服务端（环境变量）：前端不用发版就能切换"按优先级取 N"（2026-10-17 用户诉求 ④）
    effective_priority = pool.bar_priority_enabled() if priority is None else bool(priority)
    return pool.pool_bar_items(
        limit=limit, keyword=keyword, codes=wanted, priority=effective_priority
    )


@router.get("/analysis/stats", summary="公共池覆盖情况（预热进度 / 新鲜度）")
def get_pool_analysis_stats() -> Dict[str, Any]:
    return pool.pool_stats()


@router.post(
    "/analysis/import",
    summary="把公共池里那份报告落成本账户的一份历史（一键「用池里那份」）",
)
async def post_pool_analysis_import(
    code: str = Query(..., description="股票代码，如 600519"),
    db_manager: DatabaseManager = Depends(get_database_manager),
) -> Dict[str, Any]:
    """一键把池里那份照搬进本账户：不烧模型、秒回；想跑本账户自己的新报告仍走「重新分析」。

    幂等：同一条池报告（按池行 id）重复导入会返回第一次落下的那条记录 id。
    """
    row = pool.get_pool_report(code)
    if not row or not row.get("report"):
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": f"公共池里没有 {code} 的报告"},
        )
    payload = row.get("report") or {}
    manager = db_manager or DatabaseManager.get_instance()
    record_id = await asyncio.to_thread(
        manager.import_pool_analysis_to_history,
        row.get("stock_code") or code,
        payload,
        pool_id=int(row.get("pool_id") or 0),
        pool_generated_at=row.get("generated_at"),
    )
    if not record_id:
        raise HTTPException(
            status_code=500,
            detail={"error": "import_failed", "message": "池报告导入本账户失败，请稍后再试"},
        )
    logger.info("[pool] 池报告导入本账户 code=%s record=%s pool_id=%s", code, record_id, row.get("pool_id"))
    return {
        "ok": True,
        "code": row.get("stock_code") or code,
        "record_id": int(record_id),
        "pool_id": row.get("pool_id"),
        "pool_generated_at": row.get("generated_at"),
    }


@router.post("/analysis/warmup", summary="按优先级预热公共池（后台批量提交分析，接口不等待）")
async def post_pool_analysis_warmup(body: PoolWarmupRequest | None = None) -> Dict[str, Any]:
    req = body or PoolWarmupRequest()
    # 提交本身只是入队，但涉及 DB 查询与锁：丢线程里跑，别占事件循环
    return await asyncio.to_thread(
        pool.submit_warmup,
        codes=req.codes,
        limit=int(req.limit or pool.DEFAULT_WARMUP_BATCH),
        max_age_hours=float(req.max_age_hours if req.max_age_hours is not None else pool.DEFAULT_MAX_AGE_HOURS),
        force=bool(req.force),
    )


@router.post("/analysis/backfill", summary="把已有的分析（各用户库 / 全局库）搬进公共池")
async def post_pool_analysis_backfill(body: PoolBackfillRequest | None = None) -> Dict[str, Any]:
    req = body or PoolBackfillRequest()
    return await asyncio.to_thread(
        pool.backfill_from_existing,
        max_codes=int(req.max_codes or 400),
        per_db_limit=int(req.per_db_limit or 400),
    )
