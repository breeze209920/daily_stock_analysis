# -*- coding: utf-8 -*-
"""
============================================================
本地引擎核心协议与契约定义 (Engine Contracts & Protocols)
============================================================

职责：
1. 定义数据、因子、预测器、策略与研报生成器的标准化抽象协议 (Protocol)。
2. 支持同级并行研发解耦 (Peer Parallelism) 与多级流水线 (Multi-level Pipeline)。
3. 统一系统执行模式 (PURE_LOCAL / LOCAL_FIRST / HYBRID_ENHANCED)。
"""

from enum import Enum
from typing import Any, Dict, Protocol, Tuple, runtime_checkable

import pandas as pd


class EngineExecutionMode(str, Enum):
    """引擎执行模式"""
    PURE_LOCAL = "pure_local"            # 纯本地模式：100% 离线计算与本地规则研报，禁用任何外部 LLM 调用
    LOCAL_FIRST = "local_first"          # 本地优先模式：本地计算为主，LLM 仅作为可选后置文本润色
    HYBRID_ENHANCED = "hybrid_enhanced"  # 混合增强模式：本地量化打分 + LLM 深度解读


@runtime_checkable
class IFactorProvider(Protocol):
    """因子提供者协议（支持因子级并行计算与插件式扩展）。

    除 ``compute`` 外的成员是声明式元数据：会被
    ``src/core/factors/registry.py`` 投影为 FactorSpec，并参与必需字段校验与回溯窗口计算。
    统一因子注册表在注册时用本协议做 isinstance 校验，
    缺失元数据的 Provider 会被直接拒绝，而不是被静默跳过。
    """

    name: str
    category: str  # trend / momentum / volatility / chip / volume
    display_name: str
    description: str
    required_fields: Tuple[str, ...]
    lookback_days: int

    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        """计算因子值并返回特征字典"""
        ...


@runtime_checkable
class IPredictor(Protocol):
    """价格与趋势预测器协议"""
    name: str
    version: str

    def evaluate(self, code: str, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        """评估股票预测方向、得分与支撑压力位"""
        ...


@runtime_checkable
class IStrategyEvaluator(Protocol):
    """交易策略与做T评估器协议"""
    name: str

    def generate_plan(
        self,
        code: str,
        price: float,
        prediction: Dict[str, Any],
        **kwargs: Any
    ) -> Dict[str, Any]:
        """生成具体买卖、网格与做T策略执行计划"""
        ...


@runtime_checkable
class INarrativeGenerator(Protocol):
    """研报生成器协议"""
    def generate_narrative(
        self,
        code: str,
        name: str,
        **kwargs: Any
    ) -> Dict[str, Any]:
        """生成结构化研报与决策仪表盘"""
        ...
