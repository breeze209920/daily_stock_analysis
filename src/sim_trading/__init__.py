# -*- coding: utf-8 -*-
"""量化模拟交易模块（独立于 stock_platform 的模拟盘）。

模块边界
    本模块自带资金账户、订单撮合、持仓、绩效与回测，不复用 ``src/stock_platform``
    的多用户/授权/订单代码；只复用底层通用能力：

    - ``data_provider.base.DataFetcherManager``：日线与实时行情；
    - ``src/core/trading_costs.py``：A 股费率真源；
    - ``src/core/price_limit.py`` + ``src/stock_platform/trading_rules.py``：涨跌停/停牌口径；
    - ``src/utils/indicators.py`` + ``src/services/trend_forecast_service.py``：指标与预测。

设计要点
    - 金额精确到分（``Decimal`` / ``Numeric(18, 2)``），不做 float 累加；
    - 流水即事实：账户可用余额不变式为 ``sum(ledger.amount) == cash_available``；
    - 所有查询按 ``account_id`` 归属校验，避免跨用户越权。
"""

from src.sim_trading.constants import (  # noqa: F401
    ORDER_STATUSES,
    ORDER_SOURCES,
    SIM_CURRENCY,
    STRATEGY_STATUSES,
    STRATEGY_TYPES,
)
from src.sim_trading.database import SimTradingDatabase, get_sim_database  # noqa: F401

__all__ = [
    "SimTradingDatabase",
    "get_sim_database",
    "ORDER_STATUSES",
    "ORDER_SOURCES",
    "SIM_CURRENCY",
    "STRATEGY_STATUSES",
    "STRATEGY_TYPES",
]
