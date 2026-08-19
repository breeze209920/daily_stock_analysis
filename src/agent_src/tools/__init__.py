"""
工具层

提供 Agent 可调用的工具：
- 数据工具 (data): 股票行情、K线、财务数据
- 搜索工具 (search): Tavily、本地RAG
- 分析工具 (analysis): 技术指标、情感分析
- 复盘工具 (review): 大盘、板块、涨停、龙虎榜、情绪
"""

from .base import BaseTool, ToolResult
from .registry import (
    ToolDefinition,
    ToolParameter,
    ToolRegistry,
    tool,
    tool_registry,
)

__all__ = [
    "ToolParameter",
    "ToolDefinition",
    "ToolRegistry",
    "tool_registry",
    "tool",
    "BaseTool",
    "ToolResult",
]
