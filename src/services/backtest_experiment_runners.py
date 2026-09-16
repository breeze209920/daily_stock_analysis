# -*- coding: utf-8 -*-
"""参数扫描执行器：把一组策略参数跑成一组绩效指标。

职责边界（避免与既有模块重复）：

1. **不新增任何回测数学**。执行器只做「参数 → 既有引擎调用 → 指标归一化」三件事。
2. 参数面的声明与校验、以及把参数组装成引擎可消费的配置，统一由
   ``src/core/strategy``（``StrategyRegistry`` / ``build_strategy_config``）负责；
   执行器不重复实现参数校验。
3. 引擎通过工厂懒加载并允许注入替身，使编排逻辑可以在无 Mongo / 无行情数据的
   环境下被测试，而不必 mock 真实风险层。

新增扫描目标的方式：实现一个满足 ``ExperimentRunner`` 协议的类并注册进
``get_runner`` 的 ``_RUNNER_FACTORIES``，同时在 ``src/core/strategy`` 中把该策略
的参数档位声明完整——两处分别负责「怎么跑」与「能调什么」。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Protocol, runtime_checkable

logger = logging.getLogger(__name__)


@runtime_checkable
class ExperimentRunner(Protocol):
    """参数扫描执行器协议。"""

    strategy_name: str
    metrics_documentation: Dict[str, str]

    async def __call__(self, params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        """执行一组参数并返回指标字典（须可 JSON 序列化）。"""
        ...


class FactorRotationRunner:
    """因子轮动选股（``factor_rotation``）的参数扫描执行器。

    复用 ``StrategyRegistry.build_config``（参数档位 + 因子名校验 + 配置组装）与
    ``PortfolioBacktester.run``（既有组合回测引擎），本类不含任何回测逻辑。
    """

    strategy_name = "factor_rotation"

    metrics_documentation: Dict[str, str] = {
        "total_return": "区间总收益率（%）",
        "benchmark_return": "基准区间收益率（%）",
        "excess_return": "相对基准超额收益（%）",
        "annual_return": "年化收益率（%）",
        "max_drawdown": "最大回撤（%），越小越好",
        "sharpe_ratio": "夏普比率（无风险利率按 3% 计）",
        "volatility": "年化波动率（比率，0.15=15%）",
        "win_rate": "正收益交易日占比（%）",
        "trade_days": "回测交易日数",
        "rebalance_count": "调仓成交笔数",
        "selected_union_count": "区间内被选中过的股票去重数量",
    }

    def __init__(self, backtester_factory: Optional[Callable[[], Any]] = None):
        self._backtester_factory = backtester_factory

    def _backtester(self) -> Any:
        if self._backtester_factory is not None:
            return self._backtester_factory()
        from src.nodes.backtest_engine.factor_selection import PortfolioBacktester

        return PortfolioBacktester()

    async def __call__(self, params: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
        from src.core.strategy import build_strategy_config

        for required in ("start_date", "end_date"):
            if not context.get(required):
                raise ValueError(f"factor_rotation 参数扫描缺少回测区间 {required}")

        envelope = {
            "start_date": context["start_date"],
            "end_date": context["end_date"],
            **params,
        }
        # factors 未给出时由 build_config 回落到策略声明的默认因子集
        if context.get("factors"):
            envelope["factors"] = context["factors"]

        config = build_strategy_config(self.strategy_name, envelope)
        result = await self._backtester().run(config)

        metrics = dict(result.get("performance") or {})
        if not metrics:
            raise RuntimeError("组合回测未返回绩效指标（通常为历史行情数据缺失）")

        selection_history = result.get("selection_history") or []
        selected = set()
        for item in selection_history:
            selected.update(item.get("stocks") or [])
        metrics["rebalance_count"] = len(result.get("rebalance_records") or [])
        metrics["selected_union_count"] = len(selected)
        return metrics


_RUNNER_FACTORIES: Dict[str, Callable[[], ExperimentRunner]] = {
    FactorRotationRunner.strategy_name: FactorRotationRunner,
}


def get_runner(strategy_name: str) -> ExperimentRunner:
    """按策略名取扫描执行器；未注册执行器时显式报错而不是静默跳过。"""
    factory = _RUNNER_FACTORIES.get(strategy_name)
    if factory is None:
        raise KeyError(
            f"策略 {strategy_name!r} 尚无参数扫描执行器；已支持：{sorted(_RUNNER_FACTORIES)}"
        )
    return factory()


def supported_strategy_names() -> list:
    """返回已注册扫描执行器的策略名。"""
    return sorted(_RUNNER_FACTORIES)
