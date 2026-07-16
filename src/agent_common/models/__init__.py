"""
MongoDB 全局模型定义
"""

from src.agent_common.models.user import User, UserInDB
from src.agent_common.models.stock import Stock, StockDaily, StockFinancial
from src.agent_common.models.strategy import Strategy, StrategyResult, AnalysisTask

__all__ = [
    "User",
    "UserInDB",
    "Stock",
    "StockDaily",
    "StockFinancial",
    "Strategy",
    "StrategyResult",
    "AnalysisTask",
]
