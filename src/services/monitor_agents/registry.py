# -*- coding: utf-8 -*-
"""盯盘 Agent 注册表：10 个单元的装配、启停与独立调试入口。"""

from __future__ import annotations

import os
import threading
from typing import Dict, List, Optional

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
from src.services.monitor_agents.base import MonitorAgent

# 执行顺序 = 依赖顺序：7 个特征单元 → 共识 → OHLC 优化 → 校验质量门。
# 前端展示顺序可不同，但必须以本顺序执行，保证上游输出先于下游消费。
AGENT_RUN_ORDER: tuple = (
    "market",
    "capital",
    "sentiment",
    "breadth",
    "factor",
    "scenario",
    "kline",
    "consensus",
    "ohlc",
    "validator",
)

# 单 Agent 调试时需要先执行的上游单元（不含自身）。
AGENT_PREREQUISITES: Dict[str, tuple] = {
    "consensus": ("market", "capital", "sentiment", "breadth", "factor", "scenario", "kline"),
    "ohlc": ("consensus",),
    "validator": ("ohlc",),
}


def _build_agents() -> Dict[str, MonitorAgent]:
    instances = [
        MarketAgent(),
        CapitalAgent(),
        SentimentAgent(),
        BreadthAgent(),
        FactorAgent(),
        ScenarioAgent(),
        KlineAgent(),
        ConsensusAgent(),
        OhlcAgent(),
        ValidatorAgent(),
    ]
    return {agent.key: agent for agent in instances}


class AgentRegistry:
    """线程安全的 Agent 启停注册表。

    启停状态默认内存态：用于大屏调试与灰度，不落库、不改变进程重启后的默认行为。
    部署级默认值由 ``DSA_MONITOR_AGENTS_DISABLED``（逗号分隔 key）控制。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._agents = _build_agents()
        self._enabled: Dict[str, bool] = {
            key: key not in _env_disabled() for key in self._agents
        }

    def get(self, key: str) -> Optional[MonitorAgent]:
        return self._agents.get(key)

    def keys(self) -> List[str]:
        return [key for key in AGENT_RUN_ORDER if key in self._agents]

    def is_enabled(self, key: str) -> bool:
        with self._lock:
            return bool(self._enabled.get(key, False))

    def set_enabled(self, key: str, enabled: bool) -> bool:
        if key not in self._agents:
            raise KeyError(key)
        with self._lock:
            self._enabled[key] = bool(enabled)
            return self._enabled[key]

    def enabled_map(self) -> Dict[str, bool]:
        with self._lock:
            return dict(self._enabled)

    def descriptors(self) -> List[Dict[str, object]]:
        with self._lock:
            enabled = dict(self._enabled)
        result = []
        for order, key in enumerate(self.keys()):
            agent = self._agents[key]
            descriptor = agent.descriptor(enabled=enabled.get(key, False))
            descriptor["run_order"] = order
            descriptor["prerequisites"] = list(AGENT_PREREQUISITES.get(key, ()))
            result.append(descriptor)
        return result


_DISABLED_ENV_KEY = "DSA_MONITOR_AGENTS_DISABLED"


def _env_disabled() -> set:
    raw = os.environ.get(_DISABLED_ENV_KEY, "") or ""
    return {item.strip() for item in raw.split(",") if item.strip()}


REGISTRY = AgentRegistry()
