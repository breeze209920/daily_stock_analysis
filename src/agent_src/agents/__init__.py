"""
Agent 层

定义各类 Agent，每个 Agent 包含：
- System Prompt（角色定义）
- 可用工具列表
- ReAct 循环逻辑
"""

from .base import AgentConfig, AgentResult, BaseAgent, ToolCall
from .report_writer_agent import ReportWriterAgent
from .review import (
    LimitUpReviewAgent,
    MarketReviewAgent,
    ReviewReportAgent,
    SectorReviewAgent,
    SentimentCycleAgent,
    StockLinkageAgent,
)
from .stock_analyzer_agent import StockAnalyzerAgent

__all__ = [
    "BaseAgent",
    "AgentResult",
    "AgentConfig",
    "ToolCall",
    "StockAnalyzerAgent",
    "ReportWriterAgent",
    # 复盘 Agent
    "MarketReviewAgent",
    "SectorReviewAgent",
    "LimitUpReviewAgent",
    "StockLinkageAgent",
    "SentimentCycleAgent",
    "ReviewReportAgent",
]
