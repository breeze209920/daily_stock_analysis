# -*- coding: utf-8 -*-
"""全局最优策略 API（P4 接入层）
=================================

把 P0–P3 内核通过 :mod:`src.services.quant.global_strategy_runtime` 暴露为可观测、
可审计的 HTTP 端点。设计红线：

* **默认只读预览**：``POST /cycles`` 默认 ``dry_run=true``，不建规则、不下单；
* **双授权门**：真正建 Alert 规则需请求 ``authorized=true`` + ``dry_run=false``，
  且服务端 ``GLOBAL_STRATEGY_DISPATCH_ENABLED=1``；任一不满足自动降级 dry-run，
  响应里 ``dispatch_requested / dispatch_executed`` 明示差异；
* **无未来函数**：实际行情只能通过 ``/cycles/{id}/settle`` 事后回填，预览接口
  不接受 outcome 字段；
* **决策—执行分离**：本端点从不引用 auto_trader / orders。

端点：
  - POST /api/v1/global-strategy/cycles        运行一个策略周期（默认预览）
  - GET  /api/v1/global-strategy/cycles        最近周期列表
  - POST /api/v1/global-strategy/cycles/{id}/settle   T+1 结果回填（调用方显式判定）
  - POST /api/v1/global-strategy/settlements/run     用真实日线批量回填到期影子
  - GET  /api/v1/global-strategy/review         影子复盘（命中/误报/漏报/精度）
  - GET  /api/v1/global-strategy/state          峰值与动态线状态
  - GET  /api/v1/global-strategy/audit          落地审计日志
  - GET  /api/v1/global-strategy/config         当前配置与口径说明（供 UI 帮助）
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from src.services.quant.global_strategy import ExitConfig, MonitorConfig, SelectionConfig
from src.services.quant.global_strategy_runtime import (
    StrategyRuntime,
    dispatch_enabled_from_env,
    get_runtime,
)
from src.services.quant.global_strategy_settlement import (
    ActualProvider,
    DbActualBarProvider,
    settle_due_cycles,
)

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_ROWS = 5000
MAX_POSITIONS = 200


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------
class CycleRequest(BaseModel):
    """一次策略周期的输入。 ``outcome`` 刻意不存在——结果只能事后 settle。"""

    four_price_rows: List[Dict[str, Any]] = Field(default_factory=list, description="四价榜导出行")
    positions: List[Dict[str, Any]] = Field(default_factory=list, description="持仓 serialize_position 行")
    candidates: Optional[List[Dict[str, Any]]] = Field(default=None, description="已适配候选（优先于四价榜）")
    quotes: Dict[str, Dict[str, Any]] = Field(default_factory=dict, description="code → 行情快照")
    features: Dict[str, Dict[str, Any]] = Field(default_factory=dict, description="code → 衍生特征")
    predicted_by_code: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict, description="code → 当时可见的 OHLC 预测（进入影子记录）"
    )
    target_date: Optional[str] = None
    dry_run: bool = Field(default=True, description="默认预览；false + authorized + 服务端总闸才落库")
    authorized: bool = Field(default=False, description="调用方显式授权建立提醒规则")
    note: str = ""
    selection: Optional[Dict[str, Any]] = Field(default=None, description="SelectionConfig 部分覆盖")
    monitor: Optional[Dict[str, Any]] = Field(default=None, description="MonitorConfig 部分覆盖")
    exit: Optional[Dict[str, Any]] = Field(default=None, description="ExitConfig 部分覆盖")


class SettleRequest(BaseModel):
    """T+1 真实结果回填；命中身份由调用方显式判定，端点不臆断。"""

    actual_by_code: Dict[str, Dict[str, Any]] = Field(default_factory=dict, description="code → 实际 OHLC")
    hit_signals_by_code: Dict[str, List[str]] = Field(default_factory=dict)
    missed_signals_by_code: Dict[str, List[str]] = Field(default_factory=dict)


class SettlementRunRequest(BaseModel):
    """批量回填到期影子记录；默认严格 T+1，不回填当日。"""

    target_date: Optional[str] = Field(default=None, description="只回填该目标日，缺省=全部到期")
    allow_same_day: bool = Field(default=False, description="允许回填当日（需收盘后真实日线已落库）")
    max_cycles: int = Field(default=50, ge=1, le=200, description="单次最多扫描周期数")


# ---------------------------------------------------------------------------
# 依赖注入点（测试可覆盖）
# ---------------------------------------------------------------------------
_RUNTIME: Optional[StrategyRuntime] = None
_BAR_PROVIDER: Optional[ActualProvider] = None


def _get_runtime() -> StrategyRuntime:
    return _RUNTIME if _RUNTIME is not None else get_runtime()


def _get_bar_provider() -> ActualProvider:
    return _BAR_PROVIDER if _BAR_PROVIDER is not None else DbActualBarProvider()


def _config_or_none(cls: Any, overrides: Optional[Dict[str, Any]]) -> Any:
    if not overrides:
        return None
    try:
        return replace(cls(), **overrides)
    except TypeError as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_config", "message": f"{cls.__name__}: {exc}"},
        ) from exc


def _validate_size(req: CycleRequest) -> None:
    if len(req.four_price_rows) > MAX_ROWS or len(req.candidates or []) > MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail={"error": "payload_too_large", "message": f"候选上限 {MAX_ROWS}"},
        )
    if len(req.positions) > MAX_POSITIONS:
        raise HTTPException(
            status_code=400,
            detail={"error": "payload_too_large", "message": f"持仓上限 {MAX_POSITIONS}"},
        )


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------
@router.post("/cycles", summary="运行一个策略周期（默认 dry-run）")
async def run_cycle(request: CycleRequest) -> Dict[str, Any]:
    """选股 → 盯盘 → HLC 止盈止损 → 去重 → 影子 → 复盘（不返回 future outcome）。"""
    _validate_size(request)
    runtime = _get_runtime()
    try:
        result = await run_in_threadpool(
            runtime.run_cycle,
            four_price_rows=request.four_price_rows,
            positions=request.positions,
            candidates=request.candidates,
            quotes=request.quotes,
            features=request.features,
            predicted_by_code=request.predicted_by_code,
            target_date=request.target_date,
            dry_run=request.dry_run,
            authorized=request.authorized,
            selection_config=_config_or_none(SelectionConfig, request.selection),
            monitor_config=_config_or_none(MonitorConfig, request.monitor),
            exit_config=_config_or_none(ExitConfig, request.exit),
            note=request.note,
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - API 边界统一转 500，保留信息供审计
        logger.error("global strategy cycle failed: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"{type(exc).__name__}: {exc}"},
        ) from exc
    return result.to_dict()


@router.get("/cycles", summary="最近策略周期")
async def list_cycles(
    limit: int = Query(default=20, ge=1, le=100),
) -> List[Dict[str, Any]]:
    return await run_in_threadpool(_get_runtime().list_cycles, limit=limit)


@router.post("/cycles/{cycle_id}/settle", summary="回填 T+1 真实结果")
async def settle_cycle(cycle_id: str, request: SettleRequest) -> Dict[str, Any]:
    """只有这里能写入 outcome；未提供的标的保持 pending。"""
    result = await run_in_threadpool(
        _get_runtime().settle_cycle,
        cycle_id,
        request.actual_by_code,
        hit_signals_by_code=request.hit_signals_by_code,
        missed_signals_by_code=request.missed_signals_by_code,
    )
    if result.get("error") == "cycle_not_found":
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "周期不存在"})
    return result


@router.post("/settlements/run", summary="用真实日线批量回填到期影子记录")
async def run_settlements(request: SettlementRunRequest) -> Dict[str, Any]:
    """只读日线仓库的真实 OHLC；缺行保持 pending，不伪造结果、不推断 P&L。"""
    try:
        return await run_in_threadpool(
            settle_due_cycles,
            _get_runtime(),
            provider=_get_bar_provider(),
            target_date=request.target_date,
            allow_same_day=request.allow_same_day,
            max_cycles=request.max_cycles,
        )
    except Exception as exc:  # noqa: BLE001 - API 边界统一转 500
        logger.error("global strategy settlement failed: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"{type(exc).__name__}: {exc}"},
        ) from exc


@router.get("/review", summary="影子复盘：命中/误报/漏报/OHLC 精度")
async def get_review(
    cycle_id: Optional[str] = Query(default=None, description="限定周期，缺省=全量"),
) -> Dict[str, Any]:
    return await run_in_threadpool(_get_runtime().review, cycle_id=cycle_id)


@router.get("/state", summary="峰值与动态止盈止损线状态")
async def get_state() -> Dict[str, Any]:
    return await run_in_threadpool(_get_runtime().state_snapshot)


@router.get("/audit", summary="提醒落地审计日志")
async def get_audit(
    limit: int = Query(default=50, ge=1, le=200),
) -> List[Dict[str, Any]]:
    return await run_in_threadpool(_get_runtime().audit_log, limit=limit)


@router.get("/config", summary="策略口径与配置说明")
async def get_config() -> Dict[str, Any]:
    """给前端帮助弹窗用：明确口径，不返回任何策略信号。"""
    return {
        "selection": SelectionConfig().__dict__,
        "monitor": MonitorConfig().__dict__,
        "exit": ExitConfig().__dict__,
        "principles": [
            "默认 dry-run：预览不建规则、不下单",
            "双授权门：请求 authorized=true 且 dry_run=false，且服务端总闸打开",
            "无未来函数：实际结果只能通过 settle 端点事后回填",
            "T+1 回填只读日线仓库；当日回填需显式 allow_same_day=True",
            "无证据信号记为 unverified，不计入误报分母",
            "只投提醒：不引用任何下单模块",
        ],
        "settlement": {
            "source": "stock_daily",
            "strict_t1_by_default": True,
            "unverified_not_counted_as_false_alarm": True,
            "exit_verification": "真实高低价触线确认，不模拟成交与 P&L",
        },
        "server_dispatch_gate": dispatch_enabled_from_env(),
        "limits": {"max_rows": MAX_ROWS, "max_positions": MAX_POSITIONS},
    }


__all__ = ["router"]
