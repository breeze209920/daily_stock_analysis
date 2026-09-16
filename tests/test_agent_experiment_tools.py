# -*- coding: utf-8 -*-
"""回测实验只读工具的回归测试（Agent 工具面 + MCP 节点工具面）。

覆盖：工具定义形状与 schema、台账投影的字段集、无已完成实验时显式声明不可用、
状态过滤与 limit/offset 收敛、错误不外泄原始异常文本，以及 MCP 侧的
pydantic 输入/输出契约与节点注册。

两个工具面共用同一份服务能力，但返回形状不同（Agent 侧裁剪字段以省上下文，
MCP 侧直出台账记录），因此断言分别针对各自契约。
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

from src.agent.tools.experiment_tools import (
    ALL_EXPERIMENT_TOOLS,
    _handle_get_backtest_experiment_best_params,
    _handle_list_backtest_experiment_targets,
    _handle_list_backtest_experiments,
)
from src.agent.tools.registry import ToolDefinition

AGENT_SVC_PATH = "src.agent.tools.experiment_tools._get_experiment_service"
MCP_SVC_PATH = "src.nodes.mcp.tools.experiment._get_experiment_service"

_EXPERIMENT_TOOL_NAMES = {
    "list_backtest_experiment_targets",
    "get_backtest_experiment_best_params",
    "list_backtest_experiments",
}


def _experiment_row(**overrides):
    row = {
        "id": 15,
        "name": "滚动窗口 2026Q2",
        "strategy_name": "factor_rotation",
        "status": "completed",
        "objective_metric": "sharpe_ratio",
        "objective_direction": "max",
        "best_objective_value": -2.0,
        "total_runs": 3,
        "completed_runs": 3,
        "failed_runs": 0,
        "start_date": "20260401",
        "end_date": "20260630",
        "created_at": "2026-07-01T00:00:00",
        "finished_at": "2026-07-01T01:00:00",
    }
    row.update(overrides)
    return row


def _call(tool, **kwargs):
    """按 MCP 节点的方式调用工具：input_model 构造入参后走 async __call__。"""
    return asyncio.run(tool(tool.input_model(**kwargs)))


# ============================================================
# Agent 工具面：定义形状
# ============================================================

def test_all_experiment_tools_are_valid_read_only_definitions():
    assert {td.name for td in ALL_EXPERIMENT_TOOLS} == _EXPERIMENT_TOOL_NAMES
    for td in ALL_EXPERIMENT_TOOLS:
        assert isinstance(td, ToolDefinition)
        assert td.category == "data"
        oai = td.to_openai_tool()
        assert oai["type"] == "function"
        assert oai["function"]["description"]
        assert "parameters" in oai["function"]


def test_targets_tool_takes_no_parameters():
    td = next(t for t in ALL_EXPERIMENT_TOOLS if t.name == "list_backtest_experiment_targets")
    schema = td.to_openai_tool()["function"]["parameters"]
    assert schema.get("properties", {}) == {}
    assert not schema.get("required")


def test_best_params_tool_requires_strategy_name():
    td = next(t for t in ALL_EXPERIMENT_TOOLS if t.name == "get_backtest_experiment_best_params")
    schema = td.to_openai_tool()["function"]["parameters"]
    assert schema["required"] == ["strategy_name"]


def test_list_tool_exposes_status_enum_and_optional_filters():
    td = next(t for t in ALL_EXPERIMENT_TOOLS if t.name == "list_backtest_experiments")
    props = td.to_openai_tool()["function"]["parameters"]["properties"]
    assert props["status"]["enum"] == ["pending", "running", "partial", "completed", "failed"]
    assert {"strategy_name", "limit", "offset"} <= set(props)


def test_experiment_tools_are_registered_with_display_names():
    from api.v1.endpoints.agent import TOOL_DISPLAY_NAMES
    from src.agent.factory import get_tool_registry

    registered = set(get_tool_registry().list_names())
    assert _EXPERIMENT_TOOL_NAMES <= registered
    for name in _EXPERIMENT_TOOL_NAMES:
        assert name in TOOL_DISPLAY_NAMES


# ============================================================
# Agent 工具面：handler 行为
# ============================================================

def test_targets_handler_projects_only_agent_facing_fields():
    svc = MagicMock()
    svc.supported_targets.return_value = [{
        "strategy_name": "factor_rotation",
        "display_name": "因子轮动选股",
        "description": "按因子综合得分选 TopN 并定期调仓的组合回测配置",
        "scope": "cross_section",
        "params": [{"name": "top_n", "type": "int"}],
        "default_factors": ["momentum"],
        "metrics": {"sharpe_ratio": "夏普比率（无风险利率按 3% 计）"},
        "default_objective_metric": "sharpe_ratio",
        "objective_directions": ["max", "min"],
        "max_combinations": 200,
        "max_runs_per_call": 50,
    }]

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_list_backtest_experiment_targets()

    assert payload["total"] == 1
    target = payload["targets"][0]
    assert set(target) == {
        "strategy_name", "display_name", "description", "scope", "params",
        "default_objective_metric", "metrics", "max_combinations", "max_runs_per_call",
    }
    assert target["metrics"] == {"sharpe_ratio": "夏普比率（无风险利率按 3% 计）"}
    assert target["strategy_name"] == "factor_rotation"


def test_best_params_handler_requires_strategy_name():
    payload = _handle_get_backtest_experiment_best_params(strategy_name="")
    assert payload["supported"] is False
    assert "strategy_name is required" in payload["error"]


def test_best_params_handler_reports_unavailable_without_completed_experiment():
    svc = MagicMock()
    svc.best_params.return_value = None

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_get_backtest_experiment_best_params(strategy_name="factor_rotation")

    svc.best_params.assert_called_once_with("factor_rotation")
    assert payload["supported"] is False
    assert payload["strategy_name"] == "factor_rotation"
    assert "No completed backtest experiment" in payload["info"]


def test_best_params_handler_returns_projected_payload():
    svc = MagicMock()
    svc.best_params.return_value = {
        "strategy_name": "factor_rotation",
        "experiment_id": 15,
        "experiment_name": "滚动窗口 2026Q2",
        "objective_metric": "sharpe_ratio",
        "objective_value": -2.0,
        "params": {"top_n": 10},
    }

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_get_backtest_experiment_best_params(strategy_name="factor_rotation")

    assert payload == {
        "strategy_name": "factor_rotation",
        "supported": True,
        "experiment_id": 15,
        "experiment_name": "滚动窗口 2026Q2",
        "objective_metric": "sharpe_ratio",
        "objective_value": -2.0,
        "params": {"top_n": 10},
    }


def test_list_handler_clamps_limit_and_offset_before_hitting_service():
    svc = MagicMock()
    svc.list_experiments.return_value = {"total": 1, "items": [_experiment_row()]}

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_list_backtest_experiments(
            strategy_name="factor_rotation", status="completed", limit=100000, offset=-5
        )

    svc.list_experiments.assert_called_once_with(
        strategy_name="factor_rotation", status="completed", limit=100, offset=0
    )
    assert payload["total"] == 1
    assert payload["count"] == 1
    assert set(payload["items"][0]) == {
        "id", "name", "strategy_name", "status", "objective_metric", "objective_direction",
        "best_objective_value", "total_runs", "completed_runs", "failed_runs",
        "start_date", "end_date", "created_at", "finished_at",
    }


def test_list_handler_translates_blank_filters_to_none():
    svc = MagicMock()
    svc.list_experiments.return_value = {"total": 0, "items": []}

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_list_backtest_experiments()

    svc.list_experiments.assert_called_once_with(
        strategy_name=None, status=None, limit=20, offset=0
    )
    assert payload == {"total": 0, "count": 0, "items": []}


def test_list_handler_rejects_unknown_status_without_touching_service():
    svc = MagicMock()

    with patch(AGENT_SVC_PATH, return_value=svc):
        payload = _handle_list_backtest_experiments(status="bogus")

    svc.list_experiments.assert_not_called()
    assert "status must be one of" in payload["error"]


def test_experiment_handlers_do_not_leak_raw_exception_text():
    svc = MagicMock()
    svc.supported_targets.side_effect = RuntimeError("db path: /tmp/secret.db")
    svc.best_params.side_effect = RuntimeError("db path: /tmp/secret.db")
    svc.list_experiments.side_effect = RuntimeError("db path: /tmp/secret.db")

    with patch(AGENT_SVC_PATH, return_value=svc):
        assert _handle_list_backtest_experiment_targets() == {
            "error": "Failed to list backtest experiment targets."
        }
        assert _handle_get_backtest_experiment_best_params(strategy_name="factor_rotation") == {
            "error": "Failed to retrieve best experiment parameters."
        }
        assert _handle_list_backtest_experiments() == {
            "error": "Failed to list backtest experiments."
        }


# ============================================================
# MCP 节点工具面
# ============================================================

def test_mcp_node_registers_the_three_experiment_tools():
    from src.nodes.mcp.node import MCPNode

    node = MCPNode(node_id="test-mcp-registry")
    node._register_tools()

    assert set(node._tools) == {
        "get_stock_basic",
        "get_stock_daily",
        "get_financial_indicator",
        "get_news_sentiment",
        "search_similar_reports",
        "list_backtest_experiment_targets",
        "get_backtest_experiment_best_params",
        "list_backtest_experiments",
    }
    schemas = {schema["name"]: schema for schema in node.get_tool_schemas()}
    assert set(schemas) == set(node._tools)
    assert schemas["list_backtest_experiment_targets"]["parameters"]["type"] == "object"


def test_mcp_targets_tool_returns_service_payload_verbatim():
    from src.nodes.mcp.tools import ListBacktestExperimentTargetsTool

    svc = MagicMock()
    svc.supported_targets.return_value = [{"strategy_name": "factor_rotation"}]

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(ListBacktestExperimentTargetsTool())

    assert out.success is True
    assert out.data == [{"strategy_name": "factor_rotation"}]


def test_mcp_best_params_tool_flags_unavailable_without_completed_experiment():
    from src.nodes.mcp.tools import GetBacktestExperimentBestParamsTool

    svc = MagicMock()
    svc.best_params.return_value = None

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(GetBacktestExperimentBestParamsTool(), strategy_name="factor_rotation")

    svc.best_params.assert_called_once_with("factor_rotation")
    assert out.success is True
    assert out.available is False
    assert out.data is None


def test_mcp_best_params_tool_returns_best_combination():
    from src.nodes.mcp.tools import GetBacktestExperimentBestParamsTool

    svc = MagicMock()
    svc.best_params.return_value = {"strategy_name": "factor_rotation", "experiment_id": 15}

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(GetBacktestExperimentBestParamsTool(), strategy_name="factor_rotation")

    assert out.success is True
    assert out.available is True
    assert out.data == {"strategy_name": "factor_rotation", "experiment_id": 15}


def test_mcp_list_tool_clamps_limit_and_reports_total():
    from src.nodes.mcp.tools import ListBacktestExperimentsTool

    svc = MagicMock()
    svc.list_experiments.return_value = {"total": 15, "items": [_experiment_row()]}

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(ListBacktestExperimentsTool(), strategy_name="  ", limit=99999, offset=-1)

    svc.list_experiments.assert_called_once_with(
        strategy_name=None, status=None, limit=100, offset=0
    )
    assert out.success is True
    assert out.total == 15
    assert out.count == 1


def test_mcp_list_tool_rejects_unknown_status_without_touching_service():
    from src.nodes.mcp.tools import ListBacktestExperimentsTool

    svc = MagicMock()

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(ListBacktestExperimentsTool(), status="bogus")

    svc.list_experiments.assert_not_called()
    assert out.success is False
    assert "status 必须是" in out.error_message


def test_mcp_tool_converts_exception_into_failed_result():
    from src.nodes.mcp.tools import ListBacktestExperimentsTool

    svc = MagicMock()
    svc.list_experiments.side_effect = RuntimeError("boom")

    with patch(MCP_SVC_PATH, return_value=svc):
        out = _call(ListBacktestExperimentsTool())

    # 基类 __call__ 负责把异常转成失败结果（成功标志与执行耗时都会被填好）
    assert out.success is False
    assert out.error_message
    assert out.execution_time_ms >= 0
