# -*- coding: utf-8 -*-
"""模块自动验收闭环 API。

- ``GET  /acceptance/status``  两个模块的实时体检结论、修复结果与调度状态
- ``GET  /acceptance/audit``   最近若干轮审计记录（异常 → 修复动作 → 修复后结果）
- ``POST /acceptance/run``     人工触发一轮验收（异步执行，管理员）

沿用仓库统一的 ``{"success": true, "data": ...}`` 包装。
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from api.deps import require_admin
from src.services import acceptance

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/status", summary="模块自动验收状态（全市场台账 / 下一交易日预测）")
def get_acceptance_status() -> dict:
    return {"success": True, "data": acceptance.get_status()}


@router.get("/audit", summary="验收审计记录（异常、修复动作、修复后结果）")
def get_acceptance_audit(
    limit: int = Query(50, ge=1, le=500, description="返回最近多少轮"),
    day: Optional[str] = Query(None, description="指定日期 YYYY-MM-DD，默认当天"),
) -> dict:
    return {"success": True, "data": {"records": acceptance.list_audit(limit=limit, day=day)}}


@router.post(
    "/run",
    dependencies=[Depends(require_admin)],
    summary="人工触发一轮验收（异步执行）",
)
def trigger_acceptance_run(
    request: Request,
    module: str = Query(
        "all",
        pattern="^(all|market_ledger|next_day_prediction)$",
        description="all / market_ledger / next_day_prediction",
    ),
) -> dict:
    started = acceptance.trigger_acceptance(module, trigger=f"manual:{getattr(request.state, 'request_id', '-')}")
    logger.info("[acceptance] 人工触发 module=%s started=%s", module, started)
    return {"success": True, "data": {"module": module, "started": started}}
