# -*- coding: utf-8 -*-
"""
===================================
数据访问层模块初始化
===================================

职责：
1. 导出所有 Repository 类
"""

from src.repositories.alert_repo import AlertRepository
from src.repositories.analysis_repo import AnalysisRepository
from src.repositories.backtest_experiment_repo import BacktestExperimentRepository
from src.repositories.backtest_repo import BacktestRepository
from src.repositories.decision_signal_outcome_repo import DecisionSignalOutcomeRepository
from src.repositories.decision_signal_repo import DecisionSignalRepository
from src.repositories.intelligence_repo import IntelligenceRepository
from src.repositories.locked_stock_repo import LockedStockRepository
from src.repositories.new_stock_repo import NewStockRepository
from src.repositories.portfolio_repo import PortfolioRepository
from src.repositories.stock_category_repo import StockCategoryRepository
from src.repositories.stock_repo import StockRepository

__all__ = [
    "AlertRepository",
    "AnalysisRepository",
    "BacktestExperimentRepository",
    "BacktestRepository",
    "DecisionSignalRepository",
    "DecisionSignalOutcomeRepository",
    "IntelligenceRepository",
    "LockedStockRepository",
    "NewStockRepository",
    "PortfolioRepository",
    "StockCategoryRepository",
    "StockRepository",
]
