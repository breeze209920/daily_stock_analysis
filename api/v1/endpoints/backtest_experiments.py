# -*- coding: utf-8 -*-
"""回测实验与参数扫描接口。

- ``GET    /backtest-experiments/targets``              可扫描目标与参数面
- ``POST   /backtest-experiments``                      创建实验（展开参数网格，不执行）
- ``GET    /backtest-experiments``                      实验列表
- ``GET    /backtest-experiments/objective/{name}``     策略级绩效（学习摘要）
- ``GET    /backtest-experiments/{id}``                 实验详情（可含各组合结果）
- ``GET    /backtest-experiments/{id}/best``            最优参数组合
- ``POST   /backtest-experiments/{id}/run``             分批执行未完成组合（可续跑）
- ``DELETE /backtest-experiments/{id}``                 删除实验及其组合

参数名、取值范围、枚举与因子名的合法性统一由 ``src/core/strategy`` 的契约校验，
接口层只负责把契约错误翻译成统一错误体，不重复实现校验。
"""

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from api.v1.errors import api_error
from api.v1.schemas.backtest_experiment import (
    ExperimentBestResponse,
    ExperimentCreateRequest,
    ExperimentDetailResponse,
    ExperimentListResponse,
    ExperimentResponse,
    ExperimentRunRequest,
    ExperimentRunResponse,
    StrategyObjectiveResponse,
    SweepTargetResponse,
)
from src.services.backtest_experiment_service import BacktestExperimentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/backtest-experiments", tags=["量化回测实验"])


def _get_service() -> BacktestExperimentService:
    return BacktestExperimentService()


def _invalid_experiment(exc: Exception) -> HTTPException:
    return api_error(400, "invalid_experiment", str(exc))


@router.get("/targets", response_model=SweepTargetResponse)
def list_sweep_targets() -> SweepTargetResponse:
    """列出可扫描目标：策略参数面、可用指标、组合数上限。"""
    return SweepTargetResponse(targets=_get_service().supported_targets())


@router.post("", response_model=ExperimentResponse)
def create_experiment(payload: ExperimentCreateRequest) -> ExperimentResponse:
    """创建实验并落库全部参数组合；此时不执行任何回测。"""
    try:
        experiment = _get_service().create_experiment(
            name=payload.name,
            strategy_name=payload.strategy_name,
            start_date=payload.start_date,
            end_date=payload.end_date,
            grid=payload.grid,
            base_params=payload.base_params,
            context=payload.context,
            objective_metric=payload.objective_metric,
            objective_direction=payload.objective_direction,
            description=payload.description,
        )
    except KeyError as exc:
        raise _invalid_experiment(exc) from exc
    except ValueError as exc:
        raise _invalid_experiment(exc) from exc
    return ExperimentResponse(experiment=experiment)


@router.get("", response_model=ExperimentListResponse)
def list_experiments(
    strategy_name: Optional[str] = Query(None, description="按策略名过滤"),
    status: Optional[str] = Query(
        None,
        description=(
            "按状态过滤：pending(未开始)/partial(部分完成，可续跑)/"
            "running(执行中)/completed/failed"
        ),
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> ExperimentListResponse:
    """实验列表（按创建时间倒序）。"""
    result = _get_service().list_experiments(
        strategy_name=strategy_name, status=status, limit=limit, offset=offset
    )
    return ExperimentListResponse(total=result["total"], items=result["items"])


@router.get("/objective/{strategy_name}", response_model=StrategyObjectiveResponse)
def get_strategy_objective(strategy_name: str) -> StrategyObjectiveResponse:
    """取策略级绩效：最近一次完成实验的最优参数与学习摘要。

    尚无完成实验时 ``available=false``，下游应回落到中性权重，
    而不是把整体汇总冒名成策略绩效。
    """
    service = _get_service()
    best = service.best_params(strategy_name)
    return StrategyObjectiveResponse(
        strategy_name=strategy_name,
        available=best is not None,
        best=best,
        learning_summary=service.get_learning_summary(strategy_name),
    )


@router.get("/{experiment_id}", response_model=ExperimentDetailResponse)
def get_experiment(
    experiment_id: int,
    with_runs: bool = Query(False, description="是否返回各参数组合的执行结果"),
) -> ExperimentDetailResponse:
    """实验详情。"""
    try:
        payload = _get_service().get_experiment(experiment_id, with_runs=with_runs)
    except ValueError as exc:
        raise api_error(404, "experiment_not_found", str(exc)) from exc

    runs = payload.pop("runs", None)
    return ExperimentDetailResponse(experiment=payload, runs=runs)


@router.get("/{experiment_id}/best", response_model=ExperimentBestResponse)
def get_experiment_best(experiment_id: int) -> ExperimentBestResponse:
    """取实验的最优参数组合。"""
    try:
        payload = _get_service().get_experiment(experiment_id, with_runs=True)
    except ValueError as exc:
        raise api_error(404, "experiment_not_found", str(exc)) from exc

    best_run_id = payload.get("best_run_id")
    if best_run_id is None:
        return ExperimentBestResponse(
            experiment_id=experiment_id,
            available=False,
            reason="尚无完成且产出目标指标的参数组合",
        )
    best_run = next((row for row in payload.get("runs") or [] if row["id"] == best_run_id), None)
    return ExperimentBestResponse(
        experiment_id=experiment_id,
        available=True,
        objective_metric=payload.get("objective_metric"),
        objective_value=payload.get("best_objective_value"),
        params=payload.get("best_params"),
        metrics=(best_run or {}).get("metrics"),
    )


@router.post("/{experiment_id}/run", response_model=ExperimentRunResponse)
async def run_experiment(
    experiment_id: int,
    payload: Optional[ExperimentRunRequest] = None,
) -> ExperimentRunResponse:
    """分批执行未完成的参数组合。

    组合较多时建议多次调用按批跑完：已完成的组合自动跳过，重复调用不会重复消耗。
    """
    max_runs = payload.max_runs if payload is not None else None
    try:
        result = await _get_service().run_experiment(experiment_id, max_runs=max_runs)
    except ValueError as exc:
        raise api_error(404, "experiment_not_found", str(exc)) from exc
    except RuntimeError as exc:
        raise api_error(409, "experiment_busy", str(exc)) from exc
    except KeyError as exc:
        raise _invalid_experiment(exc) from exc
    return ExperimentRunResponse(
        experiment=result["experiment"],
        executed_runs=result["executed_runs"],
        remaining_runs=result["remaining_runs"],
    )


@router.delete("/{experiment_id}")
def delete_experiment(experiment_id: int) -> Dict[str, Any]:
    """删除实验及其全部参数组合记录。"""
    if not _get_service().delete_experiment(experiment_id):
        raise api_error(404, "experiment_not_found", f"实验 {experiment_id} 不存在")
    return {"deleted": True, "experiment_id": experiment_id}
