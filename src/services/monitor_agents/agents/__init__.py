# -*- coding: utf-8 -*-
"""10 个盯盘 Agent 单元的实现集合。"""

from src.services.monitor_agents.agents.breadth import BreadthAgent
from src.services.monitor_agents.agents.capital import CapitalAgent
from src.services.monitor_agents.agents.consensus import ConsensusAgent
from src.services.monitor_agents.agents.factor import FactorAgent
from src.services.monitor_agents.agents.kline import KlineAgent
from src.services.monitor_agents.agents.market import MarketAgent
from src.services.monitor_agents.agents.ohlc import OhlcAgent
from src.services.monitor_agents.agents.scenario import ScenarioAgent
from src.services.monitor_agents.agents.sentiment import SentimentAgent
from src.services.monitor_agents.agents.validator import ValidatorAgent

__all__ = [
    "BreadthAgent",
    "CapitalAgent",
    "ConsensusAgent",
    "FactorAgent",
    "KlineAgent",
    "MarketAgent",
    "OhlcAgent",
    "ScenarioAgent",
    "SentimentAgent",
    "ValidatorAgent",
]
