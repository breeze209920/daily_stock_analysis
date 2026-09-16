# -*- coding: utf-8 -*-
"""
Experiment tools — 回测参数扫描实验（台账）只读工具。

Tools:
- list_backtest_experiment_targets: 可扫描策略及其参数面 / 可用目标指标 / 组合与单次上限
- get_backtest_experiment_best_params: 某策略最近一次已完成实验的最优参数组合
- list_backtest_experiments: 实验台账（状态、进度、目标指标与最优值）

三个工具均为**只读**：不创建、不执行、不删除实验。发起扫描仍走 REST
（``POST /backtest-experiments`` 建实验、``POST /backtest-experiments/{id}/run`` 分批执行）；
这里只做台账投影，不在工具层复算指标，也不编造缺失字段。
"""

import logging
from typing import Any

from src.agent.tools.registry import ToolDefinition, ToolParameter

logger = logging.getLogger(__name__)

_experiment_service = None

# 实验状态取值，与 BacktestExperiment 列的注释保持一致
_EXPERIMENT_STATUSES = ("pending", "running", "partial", "completed", "failed")

# 单次返回的实验条数上限：模型可能给出任意 limit，这里在边界处收口
_MAX_LIST_LIMIT = 100
_DEFAULT_LIST_LIMIT = 20


def _get_experiment_service():
    """懒加载 + 单例，避免循环依赖与重复实例化。"""
    global _experiment_service
    if _experiment_service is None:
        from src.services.backtest_experiment_service import BacktestExperimentService
        _experiment_service = BacktestExperimentService()
    return _experiment_service


def _coerce_limit(limit: Any) -> int:
    """把模型传来的 limit 收敛到 [1, _MAX_LIST_LIMIT]，非法值回落默认值。"""
    try:
        value = int(limit)
    except (TypeError, ValueError):
        return _DEFAULT_LIST_LIMIT
    return max(1, min(value, _MAX_LIST_LIMIT))


def _coerce_offset(offset: Any) -> int:
    try:
        return max(0, int(offset))
    except (TypeError, ValueError):
        return 0


# ============================================================
# list_backtest_experiment_targets
# ============================================================

def _handle_list_backtest_experiment_targets() -> dict:
    """列出可扫描目标；无已注册执行器时返回空列表而不是报错。"""
    try:
        svc = _get_experiment_service()
        targets = svc.supported_targets()
        return {
            "total": len(targets),
            "targets": [
                {
                    "strategy_name": item.get("strategy_name"),
                    "display_name": item.get("display_name"),
                    "description": item.get("description"),
                    "scope": item.get("scope"),
                    "params": item.get("params"),
                    "default_objective_metric": item.get("default_objective_metric"),
                    "metrics": item.get("metrics"),
                    "max_combinations": item.get("max_combinations"),
                    "max_runs_per_call": item.get("max_runs_per_call"),
                }
                for item in targets
            ],
        }
    except Exception:
        logger.warning("[experiment_tools] list_backtest_experiment_targets error", exc_info=True)
        return {"error": "Failed to list backtest experiment targets."}


list_backtest_experiment_targets_tool = ToolDefinition(
    name="list_backtest_experiment_targets",
    description=(
        "List the strategies that support parameter sweeps (backtest experiments). "
        "For each target returns its tunable parameters, the objective metrics it can optimize "
        "(with descriptions) and the grid/run caps. "
        "Use this to learn what can be tuned and which metric to optimize; read-only."
    ),
    parameters=[],
    handler=_handle_list_backtest_experiment_targets,
    category="data",
)


# ============================================================
# get_backtest_experiment_best_params
# ============================================================

