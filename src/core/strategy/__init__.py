# -*- coding: utf-8 -*-
"""统一策略契约与注册表（公开入口）。

边界说明：``src/agent/strategies/`` 是 Prompt 级策略（自然语言问股方向），
本包是量化执行级策略（单标的交易计划 + 横截面组合配置），两者职责不重叠。
"""

from src.core.engine_contracts import IStrategyEvaluator
from src.core.strategy.adapters import (
    FactorRotationStrategy,
    GridRepairStrategy,
    IntradayT0Strategy,
)
from src.core.strategy.registry import (
    StrategyParam,
    StrategyRegistry,
    StrategyScope,
    StrategySpec,
    load_builtin_strategies,
)

__all__ = [
    "IStrategyEvaluator",
    "FactorRotationStrategy",
    "GridRepairStrategy",
    "IntradayT0Strategy",
    "StrategyParam",
    "StrategyRegistry",
    "StrategyScope",
    "StrategySpec",
    "load_builtin_strategies",
    "evaluate_strategy",
    "build_strategy_config",
    "describe_strategies",
]


def evaluate_strategy(
    name: str,
    code: str,
    price: float,
    prediction=None,
    **kwargs,
):
    """按名字执行单标的策略（自动确保内置策略已注册）。"""
    load_builtin_strategies()
    return StrategyRegistry.evaluate(name, code, price, prediction, **kwargs)


def build_strategy_config(name: str, envelope: dict) -> dict:
    """按名字构建横截面策略配置（自动确保内置策略已注册）。"""
    load_builtin_strategies()
    return StrategyRegistry.build_config(name, envelope)


def describe_strategies() -> list:
    """列出全部内置策略的可序列化描述。"""
    load_builtin_strategies()
    return StrategyRegistry.describe()
