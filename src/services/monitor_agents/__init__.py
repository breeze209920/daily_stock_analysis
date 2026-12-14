# -*- coding: utf-8 -*-
"""盯盘大屏模块化 Agent 分工处理架构。

10 个独立单元：大盘、资金、情绪、盘面、因子、情景、K线、共识、OHLC、校验。
每个单元只做单一维度，输出统一契约；共识把所有方向性输出汇入 OHLC 优化链路，
校验作为质量门决定最终是否能作为「有效预测」展示。
"""

from src.services.monitor_agents import service  # noqa: F401 - API 层统一通过 service 门面调用
from src.services.monitor_agents.base import (
    AGENT_STATUS_ERROR,
    AGENT_STATUS_INSUFFICIENT,
    AGENT_STATUS_OK,
    AGENT_STATUS_SKIPPED,
    AGENT_STATUS_TIMEOUT,
    AGENT_STATUS_TRIPPED,
    AgentContext,
    AgentOutput,
    MonitorAgent,
)
from src.services.monitor_agents.metrics import METRICS, AgentMetrics
from src.services.monitor_agents.pipeline import MonitorAgentPipeline
from src.services.monitor_agents.policy import SchedulerConfig, load_scheduler_config
from src.services.monitor_agents.registry import AGENT_RUN_ORDER, REGISTRY, AgentRegistry
from src.services.monitor_agents.scheduler import DagScheduler, build_layers

__all__ = [
    "AGENT_RUN_ORDER",
    "AGENT_STATUS_ERROR",
    "AGENT_STATUS_INSUFFICIENT",
    "AGENT_STATUS_OK",
    "AGENT_STATUS_SKIPPED",
    "AGENT_STATUS_TIMEOUT",
    "AGENT_STATUS_TRIPPED",
    "AgentContext",
    "AgentMetrics",
    "AgentOutput",
    "AgentRegistry",
    "DagScheduler",
    "METRICS",
    "MonitorAgent",
    "MonitorAgentPipeline",
    "REGISTRY",
    "SchedulerConfig",
    "build_layers",
    "load_scheduler_config",
    "service",
]
