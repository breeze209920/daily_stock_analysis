# -*- coding: utf-8 -*-
"""模拟交易模块的共享常量。"""

from __future__ import annotations

import os

SIM_CURRENCY = "CNY"

MARKET_CN = "cn"

ORDER_SIDES = frozenset({"buy", "sell"})
ORDER_TYPES = frozenset({"market", "limit"})
ORDER_SOURCES = frozenset({"auto", "manual"})
ORDER_STATUSES = frozenset(
    {"pending", "filled", "partially_filled", "cancelled", "rejected"}
)

POSITION_SIDES = frozenset({"long"})

CASH_EVENT_TYPES = frozenset(
    {"deposit", "withdraw", "buy", "sell", "fee", "adjust"}
)

INTERVENTION_ACTORS = frozenset({"human", "system"})

# 与 strategies.STRATEGY_CATALOG 保持一致（该目录才是唯一事实来源，此处仅作常量列举）
STRATEGY_TYPES = frozenset(
    {"ma_cross", "rsi_reversal", "breakout", "grid", "boll_reversion",
     "momentum_follow", "extreme_reversal"}
)
STRATEGY_STATUSES = frozenset({"stopped", "running"})

# 默认费率回退值（实际以 src/core/trading_costs 为准）。
DEFAULT_FEE_BPS = 3.0

# 人工买入建仓单的「撤销窗口」（秒）：成交后窗口内允许撤销建仓（回滚持仓与资金），
# 超窗拒绝。可用环境变量 SIM_MANUAL_UNDO_WINDOW_SECONDS 覆盖（见 .env.example）。
MANUAL_UNDO_WINDOW_SECONDS = int(os.getenv("SIM_MANUAL_UNDO_WINDOW_SECONDS", "600"))

# 单账户最多同时运行的策略数，避免误配置把行情源打爆。
MAX_RUNNING_STRATEGIES = 20
# 一次自动操盘 tick 最多处理的策略数。
MAX_TICK_STRATEGIES = 50
