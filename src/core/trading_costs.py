# -*- coding: utf-8 -*-
"""A 股交易成本常量与撮合口径的单一真源。

背景：同一组费率原先在多个回测 / 模拟执行模块里各写一份字面量，数值口径互相不一致：

- ``src/core/backtest_engine.py``               佣金 0.0003 / 印花税 0.001 / 最低佣金 5.0 / 滑点 0.001
- ``src/nodes/backtest_engine/backtester.py``   同上（重复定义）
- ``src/services/shadow_trading_service.py``    买入 0.0003、卖出 0.0013（实为佣金+印花税，但写死）
- ``src/core/backtest_engine.py`` 组合引擎      单一费率 0.0016（与上述口径不符）
- ``src/core/backtest/engine.py``（vectorbt）   单一 fees=0.001

本模块收敛为唯一真源：需要区分买卖两端的模块引用分项常量，
只能配置单一费率的模块引用 ``ROUND_TRIP_FEE_RATE``。
"""

# ---- A 股费率（默认值，实际以券商/账户为准）----
COMMISSION_RATE = 0.0003      # 佣金：万分之三，买卖双向
STAMP_DUTY_RATE = 0.001       # 印花税：千分之一，仅卖出
MIN_COMMISSION = 5.0          # 单笔最低佣金（元）
DEFAULT_SLIPPAGE = 0.001      # 默认滑点 0.1%
DEFAULT_INITIAL_CASH = 100000.0  # 默认初始资金（亦用于估算最低佣金的资金影响）

# 单笔往返的合计费率（佣金 + 印花税）。
# 供只能配置单一费率、且无法区分买卖两端的引擎（如 vectorbt、事件型组合引擎）使用。
ROUND_TRIP_FEE_RATE = COMMISSION_RATE + STAMP_DUTY_RATE
