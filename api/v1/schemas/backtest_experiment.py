# -*- coding: utf-8 -*-
"""回测实验与参数扫描的请求 / 响应契约。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ExperimentCreateRequest(BaseModel):
    """创建参数扫描实验（只展开组合，不执行）。"""

    name: str = Field(..., min_length=1, max_length=128, description="实验名称")
    strategy_name: str = Field(..., description="扫描目标策略名，取值见 /targets")
    start_date: str = Field(..., pattern=r"^\d{8}$", description="回测开始日 YYYYMMDD")
    end_date: str = Field(..., pattern=r"^\d{8}$", description="回测结束日 YYYYMMDD")
    grid: Dict[str, Any] = Field(
        ...,
        description="参数网格 {参数名: [候选值, ...]}；参数名必须在该策略声明的参数面内",
    )
    base_params: Dict[str, Any] = Field(
        default_factory=dict, description="不参与扫描的固定参数（同样受参数面校验）"
    )
    context: Dict[str, Any] = Field(
        default_factory=dict,
        description="策略级非参数上下文（如 factors 因子集），直通策略配置构建，不参与组合展开",
    )
    objective_metric: str = Field(
        "sharpe_ratio", description="寻优目标指标，取值见 /targets 返回的 metrics"
    )
    objective_direction: str = Field("max", pattern="^(max|min)$", description="寻优方向")
    description: Optional[str] = Field(None, description="实验说明")


class ExperimentRunRequest(BaseModel):
    """分批执行未完成的参数组合。"""

    max_runs: int = Field(
        5, ge=1, le=50, description="本次执行的最大组合数；可多次调用续跑剩余组合"
    )


class SweepTargetResponse(BaseModel):
    """可扫描目标及其参数面、可用指标。"""

    targets: List[Dict[str, Any]]


class ExperimentResponse(BaseModel):
    experiment: Dict[str, Any]


class ExperimentDetailResponse(BaseModel):
    experiment: Dict[str, Any]
    runs: Optional[List[Dict[str, Any]]] = None


class ExperimentListResponse(BaseModel):
    total: int
    items: List[Dict[str, Any]]


class ExperimentRunResponse(BaseModel):
    experiment: Dict[str, Any]
    executed_runs: int
    remaining_runs: int


class ExperimentBestResponse(BaseModel):
    """单实验的最优组合。"""

    experiment_id: int
    available: bool
    objective_metric: Optional[str] = None
    objective_value: Optional[float] = None
    params: Optional[Dict[str, Any]] = None
    metrics: Optional[Dict[str, Any]] = None
    reason: Optional[str] = None


class StrategyObjectiveResponse(BaseModel):
    """策略级绩效（实验台账回传，供 Agent 学习摘要使用）。"""

    strategy_name: str
    available: bool
    best: Optional[Dict[str, Any]] = None
    learning_summary: Optional[Dict[str, Any]] = None
