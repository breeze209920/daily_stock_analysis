"""
Core: 核心基础设施层

包含:
- settings: 全局配置管理
- managers: 资源管理器 (Manager-Instance 模式)
- base: 基类定义 (BaseTool, BaseCollector)
- protocols: 消息协议定义
"""

from .base import BaseCollector, BaseManager, BaseNode, BaseTool, ToolResult
from .protocols import (
    AgentResponse,
    AgentTask,
    AnalysisResult,
    NodeInfo,
    NodeType,
    SignalType,
    TaskProgress,
    TaskStatus,
    TaskType,
)
from .settings import Settings, settings

__all__ = [
    # 配置
    "settings",
    "Settings",
    # 基类
    "BaseManager",
    "BaseNode",
    "BaseTool",
    "BaseCollector",
    "ToolResult",
    # 协议
    "NodeType",
    "TaskType",
    "TaskStatus",
    "SignalType",
    "NodeInfo",
    "AgentTask",
    "AgentResponse",
    "TaskProgress",
    "AnalysisResult",
]
