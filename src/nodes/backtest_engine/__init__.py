"""
量化回测引擎模块

设计理念：数据与逻辑解耦
- 独立节点设计：回测引擎作为独立计算单元，接受"决策矩阵"
- 因子输入标准化：支持技术指标、舆情情绪、财报估值等多因子

核心组件：
- BacktestNode: 回测引擎节点
- FactorData: 标准化因子数据容器
- VectorizedBacktester: 向量化回测引擎
- PerformanceAnalyzer: 绩效评估与回撤系统
- CustomFactorInterface: 自定义因子接口（扩展用）

注意：本包的 ``__init__`` 采用 PEP 562 惰性导出。
``node`` / ``backtester`` 会连带导入 Redis / Mongo 等运行栈，而
``factor_selection.factor_library`` 这类纯计算模块不应为此付出加载代价。
"""

__all__ = [
    # 节点
    "BacktestNode",
    # 因子系统
    "FactorData",
    "CustomFactorInterface",
    # 回测引擎
    "VectorizedBacktester",
    "BacktestConfig",
    "BacktestResult",
    # 绩效分析
    "PerformanceAnalyzer",
    "PerformanceMetrics",
]

_LAZY_EXPORTS = {
    "BacktestNode": "src.nodes.backtest_engine.node",
    "FactorData": "src.nodes.backtest_engine.factors",
    "CustomFactorInterface": "src.nodes.backtest_engine.factors",
    "VectorizedBacktester": "src.nodes.backtest_engine.backtester",
    "BacktestConfig": "src.nodes.backtest_engine.backtester",
    "BacktestResult": "src.nodes.backtest_engine.backtester",
    "PerformanceAnalyzer": "src.nodes.backtest_engine.performance",
    "PerformanceMetrics": "src.nodes.backtest_engine.performance",
}


def __getattr__(name: str):
    module_path = _LAZY_EXPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module_path), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
