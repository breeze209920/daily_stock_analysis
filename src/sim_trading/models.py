# -*- coding: utf-8 -*-
"""模拟交易模块的 SQLAlchemy 模型。

表名前缀统一为 ``sim_``，与既有 ``sp_``（stock_platform）隔离，互不影响。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base

SimBase = declarative_base()

MONEY = Numeric(18, 2)


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value: Optional[datetime]) -> Optional[str]:
    """把库内的 naive-UTC 时间戳序列化为**带时区**的 ISO 字符串（形如 ``2026-09-26T07:50:58Z``）。

    库中统一存 ``utcnow_naive()``（无时区的 UTC）。若直接 ``isoformat()``，前端
    ``new Date(...)`` 会按浏览器本地时区解析，导致显示时间整体偏移（东八区早 8 小时）。
    这里显式补上 UTC 时区，交给前端按目标时区正确换算。
    """
    if value is None:
        return None
    moment = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class TimestampMixin:
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False
    )


class SimAccount(SimBase, TimestampMixin):
    """模拟资金账户：一条记录代表一份独立的模拟资金与其持仓。"""

    __tablename__ = "sim_accounts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True, default=0)
    name = Column(String(128), nullable=False, default="模拟账户")
    initial_capital = Column(MONEY, nullable=False, default=0)
    cash_available = Column(MONEY, nullable=False, default=0)
    cash_frozen = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)
    # manual: 仅人工下单；auto: 允许自动操盘；hybrid: 自动 + 人工干预
    mode = Column(String(16), nullable=False, default="hybrid")
    status = Column(String(16), nullable=False, default="active", index=True)
    note = Column(String(255), nullable=False, default="")
    # 最近一次 T+1 解冻（把持仓 quantity 转为 available_quantity）的交易日，YYYY-MM-DD
    last_roll_date = Column(String(16), nullable=False, default="")
    # 全自动操盘开关：开启后由后台调度按交易日循环盯盘、自动选股与下单
    auto_enabled = Column(Boolean, nullable=False, default=False, index=True)
    auto_started_at = Column(DateTime)
    auto_last_tick_at = Column(DateTime)
    auto_last_summary = Column(String(255), nullable=False, default="")

    __table_args__ = (Index("ix_sim_accounts_user_status", "user_id", "status"),)


class SimCashLedger(SimBase):
    """资金流水：账户可用余额的唯一事实来源。"""

    __tablename__ = "sim_cash_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    event_type = Column(String(24), nullable=False, index=True)
    amount = Column(MONEY, nullable=False, default=0)
    cash_after = Column(MONEY, nullable=False, default=0)
    frozen_after = Column(MONEY, nullable=False, default=0)
    ref_type = Column(String(24), nullable=False, default="")
    ref_id = Column(Integer)
    note = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class SimPosition(SimBase, TimestampMixin):
    """持仓：A 股 T+1，``available_quantity`` 为当日可卖数量。"""

    __tablename__ = "sim_positions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    symbol = Column(String(32), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    market = Column(String(8), nullable=False, default="cn")
    quantity = Column(Float, nullable=False, default=0.0)
    available_quantity = Column(Float, nullable=False, default=0.0)
    frozen_quantity = Column(Float, nullable=False, default=0.0)
    avg_cost = Column(MONEY, nullable=False, default=0)
    last_price = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)

    __table_args__ = (Index("ix_sim_positions_account_symbol", "account_id", "symbol"),)


class SimOrder(SimBase, TimestampMixin):
    """委托单：自动操盘与人工干预共用同一张表，用 ``source`` 区分。"""

    __tablename__ = "sim_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id = Column(Integer, nullable=False, default=0, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    market = Column(String(8), nullable=False, default="cn")
    side = Column(String(8), nullable=False, index=True)
    order_type = Column(String(8), nullable=False, default="market")
    quantity = Column(Float, nullable=False, default=0.0)
    limit_price = Column(MONEY, nullable=False, default=0)
    reference_price = Column(MONEY, nullable=False, default=0)
    #: 预测单只允许在目标交易日触发；空值表示普通人工/即时委托。
    effective_date = Column(String(10), nullable=False, default="")
    #: 最近一次撮合参考数据的来源（realtime/daily/custom），用于排除日线回填成交。
    reference_source = Column(String(16), nullable=False, default="")
    quantity_filled = Column(Float, nullable=False, default=0.0)
    avg_fill_price = Column(MONEY, nullable=False, default=0)
    fee = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)
    status = Column(String(20), nullable=False, default="pending", index=True)
    source = Column(String(8), nullable=False, default="manual", index=True)
    strategy_id = Column(Integer, index=True)
    reason = Column(String(255), nullable=False, default="")
    error_message = Column(String(255), nullable=False, default="")
    filled_at = Column(DateTime)

    __table_args__ = (
        Index("ix_sim_orders_account_status", "account_id", "status"),
        Index("ix_sim_orders_account_created", "account_id", "created_at"),
    )


class SimTrade(SimBase):
    """成交明细（本模型下委托为一次全成或失败，保留表结构以便后续部分成交）。"""

    __tablename__ = "sim_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    order_id = Column(Integer, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    side = Column(String(8), nullable=False)
    price = Column(MONEY, nullable=False, default=0)
    quantity = Column(Float, nullable=False, default=0.0)
    notional = Column(MONEY, nullable=False, default=0)
    fee = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)
    source = Column(String(8), nullable=False, default="manual", index=True)
    strategy_id = Column(Integer, index=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class SimEquitySnapshot(SimBase):
    """净值快照：自动操盘每根 bar 一次、人工成交一次。"""

    __tablename__ = "sim_equity_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    captured_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    cash = Column(MONEY, nullable=False, default=0)
    market_value = Column(MONEY, nullable=False, default=0)
    equity = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)
    unrealized_pnl = Column(MONEY, nullable=False, default=0)
    initial_capital = Column(MONEY, nullable=False, default=0)


class SimStrategy(SimBase, TimestampMixin):
    """预设量化策略实例（模式一自动操盘的配置载体）。"""

    __tablename__ = "sim_strategies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id = Column(Integer, nullable=False, default=0, index=True)
    name = Column(String(128), nullable=False, default="")
    strategy_type = Column(String(32), nullable=False, index=True)
    symbols_json = Column(Text, nullable=False, default="[]")
    params_json = Column(Text, nullable=False, default="{}")
    status = Column(String(16), nullable=False, default="stopped", index=True)
    auto_trade = Column(Boolean, nullable=False, default=True)
    # 单标的最大仓位占净值比例
    max_position_pct = Column(Float, nullable=False, default=0.2)
    stop_loss_pct = Column(Float, nullable=False, default=0.08)
    take_profit_pct = Column(Float, nullable=False, default=0.2)
    last_run_at = Column(DateTime)
    last_signal = Column(String(64), nullable=False, default="")
    error_message = Column(String(255), nullable=False, default="")


class SimStrategySignal(SimBase):
    """策略每次评估产生的信号，便于「策略执行情况」回溯。"""

    __tablename__ = "sim_strategy_signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(Integer, nullable=False, index=True)
    account_id = Column(Integer, nullable=False, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    action = Column(String(16), nullable=False, default="hold")
    quantity = Column(Float, nullable=False, default=0.0)
    price = Column(MONEY, nullable=False, default=0)
    reason = Column(String(255), nullable=False, default="")
    indicators_json = Column(Text, nullable=False, default="{}")
    executed_order_id = Column(Integer)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class SimAutoLog(SimBase):
    """全自动量化操盘单轮日志：保存从选股到下单、成交与权益的完整决策快照。"""

    __tablename__ = "sim_auto_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer,
        ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(Integer, nullable=False, default=0, index=True)
    strategy_id = Column(Integer, index=True)
    trigger = Column(String(16), nullable=False, default="scheduler", index=True)
    status = Column(String(16), nullable=False, default="completed", index=True)
    started_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    finished_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    duration_ms = Column(Integer, nullable=False, default=0)
    trade_date = Column(String(16), nullable=False, default="", index=True)
    universe_size = Column(Integer, nullable=False, default=0)
    candidate_count = Column(Integer, nullable=False, default=0)
    signal_count = Column(Integer, nullable=False, default=0)
    executed_count = Column(Integer, nullable=False, default=0)
    filled_count = Column(Integer, nullable=False, default=0)
    error_count = Column(Integer, nullable=False, default=0)
    t0_opened = Column(Integer, nullable=False, default=0)
    t0_closed = Column(Integer, nullable=False, default=0)
    summary = Column(Text, nullable=False, default="")
    t0_summary = Column(Text, nullable=False, default="")
    config_json = Column(Text, nullable=False, default="{}")
    candidates_json = Column(Text, nullable=False, default="[]")
    signals_json = Column(Text, nullable=False, default="[]")
    executed_json = Column(Text, nullable=False, default="[]")
    errors_json = Column(Text, nullable=False, default="[]")
    equity_json = Column(Text, nullable=False, default="{}")
    error_message = Column(String(500), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        Index("ix_sim_auto_logs_account_created", "account_id", "created_at"),
        Index("ix_sim_auto_logs_account_status", "account_id", "status"),
    )


class SimIntervention(SimBase):
    """人工干预记录：用于人工与系统自动决策的对比分析。"""

    __tablename__ = "sim_interventions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, nullable=False, index=True)
    strategy_id = Column(Integer, index=True)
    order_id = Column(Integer, index=True)
    actor = Column(String(8), nullable=False, default="human", index=True)
    action = Column(String(32), nullable=False, default="")
    detail_json = Column(Text, nullable=False, default="{}")
    note = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class SimT0Record(SimBase):
    """自动做 T（T+0）操作记录：一次「高抛→低吸」或「低吸→高抛」的完整闭环。

    「对错为实」：结果只按两条腿的真实成交价与费用结算，不做事后修正；
    未闭环的记录在尾盘纪律时间强制平掉，仍无法闭环则标记 ``expired``。
    """

    __tablename__ = "sim_t0_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    symbol = Column(String(32), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    trade_date = Column(String(16), nullable=False, default="", index=True)
    # sell_first=先高抛后低吸；buy_first=先低吸后高抛
    direction = Column(String(12), nullable=False, default="sell_first")
    status = Column(String(12), nullable=False, default="open", index=True)

    open_side = Column(String(8), nullable=False, default="")
    open_price = Column(MONEY, nullable=False, default=0)
    open_quantity = Column(Float, nullable=False, default=0.0)
    open_order_id = Column(Integer)
    open_percentile = Column(Float, nullable=False, default=0.0)
    opened_at = Column(DateTime)

    close_side = Column(String(8), nullable=False, default="")
    close_price = Column(MONEY, nullable=False, default=0)
    close_quantity = Column(Float, nullable=False, default=0.0)
    close_order_id = Column(Integer)
    close_percentile = Column(Float, nullable=False, default=0.0)
    closed_at = Column(DateTime)

    spread_pct = Column(Float, nullable=False, default=0.0)
    fee_total = Column(MONEY, nullable=False, default=0)
    pnl = Column(MONEY, nullable=False, default=0)
    # success=做T盈利；fail=做T亏损；flat=不亏不赚；空=未闭环
    result = Column(String(8), nullable=False, default="")
    note = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(DateTime, default=utcnow_naive, nullable=False)


class SimBacktestRun(SimBase):
    """策略回测运行结果。"""

    __tablename__ = "sim_backtest_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, nullable=False, index=True)
    user_id = Column(Integer, nullable=False, default=0, index=True)
    name = Column(String(128), nullable=False, default="")
    strategy_type = Column(String(32), nullable=False)
    symbols_json = Column(Text, nullable=False, default="[]")
    params_json = Column(Text, nullable=False, default="{}")
    start_date = Column(String(16), nullable=False, default="")
    end_date = Column(String(16), nullable=False, default="")
    initial_capital = Column(MONEY, nullable=False, default=0)
    final_equity = Column(MONEY, nullable=False, default=0)
    metrics_json = Column(Text, nullable=False, default="{}")
    equity_json = Column(Text, nullable=False, default="[]")
    trades_json = Column(Text, nullable=False, default="[]")
    status = Column(String(16), nullable=False, default="done", index=True)
    error_message = Column(String(255), nullable=False, default="")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class SimFollowPlan(SimBase, TimestampMixin):
    """跟随交易计划：系统预设的「低位买入 / 次日抛出」参数 + 用户的跟随状态。

    设计要点
        1. **参数冻结**：``snapshot_json`` 存跟随那一刻服务端重算出来的整份计划参数
           （买入价/数量/卖出价/防守位/逻辑/风险/预测口径/数据时间），此后行情滚动
           只影响新的清单，不改写这份凭证 —— 事后核对的就是「当时到底给了什么」。
        2. **复用既有撮合**：买/卖都是普通限价委托（``source="follow"``），
           与人工、自动操盘共用 ``sim_orders`` / 冻结资金 / 涨跌停与停牌拦截 / T+1。
        3. **次日自动卖出**：买入成交后由调度线程在次一交易日挂出卖单，
           再由既有撮合按价格触发成交（见 ``follow_plans.sweep``）。
    """

    __tablename__ = "sim_follow_plans"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(
        Integer, ForeignKey("sim_accounts.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    user_id = Column(Integer, nullable=False, default=0, index=True)
    symbol = Column(String(32), nullable=False, index=True)
    name = Column(String(64), nullable=False, default="")
    market = Column(String(8), nullable=False, default="cn")
    # following（等待买入成交）/ holding（已买入待次日卖出）/ selling（卖出挂单中）
    # / closed（已完成）/ cancelled（已取消或未成交失效）
    status = Column(String(20), nullable=False, default="following", index=True)
    buy_price = Column(MONEY, nullable=False, default=0)
    buy_quantity = Column(Float, nullable=False, default=0.0)
    sell_price = Column(MONEY, nullable=False, default=0)
    stop_price = Column(MONEY, nullable=False, default=0)
    buy_target_date = Column(String(10), nullable=False, default="")
    sell_target_date = Column(String(10), nullable=False, default="")
    source = Column(String(16), nullable=False, default="")
    snapshot_json = Column(Text, nullable=False, default="{}")
    buy_order_id = Column(Integer)
    sell_order_id = Column(Integer)
    filled_buy_price = Column(MONEY, nullable=False, default=0)
    filled_sell_price = Column(MONEY, nullable=False, default=0)
    realized_pnl = Column(MONEY, nullable=False, default=0)
    closed_at = Column(DateTime)
    note = Column(String(255), nullable=False, default="")

    __table_args__ = (
        UniqueConstraint("account_id", "symbol", "buy_target_date", name="uq_sim_follow_plan"),
        Index("ix_sim_follow_plans_account_status", "account_id", "status"),
    )
