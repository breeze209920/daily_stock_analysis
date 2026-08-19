"""
基类定义

所有 Manager、Node、Collector、Task、Generator、Tool 的基类。
"""

from .collector import BaseCollector
from .generator import BaseGenerator
from .manager import BaseManager
from .node import BaseNode, TraceContextFilter, trace_filter
from .scheduled_job import ScheduledJob
from .task import BaseTask
from .tool import BaseTool, ToolResult

__all__ = [
    # Manager
    "BaseManager",
    # Node
    "BaseNode",
    "TraceContextFilter",
    "trace_filter",
    # Scheduled Jobs
    "ScheduledJob",
    "BaseCollector",
    "BaseTask",
    "BaseGenerator",
    # Tool
    "BaseTool",
    "ToolResult",
]
