"""
因子选股回测模块

提供完整的因子选股回测功能:
- UniverseManager: 股票池管理
- FactorLibrary: 内置因子库
- FactorEngine: 因子批量计算
- PortfolioBacktester: 组合回测引擎

注意：本包的 ``__init__`` 采用 PEP 562 惰性导出。
只有 ``factor_library``（纯 numpy/pandas 因子定义）是轻量且被统一因子注册表
直接依赖的；``FactorEngine`` / ``PortfolioBacktester`` / ``UniverseManager``
会连带导入 ``mongo_manager``（motor/pymongo 等），因此按需加载。
"""

from .factor_library import FactorCategory, FactorDefinition, FactorLibrary

__all__ = [
    "UniverseManager",
    "UniverseType",
    "ExcludeRule",
    "FactorLibrary",
    "FactorDefinition",
    "FactorCategory",
    "FactorEngine",
    "PortfolioBacktester",
]

_LAZY_EXPORTS = {
    "FactorEngine": "src.nodes.backtest_engine.factor_selection.factor_engine",
    "PortfolioBacktester": "src.nodes.backtest_engine.factor_selection.portfolio_backtest",
    "UniverseManager": "src.nodes.backtest_engine.factor_selection.universe",
    "UniverseType": "src.nodes.backtest_engine.factor_selection.universe",
    "ExcludeRule": "src.nodes.backtest_engine.factor_selection.universe",
}


def __getattr__(name: str):
    # 惰性导入仓库内工具，避免包初始化阶段产生副作用（见 lazy_module_proxy 说明）。
    from src.utils.lazy_module_proxy import resolve_lazy_export

    return resolve_lazy_export(_LAZY_EXPORTS, globals(), __name__, name)


def __dir__():
    from src.utils.lazy_module_proxy import lazy_dir

    return lazy_dir(_LAZY_EXPORTS, globals())
