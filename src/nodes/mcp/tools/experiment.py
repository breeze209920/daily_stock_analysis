"""
回测实验（参数扫描）只读工具

与 ``src/agent/tools/experiment_tools.py`` 暴露**同一组能力**，但面向不同消费者：
Agent 侧为节省上下文预算对字段做裁剪；本节点返回台账原始记录（服务层 ``to_dict()``），
供内部调用方按需取用。两者都是只读——不创建、不执行、不删除实验，
发起扫描仍通过 ``/backtest-experiments`` 的 REST 接口。

层级约定：``src/nodes`` 不反向依赖 ``src.agent``，故此处只依赖
``src.services.backtest_experiment_service`` 与 ``src.agent_core`` 基类。
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from src.agent_core.base import BaseTool, ToolResult

# 实验状态取值，与 BacktestExperiment 列的注释保持一致
_EXPERIMENT_STATUSES = ("pending", "running", "partial", "completed", "failed")

# 单次返回条数上限，防止调用方给出任意 limit
_MAX_LIST_LIMIT = 100


def _get_experiment_service():
    """懒加载，避免模块级导入即创建数据库依赖。"""
    from src.services.backtest_experiment_service import BacktestExperimentService
    return BacktestExperimentService()


class ListBacktestExperimentTargetsInput(BaseModel):
    """输入"""


class ListBacktestExperimentTargetsOutput(ToolResult):
    """输出"""
    data: List[Dict[str, Any]] = Field(default_factory=list)


class ListBacktestExperimentTargetsTool(
    BaseTool[ListBacktestExperimentTargetsInput, ListBacktestExperimentTargetsOutput]
):
    """列出支持参数扫描的策略及其参数面与上限"""

    name = "list_backtest_experiment_targets"
    description = "列出支持参数扫描（回测实验）的策略，及其可调参数、可用目标指标、组合数上限与单次执行上限"
    input_model = ListBacktestExperimentTargetsInput
    output_model = ListBacktestExperimentTargetsOutput

    async def execute(
        self, input_data: ListBacktestExperimentTargetsInput
    ) -> ListBacktestExperimentTargetsOutput:
        """执行"""
        return ListBacktestExperimentTargetsOutput(data=_get_experiment_service().supported_targets())


class GetBacktestExperimentBestParamsInput(BaseModel):
    """输入"""
    strategy_name: str = Field(..., description="扫描目标策略名，如 factor_rotation")


class GetBacktestExperimentBestParamsOutput(ToolResult):
    """输出"""
    available: bool = Field(True, description="是否存在已完成的扫描实验")
    data: Optional[Dict[str, Any]] = Field(None, description="最优参数组合；available 为 false 时为 None")


class GetBacktestExperimentBestParamsTool(
    BaseTool[GetBacktestExperimentBestParamsInput, GetBacktestExperimentBestParamsOutput]
):
    """取某策略最近一次已完成实验的最优参数组合"""

    name = "get_backtest_experiment_best_params"
    description = "取某策略最近一次已完成的参数扫描实验的最优参数组合，含目标指标与其取值"
    input_model = GetBacktestExperimentBestParamsInput
    output_model = GetBacktestExperimentBestParamsOutput

    async def execute(
        self, input_data: GetBacktestExperimentBestParamsInput
    ) -> GetBacktestExperimentBestParamsOutput:
        """执行"""
        best = _get_experiment_service().best_params(input_data.strategy_name)
        if best is None:
            return GetBacktestExperimentBestParamsOutput(available=False)
        return GetBacktestExperimentBestParamsOutput(available=True, data=best)


class ListBacktestExperimentsInput(BaseModel):
    """输入"""
    strategy_name: Optional[str] = Field(None, description="按策略名过滤")
    status: Optional[str] = Field(
        None, description="按状态过滤：pending/running/partial/completed/failed"
    )
    limit: int = Field(20, description=f"返回条数上限（默认 20，最大 {_MAX_LIST_LIMIT}）")
    offset: int = Field(0, description="分页偏移（默认 0）")


class ListBacktestExperimentsOutput(ToolResult):
    """输出"""
    total: int = Field(0, description="匹配的实验总数（不受 limit 影响）")
    count: int = Field(0, description="本次返回条数")
    items: List[Dict[str, Any]] = Field(default_factory=list)


class ListBacktestExperimentsTool(
    BaseTool[ListBacktestExperimentsInput, ListBacktestExperimentsOutput]
):
    """列出实验台账（按 id 倒序，最新在前）"""

    name = "list_backtest_experiments"
    description = "列出参数扫描实验台账（最新在前），含状态、进度、目标指标与最优值"
    input_model = ListBacktestExperimentsInput
    output_model = ListBacktestExperimentsOutput

    async def execute(
        self, input_data: ListBacktestExperimentsInput
    ) -> ListBacktestExperimentsOutput:
        """执行"""
        status = (input_data.status or "").strip()
        if status and status not in _EXPERIMENT_STATUSES:
            return ListBacktestExperimentsOutput(
                success=False,
                error_message=f"status 必须是 {list(_EXPERIMENT_STATUSES)} 之一",
            )

        result = _get_experiment_service().list_experiments(
            strategy_name=(input_data.strategy_name or "").strip() or None,
            status=status or None,
            limit=max(1, min(int(input_data.limit), _MAX_LIST_LIMIT)),
            offset=max(0, int(input_data.offset)),
        )
        items = result.get("items", []) or []
        return ListBacktestExperimentsOutput(
            total=result.get("total", 0),
            count=len(items),
            items=items,
        )