def _handle_get_backtest_experiment_best_params(strategy_name: str = "") -> dict:
    """取某策略最近一次已完成实验的最优参数；无已完成实验时显式声明 unavailable。"""
    if not strategy_name:
        return {
            "supported": False,
            "error": (
                "strategy_name is required. Use list_backtest_experiment_targets "
                "to see the available strategies."
            ),
        }

    try:
        svc = _get_experiment_service()
        best = svc.best_params(strategy_name)
        if best is None:
            return {
                "strategy_name": strategy_name,
                "supported": False,
                "info": (
                    "No completed backtest experiment with a scored parameter combination "
                    "exists for this strategy yet."
                ),
            }
        return {
            "strategy_name": best.get("strategy_name", strategy_name),
            "supported": True,
            "experiment_id": best.get("experiment_id"),
            "experiment_name": best.get("experiment_name"),
            "objective_metric": best.get("objective_metric"),
            "objective_value": best.get("objective_value"),
            "params": best.get("params"),
        }
    except Exception:
        logger.warning("[experiment_tools] get_backtest_experiment_best_params error", exc_info=True)
        return {"error": "Failed to retrieve best experiment parameters."}


get_backtest_experiment_best_params_tool = ToolDefinition(
    name="get_backtest_experiment_best_params",
    description=(
        "Get the best parameter combination of a strategy's most recent COMPLETED parameter-sweep "
        "experiment, plus the objective metric and its value. "
        "Read-only. Returns supported=false when no completed experiment exists yet."
    ),
    parameters=[
        ToolParameter(
            name="strategy_name",
            type="string",
            description=(
                "Strategy identifier of the sweep target, e.g. 'factor_rotation'. "
                "Use list_backtest_experiment_targets to discover valid names."
            ),
            required=True,
        ),
    ],
    handler=_handle_get_backtest_experiment_best_params,
    category="data",
)


# ============================================================
# list_backtest_experiments
# ============================================================

def _handle_list_backtest_experiments(
    strategy_name: str = "",
    status: str = "",
    limit: int = _DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> dict:
    """列出实验台账（按 id 倒序，最新在前）。"""
    if status and status not in _EXPERIMENT_STATUSES:
        return {"error": f"status must be one of {list(_EXPERIMENT_STATUSES)}."}

    try:
        svc = _get_experiment_service()
        result = svc.list_experiments(
            strategy_name=strategy_name or None,
            status=status or None,
            limit=_coerce_limit(limit),
            offset=_coerce_offset(offset),
        )
        items = result.get("items", []) or []
        return {
            "total": result.get("total", 0),
            "count": len(items),
            "items": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "strategy_name": item.get("strategy_name"),
                    "status": item.get("status"),
                    "objective_metric": item.get("objective_metric"),
                    "objective_direction": item.get("objective_direction"),
                    "best_objective_value": item.get("best_objective_value"),
                    "total_runs": item.get("total_runs", 0),
                    "completed_runs": item.get("completed_runs", 0),
                    "failed_runs": item.get("failed_runs", 0),
                    "start_date": item.get("start_date"),
                    "end_date": item.get("end_date"),
                    "created_at": item.get("created_at"),
                    "finished_at": item.get("finished_at"),
                }
                for item in items
            ],
        }
    except Exception:
        logger.warning("[experiment_tools] list_backtest_experiments error", exc_info=True)
        return {"error": "Failed to list backtest experiments."}


list_backtest_experiments_tool = ToolDefinition(
    name="list_backtest_experiments",
    description=(
        "List parameter-sweep experiment ledger entries, newest first, with status, progress, "
        "objective metric and best value. "
        "Read-only: it never creates, runs or deletes experiments."
    ),
    parameters=[
        ToolParameter(
            name="strategy_name",
            type="string",
            description="Optional strategy filter, e.g. 'factor_rotation'.",
            required=False,
        ),
        ToolParameter(
            name="status",
            type="string",
            description="Optional status filter (default: all).",
            required=False,
            enum=list(_EXPERIMENT_STATUSES),
        ),
        ToolParameter(
            name="limit",
            type="integer",
            description=f"Max entries to return (default: {_DEFAULT_LIST_LIMIT}, max: {_MAX_LIST_LIMIT}).",
            required=False,
            default=_DEFAULT_LIST_LIMIT,
        ),
        ToolParameter(
            name="offset",
            type="integer",
            description="Pagination offset (default: 0).",
            required=False,
            default=0,
        ),
    ],
    handler=_handle_list_backtest_experiments,
    category="data",
)


# ============================================================
# Exported tool list
# ============================================================

ALL_EXPERIMENT_TOOLS = [
    list_backtest_experiment_targets_tool,
    get_backtest_experiment_best_params_tool,
    list_backtest_experiments_tool,
]
