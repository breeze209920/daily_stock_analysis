# -*- coding: utf-8 -*-
"""
===================================
A股自选股智能分析系统 - 存储层
===================================

职责：
1. 管理 SQLite 数据库连接（单例模式）
2. 定义 ORM 数据模型
3. 提供数据存取接口
4. 实现智能更新逻辑（断点续传）
"""

import atexit
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, TypeVar, Union

import pandas as pd
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    and_,
    case,
    create_engine,
    delete,
    desc,
    event,
    func,
    inspect,
    or_,
    select,
    text,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import (
    Session,
    declarative_base,
    defer,
    sessionmaker,
)
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateTable

from src.agent.provider_trace import PROVIDER_TRACE_RETENTION_LIMIT
from src.config import get_config
from src.utils.data_processing import safe_json_loads
from src.utils.sniper_points import extract_sniper_points, parse_sniper_value

logger = logging.getLogger(__name__)
T = TypeVar("T")
CURRENT_SCHEMA_VERSION = "2026-06-05-create-all-baseline"
INTELLIGENCE_ITEM_NULL_SCOPE_VALUE = "__dsa_null_scope__"

# SQLAlchemy ORM 基类
Base = declarative_base()

if TYPE_CHECKING:
    from src.search_service import SearchResponse


def utc_naive_now() -> datetime:
    """Return current UTC time without tzinfo for SQLite DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc_naive_datetime(value: datetime) -> datetime:
    """Normalize aware datetimes to UTC-naive; treat naive values as UTC-naive."""
    if value.tzinfo is not None and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def pool_code_key(stock_code: Any) -> str:
    """公共池代码的**规范化比较键**：去交易所后缀、去空白、转大写。

    为什么需要它：池表的 ``stock_code`` 是"写的人给什么就存什么"，历史回填进来的记录带
    ``.SZ/.SH/.BJ`` 后缀（2026-10-17 线上实测 284 行里 52 行带后缀），而台账、榜单、
    行情一律用裸 6 位代码——两边直接比会漏掉这部分池条目（点开命中不了池子）。
    统一在这里定义，避免读侧、覆盖率口径各写一套规则。
    """
    return str(stock_code or "").strip().upper().split(".")[0]


# === 数据模型定义 ===

class DatabaseSchemaMigration(Base):
    """Applied database schema version marker."""

    __tablename__ = 'schema_migrations'

    version = Column(String(64), primary_key=True)
    description = Column(String(255), nullable=False)
    applied_at = Column(DateTime, default=datetime.now, nullable=False, index=True)


class StockDaily(Base):
    """
    股票日线数据模型
    
    存储每日行情数据和计算的技术指标
    支持多股票、多日期的唯一约束
    """
    __tablename__ = 'stock_daily'

    # 主键
    id = Column(Integer, primary_key=True, autoincrement=True)

    # 股票代码（如 600519, 000001）
    code = Column(String(10), nullable=False, index=True)

    # 交易日期
    date = Column(Date, nullable=False, index=True)

    # OHLC 数据
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    close = Column(Float)

    # 成交数据
    volume = Column(Float)  # 成交量（股）
    amount = Column(Float)  # 成交额（元）
    pct_chg = Column(Float)  # 涨跌幅（%）

    # 技术指标
    ma5 = Column(Float)
    ma10 = Column(Float)
    ma20 = Column(Float)
    volume_ratio = Column(Float)  # 量比

    # 数据来源
    data_source = Column(String(50))  # 记录数据来源（如 AkshareFetcher）

    # 更新时间
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # 唯一约束：同一股票同一日期只能有一条数据
    __table_args__ = (
        UniqueConstraint('code', 'date', name='uix_code_date'),
        Index('ix_code_date', 'code', 'date'),
    )

    def __repr__(self):
        return f"<StockDaily(code={self.code}, date={self.date}, close={self.close})>"

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'code': self.code,
            'date': self.date,
            'open': self.open,
            'high': self.high,
            'low': self.low,
            'close': self.close,
            'volume': self.volume,
            'amount': self.amount,
            'pct_chg': self.pct_chg,
            'ma5': self.ma5,
            'ma10': self.ma10,
            'ma20': self.ma20,
            'volume_ratio': self.volume_ratio,
            'data_source': self.data_source,
        }


class NewsIntel(Base):
    """
    新闻情报数据模型

    存储搜索到的新闻情报条目，用于后续分析与查询
    """
    __tablename__ = 'news_intel'

    id = Column(Integer, primary_key=True, autoincrement=True)

    # 关联用户查询操作
    query_id = Column(String(64), index=True)

    # 股票信息
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))

    # 搜索上下文
    dimension = Column(String(32), index=True)  # latest_news / risk_check / earnings / market_analysis / industry
    query = Column(String(255))
    provider = Column(String(32), index=True)

    # 新闻内容
    title = Column(String(300), nullable=False)
    snippet = Column(Text)
    url = Column(String(1000), nullable=False)
    source = Column(String(100))
    published_date = Column(DateTime, index=True)

    # 入库时间
    fetched_at = Column(DateTime, default=datetime.now, index=True)
    query_source = Column(String(32), index=True)  # bot/web/cli/system
    requester_platform = Column(String(20))
    requester_user_id = Column(String(64))
    requester_user_name = Column(String(64))
    requester_chat_id = Column(String(64))
    requester_message_id = Column(String(64))
    requester_query = Column(String(255))

    __table_args__ = (
        UniqueConstraint('url', name='uix_news_url'),
        Index('ix_news_code_pub', 'code', 'published_date'),
    )

    def __repr__(self) -> str:
        return f"<NewsIntel(code={self.code}, title={self.title[:20]}...)>"


class IntelligenceSource(Base):
    """可配置资讯源。"""

    __tablename__ = 'intelligence_sources'

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True, index=True)
    source_type = Column(String(32), nullable=False, default='rss', index=True)
    url = Column(String(1000), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    scope_type = Column(String(32), nullable=False, default='market', index=True)
    scope_value = Column(String(64), index=True)
    market = Column(String(32), nullable=False, default='cn', index=True)
    description = Column(Text)
    last_status = Column(String(32))
    last_error = Column(Text)
    last_fetched_at = Column(DateTime, index=True)
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    __table_args__ = (
        Index('ix_intel_source_scope', 'scope_type', 'scope_value', 'market'),
    )


class IntelligenceItem(Base):
    """沉淀后的资讯 / 情报条目。"""

    __tablename__ = 'intelligence_items'

    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey('intelligence_sources.id', ondelete='SET NULL'), nullable=True, index=True)
    source_name = Column(String(100), index=True)
    source_type = Column(String(32), nullable=False, default='rss', index=True)
    title = Column(String(300), nullable=False)
    summary = Column(Text)
    url = Column(String(1000), nullable=False, index=True)
    source = Column(String(100))
    published_at = Column(DateTime, index=True)
    fetched_at = Column(DateTime, default=datetime.now, index=True)
    scope_type = Column(String(32), nullable=False, default='market', index=True)
    scope_value = Column(String(64), nullable=False, default=INTELLIGENCE_ITEM_NULL_SCOPE_VALUE, index=True)
    market = Column(String(32), nullable=False, default='cn', index=True)
    raw_payload = Column(Text)

    __table_args__ = (
        UniqueConstraint(
            'source_id',
            'url',
            'scope_type',
            'scope_value',
            'market',
            name='uix_intel_item_source_scope_url',
        ),
        Index('ix_intel_item_scope_time', 'scope_type', 'scope_value', 'market', 'published_at'),
        Index('ix_intel_item_fetch_time', 'fetched_at'),
    )


class FundamentalSnapshot(Base):
    """
    基本面上下文快照（P0 write-only）。

    仅用于写入，主链路不依赖读取该表，便于后续回测/画像扩展。
    """
    __tablename__ = 'fundamental_snapshot'

    id = Column(Integer, primary_key=True, autoincrement=True)
    query_id = Column(String(64), nullable=False, index=True)
    code = Column(String(10), nullable=False, index=True)
    payload = Column(Text, nullable=False)
    source_chain = Column(Text)
    coverage = Column(Text)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_fundamental_snapshot_query_code', 'query_id', 'code'),
        Index('ix_fundamental_snapshot_created', 'created_at'),
    )

    def __repr__(self) -> str:
        return f"<FundamentalSnapshot(query_id={self.query_id}, code={self.code})>"


class ChipDistributionSnapshot(Base):
    """
    筹码分布数据快照。
    用于保存拉取到的筹码数据。
    """
    __tablename__ = 'chip_distribution_snapshot'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(10), nullable=False, index=True)
    profit_ratio = Column(Float)
    avg_cost = Column(Float)
    concentration_90 = Column(Float)
    concentration_70 = Column(Float)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_chip_snapshot_code_created', 'code', 'created_at'),
    )

    def __repr__(self) -> str:
        return f"<ChipDistributionSnapshot(code={self.code}, profit_ratio={self.profit_ratio})>"


class AnalysisHistory(Base):
    """
    分析结果历史记录模型

    保存每次分析结果，支持按 query_id/股票代码检索
    """
    __tablename__ = 'analysis_history'

    id = Column(Integer, primary_key=True, autoincrement=True)

    # 关联查询链路
    query_id = Column(String(64), index=True)

    # 股票信息
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))
    report_type = Column(String(16), index=True)

    # 核心结论
    sentiment_score = Column(Integer)
    operation_advice = Column(String(20))
    trend_prediction = Column(String(50))
    analysis_summary = Column(Text)

    # 详细数据
    raw_result = Column(Text)
    news_content = Column(Text)
    context_snapshot = Column(Text)

    # 狙击点位（用于回测）
    ideal_buy = Column(Float)
    secondary_buy = Column(Float)
    stop_loss = Column(Float)
    take_profit = Column(Float)

    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_analysis_code_time', 'code', 'created_at'),
    )

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'id': self.id,
            'query_id': self.query_id,
            'code': self.code,
            'name': self.name,
            'report_type': self.report_type,
            'sentiment_score': self.sentiment_score,
            'operation_advice': self.operation_advice,
            'trend_prediction': self.trend_prediction,
            'analysis_summary': self.analysis_summary,
            'raw_result': self.raw_result,
            'news_content': self.news_content,
            'context_snapshot': self.context_snapshot,
            'ideal_buy': self.ideal_buy,
            'secondary_buy': self.secondary_buy,
            'stop_loss': self.stop_loss,
            'take_profit': self.take_profit,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class BacktestResult(Base):
    """单条分析记录的回测结果。"""

    __tablename__ = 'backtest_results'

    id = Column(Integer, primary_key=True, autoincrement=True)

    analysis_history_id = Column(
        Integer,
        ForeignKey('analysis_history.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )

    # 冗余字段，便于按股票筛选
    code = Column(String(10), nullable=False, index=True)
    analysis_date = Column(Date, index=True)

    # 回测参数
    eval_window_days = Column(Integer, nullable=False, default=10)
    engine_version = Column(String(16), nullable=False, default='v1')

    # 状态
    eval_status = Column(String(16), nullable=False, default='pending')
    evaluated_at = Column(DateTime, default=datetime.now, index=True)

    # 建议快照（避免未来分析字段变化导致回测不可解释）
    operation_advice = Column(String(20))
    position_recommendation = Column(String(8))  # long/cash

    # 价格与收益
    start_price = Column(Float)
    end_close = Column(Float)
    max_high = Column(Float)
    min_low = Column(Float)
    stock_return_pct = Column(Float)

    # 方向与结果
    direction_expected = Column(String(16))  # up/down/flat/not_down
    direction_correct = Column(Boolean, nullable=True)
    outcome = Column(String(16))  # win/loss/neutral

    # 目标价命中（仅 long 且配置了止盈/止损时有意义）
    stop_loss = Column(Float)
    take_profit = Column(Float)
    hit_stop_loss = Column(Boolean)
    hit_take_profit = Column(Boolean)
    first_hit = Column(String(16))  # take_profit/stop_loss/ambiguous/neither/not_applicable
    first_hit_date = Column(Date)
    first_hit_trading_days = Column(Integer)

    # 模拟执行（long-only）
    simulated_entry_price = Column(Float)
    simulated_exit_price = Column(Float)
    simulated_exit_reason = Column(String(24))  # stop_loss/take_profit/window_end/cash/ambiguous_stop_loss
    simulated_return_pct = Column(Float)

    __table_args__ = (
        UniqueConstraint(
            'analysis_history_id',
            'eval_window_days',
            'engine_version',
            name='uix_backtest_analysis_window_version',
        ),
        Index('ix_backtest_code_date', 'code', 'analysis_date'),
    )


class BacktestSummary(Base):
    """回测汇总指标（按股票或全局）。"""

    __tablename__ = 'backtest_summaries'

    id = Column(Integer, primary_key=True, autoincrement=True)

    scope = Column(String(16), nullable=False, index=True)  # overall/stock
    code = Column(String(16), index=True)

    eval_window_days = Column(Integer, nullable=False, default=10)
    engine_version = Column(String(16), nullable=False, default='v1')
    computed_at = Column(DateTime, default=datetime.now, index=True)

    # 计数
    total_evaluations = Column(Integer, default=0)
    completed_count = Column(Integer, default=0)
    insufficient_count = Column(Integer, default=0)
    long_count = Column(Integer, default=0)
    cash_count = Column(Integer, default=0)

    win_count = Column(Integer, default=0)
    loss_count = Column(Integer, default=0)
    neutral_count = Column(Integer, default=0)

    # 准确率/胜率
    direction_accuracy_pct = Column(Float)
    win_rate_pct = Column(Float)
    neutral_rate_pct = Column(Float)

    # 收益
    avg_stock_return_pct = Column(Float)
    avg_simulated_return_pct = Column(Float)

    # 目标价触发统计（仅 long 且配置止盈/止损时统计）
    stop_loss_trigger_rate = Column(Float)
    take_profit_trigger_rate = Column(Float)
    ambiguous_rate = Column(Float)
    avg_days_to_first_hit = Column(Float)

    # 诊断字段（JSON 字符串）
    advice_breakdown_json = Column(Text)
    diagnostics_json = Column(Text)

    __table_args__ = (
        UniqueConstraint(
            'scope',
            'code',
            'eval_window_days',
            'engine_version',
            name='uix_backtest_summary_scope_code_window_version',
        ),
    )


class BacktestExperiment(Base):
    """策略参数扫描实验（参数网格 + 目标指标）。

    与 ``backtest_results`` 的分工：
    - ``backtest_results`` 记录「单条分析建议的历史对错」，服务汇总报表；
    - ``backtest_experiments`` 记录「同一策略在参数网格下的绩效对照」，服务参数寻优
      与策略级绩效回传（``BacktestService.get_skill_summary``）。
    两者互不写入对方，扫描不会污染生产回测台账。
    """

    __tablename__ = 'backtest_experiments'

    id = Column(Integer, primary_key=True, autoincrement=True)

    name = Column(String(128), nullable=False, index=True)
    strategy_name = Column(String(64), nullable=False, index=True)
    description = Column(Text)
    created_by = Column(String(64))

    # 回测区间：非策略参数，直通策略的 config_builder
    start_date = Column(String(8), nullable=False)
    end_date = Column(String(8), nullable=False)

    # 参数：base 为固定基准，grid 为各维度候选值（JSON 字符串）
    base_params_json = Column(Text, nullable=False, default='{}')
    grid_json = Column(Text, nullable=False, default='{}')
    # 策略级非参数上下文（如因子集），直通扫描执行器，不参与组合展开
    context_json = Column(Text, nullable=False, default='{}')

    # 寻优目标
    objective_metric = Column(String(48), nullable=False, default='sharpe_ratio')
    objective_direction = Column(String(4), nullable=False, default='max')  # max/min

    # pending=未开始 / partial=部分完成可续跑 / running=正在执行 / completed / failed
    status = Column(String(16), nullable=False, default='pending', index=True)
    total_runs = Column(Integer, default=0)
    completed_runs = Column(Integer, default=0)
    failed_runs = Column(Integer, default=0)

    best_run_id = Column(Integer)
    best_objective_value = Column(Float)
    best_params_json = Column(Text)

    error = Column(Text)
    created_at = Column(DateTime, default=datetime.now, index=True)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)

    __table_args__ = (
        Index('ix_backtest_experiment_strategy_created', 'strategy_name', 'created_at'),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'name': self.name,
            'strategy_name': self.strategy_name,
            'description': self.description,
            'created_by': self.created_by,
            'start_date': self.start_date,
            'end_date': self.end_date,
            'base_params': json.loads(self.base_params_json or '{}'),
            'grid': json.loads(self.grid_json or '{}'),
            'context': json.loads(self.context_json or '{}'),
            'objective_metric': self.objective_metric,
            'objective_direction': self.objective_direction,
            'status': self.status,
            'total_runs': self.total_runs or 0,
            'completed_runs': self.completed_runs or 0,
            'failed_runs': self.failed_runs or 0,
            'best_run_id': self.best_run_id,
            'best_objective_value': self.best_objective_value,
            'best_params': json.loads(self.best_params_json) if self.best_params_json else None,
            'error': self.error,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'finished_at': self.finished_at.isoformat() if self.finished_at else None,
        }


class BacktestExperimentRun(Base):
    """实验下的单次参数组合运行（一行 = 一个参数组合）。"""

    __tablename__ = 'backtest_experiment_runs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    experiment_id = Column(
        Integer,
        ForeignKey('backtest_experiments.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )

    run_index = Column(Integer, nullable=False, default=0)
    params_json = Column(Text, nullable=False, default='{}')
    # 参数指纹：同一实验内唯一，保证重复创建/重跑幂等
    params_hash = Column(String(32), nullable=False)

    status = Column(String(16), nullable=False, default='pending')  # pending/running/completed/failed
    metrics_json = Column(Text)
    objective_value = Column(Float)
    error = Column(Text)

    created_at = Column(DateTime, default=datetime.now)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)

    __table_args__ = (
        UniqueConstraint('experiment_id', 'params_hash', name='uix_backtest_experiment_run_params'),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'experiment_id': self.experiment_id,
            'run_index': self.run_index,
            'params': json.loads(self.params_json or '{}'),
            'params_hash': self.params_hash,
            'status': self.status,
            'metrics': json.loads(self.metrics_json) if self.metrics_json else None,
            'objective_value': self.objective_value,
            'error': self.error,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'finished_at': self.finished_at.isoformat() if self.finished_at else None,
        }


class PortfolioAccount(Base):
    """Portfolio account metadata."""

    __tablename__ = 'portfolio_accounts'

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(String(64), index=True)
    name = Column(String(64), nullable=False)
    broker = Column(String(64))
    market = Column(String(8), nullable=False, default='cn', index=True)  # cn/hk/us
    base_currency = Column(String(8), nullable=False, default='CNY')
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index('ix_portfolio_account_owner_active', 'owner_id', 'is_active'),
    )


class PortfolioTrade(Base):
    """Executed trade events used as the source of truth for replay."""

    __tablename__ = 'portfolio_trades'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    trade_uid = Column(String(128))
    symbol = Column(String(16), nullable=False, index=True)
    market = Column(String(8), nullable=False, default='cn')
    currency = Column(String(8), nullable=False, default='CNY')
    trade_date = Column(Date, nullable=False, index=True)
    side = Column(String(8), nullable=False)  # buy/sell
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    fee = Column(Float, default=0.0)
    tax = Column(Float, default=0.0)
    note = Column(String(255))
    dedup_hash = Column(String(64), index=True)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint('account_id', 'trade_uid', name='uix_portfolio_trade_uid'),
        UniqueConstraint('account_id', 'dedup_hash', name='uix_portfolio_trade_dedup_hash'),
        Index('ix_portfolio_trade_account_date', 'account_id', 'trade_date'),
    )


class PortfolioCashLedger(Base):
    """Cash in/out events."""

    __tablename__ = 'portfolio_cash_ledger'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    event_date = Column(Date, nullable=False, index=True)
    direction = Column(String(8), nullable=False)  # in/out
    amount = Column(Float, nullable=False)
    currency = Column(String(8), nullable=False, default='CNY')
    note = Column(String(255))
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_portfolio_cash_account_date', 'account_id', 'event_date'),
    )


class PortfolioCorporateAction(Base):
    """Corporate actions that impact cash or share quantity."""

    __tablename__ = 'portfolio_corporate_actions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    symbol = Column(String(16), nullable=False, index=True)
    market = Column(String(8), nullable=False, default='cn')
    currency = Column(String(8), nullable=False, default='CNY')
    effective_date = Column(Date, nullable=False, index=True)
    action_type = Column(String(24), nullable=False)  # cash_dividend/split_adjustment
    cash_dividend_per_share = Column(Float)
    split_ratio = Column(Float)
    note = Column(String(255))
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_portfolio_ca_account_date', 'account_id', 'effective_date'),
    )


class PortfolioPosition(Base):
    """Latest replayed position snapshot for each symbol in one account."""

    __tablename__ = 'portfolio_positions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    cost_method = Column(String(8), nullable=False, default='fifo')
    symbol = Column(String(16), nullable=False, index=True)
    market = Column(String(8), nullable=False, default='cn')
    currency = Column(String(8), nullable=False, default='CNY')
    quantity = Column(Float, nullable=False, default=0.0)
    avg_cost = Column(Float, nullable=False, default=0.0)
    total_cost = Column(Float, nullable=False, default=0.0)
    last_price = Column(Float, nullable=False, default=0.0)
    market_value_base = Column(Float, nullable=False, default=0.0)
    unrealized_pnl_base = Column(Float, nullable=False, default=0.0)
    valuation_currency = Column(String(8), nullable=False, default='CNY')
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint(
            'account_id',
            'symbol',
            'market',
            'currency',
            'cost_method',
            name='uix_portfolio_position_account_symbol_market_currency',
        ),
    )


class PortfolioPositionLot(Base):
    """Lot-level remaining quantities used by FIFO replay."""

    __tablename__ = 'portfolio_position_lots'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    cost_method = Column(String(8), nullable=False, default='fifo')
    symbol = Column(String(16), nullable=False, index=True)
    market = Column(String(8), nullable=False, default='cn')
    currency = Column(String(8), nullable=False, default='CNY')
    open_date = Column(Date, nullable=False, index=True)
    remaining_quantity = Column(Float, nullable=False, default=0.0)
    unit_cost = Column(Float, nullable=False, default=0.0)
    source_trade_id = Column(Integer, ForeignKey('portfolio_trades.id', ondelete='SET NULL'))
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    __table_args__ = (
        Index('ix_portfolio_lot_account_symbol', 'account_id', 'symbol'),
    )


class PortfolioDailySnapshot(Base):
    """Daily account snapshot generated by read-time replay."""

    __tablename__ = 'portfolio_daily_snapshots'

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey('portfolio_accounts.id', ondelete='CASCADE'), nullable=False, index=True)
    snapshot_date = Column(Date, nullable=False, index=True)
    cost_method = Column(String(8), nullable=False, default='fifo')  # fifo/avg
    base_currency = Column(String(8), nullable=False, default='CNY')
    total_cash = Column(Float, nullable=False, default=0.0)
    total_market_value = Column(Float, nullable=False, default=0.0)
    total_equity = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    fee_total = Column(Float, nullable=False, default=0.0)
    tax_total = Column(Float, nullable=False, default=0.0)
    fx_stale = Column(Boolean, nullable=False, default=False)
    payload = Column(Text)
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint(
            'account_id',
            'snapshot_date',
            'cost_method',
            name='uix_portfolio_snapshot_account_date_method',
        ),
    )


class PortfolioFxRate(Base):
    """Cached FX rates used for cross-currency portfolio conversion."""

    __tablename__ = 'portfolio_fx_rates'

    id = Column(Integer, primary_key=True, autoincrement=True)
    from_currency = Column(String(8), nullable=False, index=True)
    to_currency = Column(String(8), nullable=False, index=True)
    rate_date = Column(Date, nullable=False, index=True)
    rate = Column(Float, nullable=False)
    source = Column(String(32), nullable=False, default='manual')
    is_stale = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint(
            'from_currency',
            'to_currency',
            'rate_date',
            name='uix_portfolio_fx_pair_date',
        ),
    )


class StockWatchlist(Base):
    """用户股票关注列表，支持普通关注与特别关注两个级别。"""

    __tablename__ = 'stock_watchlist'

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(32), nullable=False, unique=True, index=True)
    market = Column(String(8), index=True)
    level = Column(String(16), nullable=False, default='watch', index=True)  # 'watch' | 'special'
    buy_price = Column(Float)          # 用户自定义买入参考价
    n1_info = Column(String(255))      # 特别关注 N1 辅助信息（自由文本）
    n2_info = Column(String(255))      # 特别关注 N2 辅助信息（自由文本）
    note = Column(String(512))
    created_at = Column(DateTime, default=utc_naive_now, index=True)
    updated_at = Column(DateTime, default=utc_naive_now, onupdate=utc_naive_now)


class ConversationMessage(Base):
    """
    Agent 对话历史记录表
    """
    __tablename__ = 'conversation_messages'

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(100), index=True, nullable=False)
    role = Column(String(20), nullable=False)  # user, assistant, system
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.now, index=True)


class ConversationSummary(Base):
    """Rolling summary for visible Agent chat history."""

    __tablename__ = 'conversation_summaries'

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(100), nullable=False, unique=True, index=True)
    summary = Column(Text, nullable=False)
    covered_message_id = Column(Integer, nullable=False, default=0)
    source_message_count = Column(Integer, nullable=False, default=0)
    estimated_tokens = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)


class AgentProviderTurn(Base):
    """Provider protocol trace required for thinking/tool-call roundtrip."""

    __tablename__ = 'agent_provider_turns'

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(100), nullable=False, index=True)
    run_id = Column(String(64), nullable=False, index=True)
    provider = Column(String(64), nullable=False, index=True)
    model = Column(String(160), nullable=False, index=True)
    anchor_user_message_id = Column(Integer, nullable=False, index=True)
    anchor_assistant_message_id = Column(Integer, nullable=False, index=True)
    messages_json = Column(Text, nullable=False)
    contains_reasoning = Column(Boolean, nullable=False, default=False)
    contains_tool_calls = Column(Boolean, nullable=False, default=False)
    contains_thinking_blocks = Column(Boolean, nullable=False, default=False)
    must_roundtrip = Column(Boolean, nullable=False, default=False, index=True)
    estimated_tokens = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_agent_provider_turn_bucket', 'session_id', 'provider', 'model', 'must_roundtrip'),
    )


class LLMUsage(Base):
    """One row per litellm.completion() call — token-usage audit log."""

    __tablename__ = 'llm_usage'

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 'analysis' | 'agent' | 'market_review'
    call_type = Column(String(32), nullable=False, index=True)
    model = Column(String(128), nullable=False)
    stock_code = Column(String(16), nullable=True)
    provider = Column(String(64), nullable=True)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)

    # Sanitized provider usage snapshot; raw prompts, messages, headers, and
    # tokenizer free-text fields are intentionally not persisted here.
    provider_usage_json = Column(Text, nullable=True)
    provider_usage_schema_name = Column(String(64), nullable=True)
    provider_usage_schema_version = Column(String(32), nullable=True)
    provider_usage_observed_at = Column(String(32), nullable=True)

    # Normalized telemetry values are derived from provider usage and may stay
    # NULL when the provider payload is absent or explicitly invalid.
    normalized_prompt_tokens = Column(Integer, nullable=True)
    normalized_completion_tokens = Column(Integer, nullable=True)
    normalized_total_tokens = Column(Integer, nullable=True)
    normalized_cache_read_tokens = Column(Integer, nullable=True)
    normalized_cache_write_tokens = Column(Integer, nullable=True)
    normalized_cache_miss_tokens = Column(Integer, nullable=True)
    normalized_uncached_input_tokens = Column(Integer, nullable=True)
    normalized_cache_eligible_input_tokens = Column(Integer, nullable=True)
    normalized_cache_hit_ratio = Column(Float, nullable=True)
    normalized_cache_write_ratio = Column(Float, nullable=True)
    cache_capability = Column(String(32), nullable=True)
    cache_eligibility = Column(String(32), nullable=True)
    cache_observation = Column(String(32), nullable=True)
    estimated_prefix_tokens = Column(Integer, nullable=True)
    provider_reported_prompt_tokens = Column(Integer, nullable=True)
    provider_reported_cached_tokens = Column(Integer, nullable=True)
    provider_min_cache_tokens = Column(Integer, nullable=True)
    eligibility_confidence = Column(String(32), nullable=True)

    # Kept nullable for schema compatibility; new writes do not store provider
    # or proxy tokenizer free-text values.
    tokenizer_name = Column(String(128), nullable=True)
    tokenizer_version = Column(String(64), nullable=True)

    # HMAC fingerprints let deployments compare message shapes without storing
    # raw prompt/message content.
    messages_hmac = Column(String(64), nullable=True)
    system_message_hmac = Column(String(64), nullable=True)
    user_message_hmac = Column(String(64), nullable=True)
    hmac_key_version = Column(String(64), nullable=True)
    hmac_domain = Column(String(32), nullable=True)
    hash_scope = Column(String(32), nullable=True)

    # P0.5a internal legacy message stability audit. These diagnostics are
    # stored locally only and are not returned by public usage APIs.
    language = Column(String(16), nullable=True)
    market_group = Column(String(16), nullable=True)
    analysis_mode = Column(String(64), nullable=True)
    legacy_prompt_mode = Column(String(32), nullable=True)
    skill_config_hmac = Column(String(64), nullable=True)
    transport = Column(String(64), nullable=True)
    message_count = Column(Integer, nullable=True)
    estimated_total_prompt_tokens = Column(Integer, nullable=True)
    approx_common_prefix_chars = Column(Integer, nullable=True)
    approx_common_prefix_tokens = Column(Integer, nullable=True)
    known_dynamic_marker_positions = Column(Text, nullable=True)
    called_at = Column(DateTime, default=datetime.now, index=True)


_LLM_USAGE_TELEMETRY_COLUMN_SQL: Dict[str, str] = {
    "provider_usage_json": "TEXT",
    "provider": "VARCHAR(64)",
    "provider_usage_schema_name": "VARCHAR(64)",
    "provider_usage_schema_version": "VARCHAR(32)",
    "provider_usage_observed_at": "VARCHAR(32)",
    "normalized_prompt_tokens": "INTEGER",
    "normalized_completion_tokens": "INTEGER",
    "normalized_total_tokens": "INTEGER",
    "normalized_cache_read_tokens": "INTEGER",
    "normalized_cache_write_tokens": "INTEGER",
    "normalized_cache_miss_tokens": "INTEGER",
    "normalized_uncached_input_tokens": "INTEGER",
    "normalized_cache_eligible_input_tokens": "INTEGER",
    "normalized_cache_hit_ratio": "FLOAT",
    "normalized_cache_write_ratio": "FLOAT",
    "cache_capability": "VARCHAR(32)",
    "cache_eligibility": "VARCHAR(32)",
    "cache_observation": "VARCHAR(32)",
    "estimated_prefix_tokens": "INTEGER",
    "provider_reported_prompt_tokens": "INTEGER",
    "provider_reported_cached_tokens": "INTEGER",
    "provider_min_cache_tokens": "INTEGER",
    "eligibility_confidence": "VARCHAR(32)",
    "tokenizer_name": "VARCHAR(128)",
    "tokenizer_version": "VARCHAR(64)",
    "messages_hmac": "VARCHAR(64)",
    "system_message_hmac": "VARCHAR(64)",
    "user_message_hmac": "VARCHAR(64)",
    "hmac_key_version": "VARCHAR(64)",
    "hmac_domain": "VARCHAR(32)",
    "hash_scope": "VARCHAR(32)",
    "language": "VARCHAR(16)",
    "market_group": "VARCHAR(16)",
    "analysis_mode": "VARCHAR(64)",
    "legacy_prompt_mode": "VARCHAR(32)",
    "skill_config_hmac": "VARCHAR(64)",
    "transport": "VARCHAR(64)",
    "message_count": "INTEGER",
    "estimated_total_prompt_tokens": "INTEGER",
    "approx_common_prefix_chars": "INTEGER",
    "approx_common_prefix_tokens": "INTEGER",
    "known_dynamic_marker_positions": "TEXT",
}
_LLM_USAGE_INTEGER_TELEMETRY_COLUMNS = {
    column
    for column, column_type in _LLM_USAGE_TELEMETRY_COLUMN_SQL.items()
    if column_type == "INTEGER"
}
_LLM_USAGE_DROPPED_FREE_TEXT_COLUMNS = {"tokenizer_name", "tokenizer_version"}
_LLM_PROMPT_CACHE_TELEMETRY_DISABLED_ATTR = "prompt_cache_telemetry_disabled"
_LLM_PROMPT_CACHE_TELEMETRY_COLUMNS = {
    "provider_usage_json",
    "provider_usage_schema_name",
    "provider_usage_schema_version",
    "provider_usage_observed_at",
    "normalized_cache_read_tokens",
    "normalized_cache_write_tokens",
    "normalized_cache_miss_tokens",
    "normalized_uncached_input_tokens",
    "normalized_cache_eligible_input_tokens",
    "normalized_cache_hit_ratio",
    "normalized_cache_write_ratio",
    "cache_capability",
    "cache_eligibility",
    "cache_observation",
    "estimated_prefix_tokens",
    "provider_reported_cached_tokens",
    "provider_min_cache_tokens",
    "eligibility_confidence",
}


class AlertRuleRecord(Base):
    """Persisted alert rule managed through the Alert API."""

    __tablename__ = 'alert_rules'

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(64), nullable=False)
    target_scope = Column(String(32), nullable=False, default='single_symbol', index=True)
    target = Column(String(64), nullable=False, index=True)
    alert_type = Column(String(32), nullable=False, index=True)
    parameters = Column(Text, nullable=False, default='{}')
    severity = Column(String(16), nullable=False, default='warning', index=True)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    source = Column(String(16), nullable=False, default='api', index=True)
    cooldown_policy = Column(Text)
    notification_policy = Column(Text)
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    __table_args__ = (
        Index('ix_alert_rule_type_target', 'alert_type', 'target'),
    )


class AlertTriggerRecord(Base):
    """Alert trigger history row.

    P1 exposes read APIs and table shape; runtime writer integration lands in
    later phases.
    """

    __tablename__ = 'alert_triggers'

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(Integer, index=True)
    target = Column(String(64), nullable=False, index=True)
    observed_value = Column(Float)
    threshold = Column(Float)
    reason = Column(Text)
    data_source = Column(String(64))
    data_timestamp = Column(DateTime, index=True)
    triggered_at = Column(DateTime, default=datetime.now, index=True)
    status = Column(String(16), nullable=False, default='triggered', index=True)
    diagnostics = Column(Text)

    __table_args__ = (
        Index('ix_alert_trigger_rule_time', 'rule_id', 'triggered_at'),
    )


class AlertNotificationRecord(Base):
    """Notification attempt row for alert triggers.

    P1 exposes read APIs and table shape; runtime writer integration lands in
    later phases.
    """

    __tablename__ = 'alert_notifications'

    id = Column(Integer, primary_key=True, autoincrement=True)
    trigger_id = Column(Integer, index=True)
    channel = Column(String(32), nullable=False, index=True)
    attempt = Column(Integer, nullable=False, default=1)
    success = Column(Boolean, nullable=False, default=False, index=True)
    error_code = Column(String(64))
    retryable = Column(Boolean, nullable=False, default=False)
    latency_ms = Column(Integer)
    diagnostics = Column(Text)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_alert_notification_trigger_channel', 'trigger_id', 'channel'),
    )


class AlertCooldownRecord(Base):
    """Persisted alert cooldown state for DB-managed alert rules."""

    __tablename__ = 'alert_cooldowns'

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_id = Column(Integer, index=True)
    # Reserved for future non-DB/expanded-scope rules; P4 queries by rule_id.
    rule_key = Column(String(255), index=True)
    target = Column(String(64), nullable=False, index=True)
    severity = Column(String(16), nullable=False, default='warning', index=True)
    last_triggered_at = Column(DateTime, index=True)
    cooldown_until = Column(DateTime, index=True)
    reason = Column(Text)
    state = Column(String(16), nullable=False, default='active', index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint('rule_id', 'target', 'severity', name='uix_alert_cooldown_rule_target_severity'),
    )


class DecisionSignalRecord(Base):
    """Persisted AI decision signal asset for Issue #1390 P1."""

    __tablename__ = 'decision_signals'

    id = Column(Integer, primary_key=True, autoincrement=True)
    stock_code = Column(String(16), nullable=False, index=True)
    stock_name = Column(String(64))
    market = Column(String(8), nullable=False, index=True)
    source_type = Column(String(32), nullable=False, index=True)
    source_agent = Column(String(64))
    source_report_id = Column(Integer, index=True)
    trace_id = Column(String(64), index=True)
    market_phase = Column(String(24), index=True)
    trigger_source = Column(String(64), nullable=False, index=True)
    action = Column(String(16), nullable=False, index=True)
    action_label = Column(String(32))
    confidence = Column(Float)
    score = Column(Integer)
    horizon = Column(String(16), index=True)
    entry_low = Column(Float)
    entry_high = Column(Float)
    stop_loss = Column(Float)
    target_price = Column(Float)
    invalidation = Column(Text)
    watch_conditions = Column(Text)
    reason = Column(Text)
    risk_summary = Column(Text)
    catalyst_summary = Column(Text)
    evidence_json = Column(Text)
    data_quality_summary_json = Column(Text)
    plan_quality = Column(String(16), nullable=False, default='unknown', index=True)
    status = Column(String(16), nullable=False, default='active', index=True)
    expires_at = Column(DateTime, index=True)
    created_at = Column(DateTime, default=utc_naive_now, index=True)
    updated_at = Column(DateTime, default=utc_naive_now, onupdate=utc_naive_now, index=True)
    metadata_json = Column(Text)

    __table_args__ = (
        Index('ix_decision_signal_stock_status_time', 'stock_code', 'status', 'created_at'),
        Index('ix_decision_signal_market_status_time', 'market', 'status', 'created_at'),
        Index(
            'ix_decision_signal_report_type_market_stock_action_horizon_phase',
            'source_report_id',
            'source_type',
            'market',
            'stock_code',
            'action',
            'horizon',
            'market_phase',
        ),
        Index(
            'ix_decision_signal_trace_type_market_stock_action_horizon_phase',
            'trace_id',
            'source_type',
            'market',
            'stock_code',
            'action',
            'horizon',
            'market_phase',
        ),
    )


class DecisionSignalOutcomeRecord(Base):
    """Signal-level forward outcome for Issue #1390 P5."""

    __tablename__ = 'decision_signal_outcomes'

    id = Column(Integer, primary_key=True, autoincrement=True)
    signal_id = Column(Integer, nullable=False, index=True)
    horizon = Column(String(16), nullable=False, index=True)
    engine_version = Column(String(32), nullable=False, index=True)
    eval_status = Column(String(24), nullable=False, default='unable', index=True)
    outcome = Column(String(16), index=True)
    direction_expected = Column(String(16), index=True)
    direction_correct = Column(Boolean)
    unable_reason = Column(String(64), index=True)
    anchor_date = Column(Date, index=True)
    eval_window_days = Column(Integer)
    start_price = Column(Float)
    end_close = Column(Float)
    max_high = Column(Float)
    min_low = Column(Float)
    stock_return_pct = Column(Float)

    action = Column(String(16), index=True)
    market = Column(String(8), index=True)
    market_phase = Column(String(24), index=True)
    source_type = Column(String(32), index=True)
    source_agent = Column(String(64), index=True)
    plan_quality = Column(String(16), index=True)
    data_quality_level = Column(String(24), index=True)
    holding_state = Column(String(16), nullable=False, default='unknown', index=True)

    created_at = Column(DateTime, default=utc_naive_now, index=True)
    updated_at = Column(DateTime, default=utc_naive_now, onupdate=utc_naive_now, index=True)

    __table_args__ = (
        UniqueConstraint('signal_id', 'horizon', 'engine_version', name='uix_decision_signal_outcome_key'),
        Index('ix_decision_signal_outcome_stats_action', 'engine_version', 'action', 'horizon'),
        Index('ix_decision_signal_outcome_stats_market', 'engine_version', 'market', 'horizon'),
    )


class DecisionSignalFeedbackRecord(Base):
    """Latest user feedback for a decision signal."""

    __tablename__ = 'decision_signal_feedback'

    id = Column(Integer, primary_key=True, autoincrement=True)
    signal_id = Column(Integer, nullable=False, unique=True, index=True)
    feedback_value = Column(String(16), nullable=False, index=True)
    reason_code = Column(String(64), index=True)
    note = Column(Text)
    source = Column(String(16), nullable=False, default='api', index=True)
    created_at = Column(DateTime, default=utc_naive_now, index=True)
    updated_at = Column(DateTime, default=utc_naive_now, onupdate=utc_naive_now, index=True)




class IntradayEvalRecord(Base):
    """分钟级预测回放评估台账（每只股票每个交易日每个 horizon 一条）。

    由 intraday_verification_service 在收盘后窗口对分钟级 K 线做 walk-forward
    回放生成：记录方向命中率 / 平均收益 / 评分分桶校准 / 信号类统计，
    用于分钟级预测引擎的持续校准（docs/intraday-quant-standard.md §六）。
    """

    __tablename__ = 'intraday_eval_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    record_date = Column(Date, nullable=False, index=True)
    horizon_bars = Column(Integer, nullable=False, default=5, index=True)
    kline_interval = Column(String(8), nullable=False, default='1m')
    bars = Column(Integer, nullable=False, default=0)          # 回放覆盖K线数
    evaluations = Column(Integer, nullable=False, default=0)   # 评估点数量
    hit_rate = Column(Float, nullable=True)                    # 方向命中率
    avg_return = Column(Float, nullable=True)                  # 平均未来收益(%)
    win_rate = Column(Float, nullable=True)                    # 未来收益>0 占比
    bucket_calibration = Column(Text, nullable=False, default='{}')  # JSON 分桶校准
    signal_stats = Column(Text, nullable=False, default='{}')         # JSON 动作统计
    payload = Column(Text, nullable=False, default='{}')              # JSON 全量明细
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint('code', 'record_date', 'horizon_bars', 'kline_interval',
                         name='uq_intraday_eval_code_date_horizon'),
    )


class IntradayEvalSample(Base):
    """分钟级预测回放逐样本台账（概率校准专用）。

    与 IntradayEvalRecord（聚合）配套：记录每个评估点的
    (score, probability_up, bias, action, future_return, hit)，
    供 isotonic/Platt 概率校准与分桶单调性检验使用。
    (code, record_date, horizon_bars, kline_interval, ts) 唯一。
    """

    __tablename__ = 'intraday_eval_samples'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    record_date = Column(Date, nullable=False, index=True)
    horizon_bars = Column(Integer, nullable=False, default=5, index=True)
    kline_interval = Column(String(8), nullable=False, default='1m')
    ts = Column(Integer, nullable=False, default=0)          # 回放评估点（K线序号）
    score = Column(Float, nullable=False, default=50.0)
    probability_up = Column(Float, nullable=False, default=0.5)
    bias = Column(String(8), nullable=False, default='中性')
    action = Column(String(16), nullable=False, default='hold')
    future_return = Column(Float, nullable=True)             # 未来 horizon 根收益(%)
    hit = Column(Integer, nullable=True)                     # 1=方向命中 0=未中 NULL=中性
    features = Column(Text, nullable=False, default='[]')    # JSON 特征归因列表（模板去参数）
    bar_date = Column(Date, nullable=True)                   # 评估点所在K线的日期（regime 分层校准用）
    regime = Column(String(16), nullable=True)               # 评估日市场 regime（trend_up/range/trend_down）
    regime_score = Column(Float, nullable=True)              # 评估日市场 regime 连续评分（-100~100）
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        UniqueConstraint('code', 'record_date', 'horizon_bars', 'kline_interval', 'ts',
                         name='uq_intraday_eval_sample_ts'),
    )


class IntradayExecutionSignalRecord(Base):
    """分钟级动态预测执行信号台账（Intraday Quant Engine 输出）。

    entry_buy / exit_signal / exit_stop / exit_take_profit / reduce / hold。
    (code, signal_type, trade_date) 唯一键用于同源去重；
    后续回放校验可复用 decision_signal_outcomes 的后验口径（1m/5m horizon）。
    """

    __tablename__ = 'intraday_execution_signals'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    name = Column(String(64))
    market = Column(String(8), nullable=False, default='cn', index=True)
    signal_type = Column(String(24), nullable=False, index=True)
    action = Column(String(16), nullable=False, default='hold', index=True)
    score = Column(Float)
    bias = Column(String(8))
    confidence = Column(Float)
    probability_up = Column(Float)
    current_price = Column(Float)
    entry_low = Column(Float)
    entry_high = Column(Float)
    stop_loss = Column(Float)
    target_price = Column(Float)
    rr_ratio = Column(Float)
    expected_move_pct = Column(Float)
    horizon_bars = Column(Integer, default=5)
    kline_interval = Column(String(8), default='1m')
    pattern = Column(String(32))
    reason = Column(Text)
    features = Column(Text)
    session = Column(String(16), index=True)
    regime = Column(String(16))        # 信号日市场 regime（与台账/报告共用口径）
    regime_score = Column(Float)       # 信号日市场 regime 连续评分（-100~100）
    sentiment_level = Column(String(16))  # 信号日市场情绪分桶（panic/cautious/neutral/optimistic）
    vol_ratio = Column(Float)          # 末根量/前5根均量（量能验证用）
    position_pct = Column(Float)       # 建议仓位比例（%）：入场=建仓比例，减仓=保留比例
    turnover_cross = Column(String(64))  # 换手率×量比交叉场景（四条铁律）
    trade_date = Column(Date, index=True)
    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index('ix_intraday_exec_signal_dedupe', 'code', 'signal_type', 'trade_date'),
    )


class TrackedPrediction(Base):
    """
    AI 预测留存与追踪记录模型
    
    用于保存用户在智能选股中「打勾收藏」的预测记录，
    以便后续验证准确率（Hit Rate）。
    """
    __tablename__ = 'tracked_predictions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))

    # 预测时的状态
    prediction_date = Column(DateTime, nullable=False, default=utc_naive_now)
    prediction_price = Column(Float, nullable=False)
    prediction_score = Column(Float)
    short_term_prediction = Column(String(255))
    mid_term_prediction = Column(String(255))
    reason = Column(Text)
    # 来源标识：选股方向标签（妖股/稳步上涨/T+0/自定义），由筛选留存时写入
    screening_tag = Column(String(20), nullable=True)
    # 结构化预测快照：周期预测、置信度、校准上下文与逐周期验证结果
    payload = Column(Text, default="{}")

    # 验证状态
    is_verified = Column(Boolean, default=False)
    verification_date = Column(DateTime, nullable=True)
    verification_price = Column(Float, nullable=True)
    hit_status = Column(String(20), nullable=True) # 'hit', 'miss', 'pending'
    # ------------------
    # 后期（二次）对账状态
    # ------------------
    secondary_eval_date = Column(DateTime, nullable=True)
    secondary_eval_price = Column(Float, nullable=True)
    secondary_status = Column(String(20), nullable=True) # 'tradable' (可入手), 'abandon' (放弃)

    created_at = Column(DateTime, default=utc_naive_now, index=True)
    updated_at = Column(DateTime, default=utc_naive_now, onupdate=utc_naive_now, index=True)

    def to_dict(self) -> Dict[str, Any]:
        try:
            payload = json.loads(self.payload or "{}")
        except Exception as exc:  # 审计 H3：脏行降级留痕  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.debug("payload JSON 解析失败（降级为空对象）id=%s: %s", self.id, exc)
            payload = {}
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "prediction_date": self.prediction_date.isoformat() if self.prediction_date else None,
            "prediction_price": self.prediction_price,
            "prediction_score": self.prediction_score,
            "short_term_prediction": self.short_term_prediction,
            "mid_term_prediction": self.mid_term_prediction,
            "reason": self.reason,
            "is_verified": self.is_verified,
            "verification_date": self.verification_date.isoformat() if self.verification_date else None,
            "verification_price": self.verification_price,
            "hit_status": self.hit_status,
            "secondary_eval_date": self.secondary_eval_date.isoformat() if self.secondary_eval_date else None,
            "secondary_eval_price": self.secondary_eval_price,
            "secondary_status": self.secondary_status,
            "screening_tag": self.screening_tag,
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": self.created_at.isoformat() if self.created_at else None
        }


class RecommendationRecord(Base):
    """每日推荐-命中台账。

    推荐当日落库（code+record_date 幂等去重），到期后由
    recommendation_ledger.backfill_recommendation_outcomes() 回填实际收益与命中，
    用于验证推荐方向与未来 3/5 个交易日真实走势是否一致（docs/system-evaluation-20260814.md §3.1）。
    """

    __tablename__ = 'recommendation_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    name = Column(String(64))
    record_date = Column(Date, nullable=False, index=True)
    direction = Column(String(8), nullable=False, default='up', index=True)  # up/down
    score = Column(Float)
    price = Column(Float)
    predicted_3d_up_prob = Column(Float)
    predicted_5d_up_prob = Column(Float)
    horizon_days = Column(Integer, default=5, index=True)
    is_top_pick = Column(Boolean, default=False)
    status = Column(String(12), default='pending', index=True)  # pending/hit/miss
    actual_return_3d = Column(Float)
    actual_return_5d = Column(Float)
    hit_3d = Column(Boolean)
    hit_5d = Column(Boolean)
    payload = Column(Text, default='{}')
    created_at = Column(DateTime, default=datetime.now, index=True)
    evaluated_at = Column(DateTime)

    __table_args__ = (
        UniqueConstraint('code', 'record_date', name='uq_recommendation_code_date'),
    )


class LockedStock(Base):
    """
    锁定股票主表 (Locked Stocks)
    用于追踪买入锁定的股票
    """
    __tablename__ = 'locked_stocks'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    name = Column(String(64), nullable=False)
    locked_at = Column(DateTime, nullable=False, default=datetime.now, index=True)
    lock_price = Column(Float, nullable=False)
    buy_price = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    status = Column(String(16), nullable=False, default='active', index=True) # active, unlocked
    priority = Column(String(16), nullable=False, default='N1', index=True)
    total_realized_pnl = Column(Float, nullable=False, default=0.0)
    total_fee = Column(Float, nullable=False, default=0.0)
    buy_fee = Column(Float, nullable=False, default=0.0)
    target_price = Column(Float, nullable=True)
    stop_loss_price = Column(Float, nullable=True)
    value_level = Column(String(32), nullable=True)
    is_today = Column(Boolean, default=False)
    industry = Column(String(32), nullable=True)
    custom_stop_pct = Column(Float, nullable=True)
    custom_take_profit_pct = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index('ix_locked_stocks_code_status', 'code', 'status'),
    )

    def to_dict(self):
        data = {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "locked_at": self.locked_at.isoformat() if self.locked_at else None,
            "lock_price": self.lock_price,
            "buy_price": self.buy_price,
            "volume": self.volume,
            "target_price": self.target_price,
            "stop_loss_price": self.stop_loss_price,
            "custom_stop_pct": self.custom_stop_pct,
            "custom_take_profit_pct": self.custom_take_profit_pct,
            "status": self.status,
            "priority": self.priority,
            "total_realized_pnl": self.total_realized_pnl,
            "total_fee": self.total_fee,
            "buy_fee": self.buy_fee,
            "value_level": self.value_level,
            "is_today": self.is_today,
            "industry": self.industry,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        settlement = getattr(self, 'settlement', None)
        if settlement:
            data["settlement"] = settlement
        return data

class LockedStockTransaction(Base):
    """
    锁定股票 T0 交易流水表
    """
    __tablename__ = 'locked_stock_transactions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    locked_stock_id = Column(Integer, ForeignKey('locked_stocks.id', ondelete='CASCADE'), nullable=False, index=True)
    transaction_type = Column(String(16), nullable=False) # buy, sell
    trade_date = Column(DateTime, nullable=False, default=datetime.now)
    price = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    fee = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    notes = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "locked_stock_id": self.locked_stock_id,
            "transaction_type": self.transaction_type,
            "trade_date": self.trade_date.isoformat() if self.trade_date else None,
            "price": self.price,
            "volume": self.volume,
            "fee": self.fee,
            "realized_pnl": self.realized_pnl,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class LockedStockReconciliation(Base):
    """
    锁定股票每日对账表
    """
    __tablename__ = 'locked_stock_reconciliations'

    id = Column(Integer, primary_key=True, autoincrement=True)
    locked_stock_id = Column(Integer, ForeignKey('locked_stocks.id', ondelete='CASCADE'), nullable=False, index=True)
    record_date = Column(Date, nullable=False, index=True)
    close_price = Column(Float, nullable=False)
    daily_pct_chg = Column(Float, nullable=False)
    cumulative_pct_chg = Column(Float, nullable=False)
    market_value = Column(Float, nullable=False)
    pnl_value = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint('locked_stock_id', 'record_date', name='uix_locked_stock_recon_date'),
    )

    def to_dict(self):
        return {
            "id": self.id,
            "locked_stock_id": self.locked_stock_id,
            "record_date": self.record_date.isoformat() if self.record_date else None,
            "close_price": self.close_price,
            "daily_pct_chg": self.daily_pct_chg,
            "cumulative_pct_chg": self.cumulative_pct_chg,
            "market_value": self.market_value,
            "pnl_value": self.pnl_value,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class LockedStockLog(Base):
    """
    锁定股票审计日志表
    """
    __tablename__ = 'locked_stock_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    locked_stock_id = Column(Integer, ForeignKey('locked_stocks.id', ondelete='CASCADE'), nullable=False, index=True)
    action = Column(String(32), nullable=False) # lock, unlock, auto_reconcile
    details = Column(Text, nullable=True) # JSON string with audit details
    created_at = Column(DateTime, default=datetime.now, index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "locked_stock_id": self.locked_stock_id,
            "action": self.action,
            "details": self.details,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def _review_analysis_to_dict(record: "PreMarketAnalysis") -> Dict[str, Any]:
    payload = safe_json_loads(record.payload, {})
    result = {
        "id": record.id,
        "record_date": record.record_date.isoformat() if record.record_date else None,
        "risk_posture": record.risk_posture,
        "global_score": record.global_score,
        "payload": payload,
        "created_at": record.created_at.isoformat() if record.created_at else None,
    }
    # 顶层展开 payload 明细（前端直接消费顶层字段），payload 键保留向后兼容。
    result.update(payload)
    return result


class PreMarketAnalysis(Base):
    """
    开盘前市场分析表 (Pre-Market Analysis)

    每个交易日开盘前，汇总隔夜美股 / 韩国股市 / 全球主要指数表现，
    并对当日 A 股行业、概念、地域板块的可能涨跌方向给出研判结论。
    record_date 唯一：同一交易日只保留一次分析结果（并发去重）。
    """
    __tablename__ = 'pre_market_analyses'

    id = Column(Integer, primary_key=True, autoincrement=True)
    record_date = Column(Date, nullable=False, unique=True, index=True)
    risk_posture = Column(String(16), nullable=False, default='neutral')  # risk_on / neutral / risk_off
    global_score = Column(Float, nullable=False, default=0.0)
    payload = Column(Text, nullable=False, default='{}')  # JSON：指数/板块/研判明细
    created_at = Column(DateTime, default=datetime.now, index=True)

    def to_dict(self):
        return _review_analysis_to_dict(self)


class MarketReviewAnalysis(Base):
    """
    开盘前综合研判表（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）

    每个交易日开盘前，在 PreMarketAnalysis 基础上补充：
    - 大盘复盘：三大指数技术面（均线 / MACD / RSI / 支撑压力 / 量能）
    - 个股分析预测：代表性个股的短期（1-3 交易日）与中期（1-2 周）走势研判
    record_date 唯一：同一交易日只保留一次综合报告（并发去重）。
    """
    __tablename__ = 'market_review_analyses'

    id = Column(Integer, primary_key=True, autoincrement=True)
    record_date = Column(Date, nullable=False, unique=True, index=True)
    risk_posture = Column(String(16), nullable=False, default='neutral')  # risk_on / neutral / risk_off
    global_score = Column(Float, nullable=False, default=0.0)
    payload = Column(Text, nullable=False, default='{}')  # JSON：综合报告全文
    created_at = Column(DateTime, default=datetime.now, index=True)

    def to_dict(self):
        return _review_analysis_to_dict(self)


class PoolAnalysis(Base):
    """公共池个股分析（**跨用户共享**）：任何账户点开个股都能直接看到报告。

    背景（2026-10-16 用户反馈）：分析历史按用户分库（``DatabaseManager.for_user``），
    别的账户跑过的报告对本用户不可见，点开只能重新提交任务 → 用户看到"正在分析 / 等待"。
    这里把每只票的最新一份报告落在**全局库**（payload 与 ``/api/v1/history/{id}`` 详情同构），
    任何账户点开即渲染，不再等任务。

    写入方：
      ① 任意用户的分析完成后写回（``source='user'``，见 pool_analysis_cache）；
      ② 公共池预热任务按优先级滚动全量跑（``source='warmup'``）。
    """
    __tablename__ = 'pool_analysis'

    id = Column(Integer, primary_key=True, autoincrement=True)
    stock_code = Column(String(32), nullable=False, unique=True, index=True)
    stock_name = Column(String(64), default='')
    generated_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now)
    source = Column(String(16), default='user')          # user=用户分析写回 / warmup=池预热
    model = Column(String(64), default='')
    report_id = Column(Integer, default=0)               # 来源记录（用户库内 id，仅供追溯）
    payload = Column(Text, nullable=False, default='{}')  # JSON：与历史详情同构


class TrendEvalRecord(Base):
    """
    K线信号回放评估台账（每只股票每个交易日一条）

    由 trend_evaluation_service 在收盘后窗口 walk-forward 回放生成：
    - 记录当日可得的全部历史评估指标（分窗口命中率/收益 + 评分分桶校准 +
      子信号拆解），供周汇总台账与数据驱动再校准使用；
    - code + record_date 唯一：同一交易日每只股票只保留一次评估快照。
    """
    __tablename__ = 'trend_eval_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(10), nullable=False, index=True)
    record_date = Column(Date, nullable=False, index=True)
    bars = Column(Integer, nullable=False, default=0)
    evaluations = Column(Integer, nullable=False, default=0)
    hit_rate_1d = Column(Float, nullable=True)   # 代表指标：1日方向命中率
    avg_return_1d = Column(Float, nullable=True)  # 代表指标：1日平均收益
    payload = Column(Text, nullable=False, default='{}')  # JSON：全量指标
    created_at = Column(DateTime, default=datetime.now, index=True)
    __table_args__ = (
        UniqueConstraint('code', 'record_date', name='uq_trend_eval_code_date'),
    )

    def to_dict(self):
        payload = safe_json_loads(self.payload, {})
        result = {
            "id": self.id,
            "code": self.code,
            "record_date": self.record_date.isoformat() if self.record_date else None,
            "bars": self.bars,
            "evaluations": self.evaluations,
            "hit_rate_1d": self.hit_rate_1d,
            "avg_return_1d": self.avg_return_1d,
            "payload": payload,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        result.update(payload)
        return result


class StockPredictionRecord(Base):
    """
    开盘前综合研判个股预测快照与验证台账（每只股票每个交易日一条）

    由 prediction_verification_service 在收盘后窗口生成：
    - 同步 market_review 个股分析预测（短期 1-3 日 / 中期 1-2 周方向），
      用未来真实收盘价验证方向命中，形成「技术×资讯×价值」融合预测的
      独立命中率台账（与 trend_eval_records 的纯技术信号回放互补）；
    - code + record_date 唯一：同一交易日每只股票只保留一次预测快照。
    """
    __tablename__ = 'stock_prediction_records'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(64), nullable=True)
    record_date = Column(Date, nullable=False, index=True)
    close = Column(Float, nullable=True)              # 预测日收盘价
    stop_loss = Column(Float, nullable=True)          # 预测日止损价（验证止损熔断用，可空）
    short_direction = Column(String(8), nullable=True)  # 看多 / 看空 / 震荡
    short_score = Column(Float, nullable=True)
    medium_direction = Column(String(8), nullable=True)
    medium_score = Column(Float, nullable=True)
    verify_horizons = Column(Text, nullable=True)     # JSON：{h: {fwd_return, hit, actual_close}}
    verified_at = Column(DateTime, nullable=True, index=True)  # 验证完成时间
    payload = Column(Text, nullable=False, default='{}')  # JSON：预测快照全量
    created_at = Column(DateTime, default=datetime.now, index=True)
    __table_args__ = (
        UniqueConstraint('code', 'record_date', name='uq_stock_prediction_code_date'),
    )

    def to_dict(self):
        payload = safe_json_loads(self.payload, {})
        verify = safe_json_loads(self.verify_horizons, {})
        result = {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "record_date": self.record_date.isoformat() if self.record_date else None,
            "close": self.close,
            "short_term": {
                "direction": self.short_direction,
                "score": self.short_score,
            },
            "medium_term": {
                "direction": self.medium_direction,
                "score": self.medium_score,
            },
            "verify_horizons": verify,
            "verified_at": self.verified_at.isoformat() if self.verified_at else None,
            "payload": payload,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
        result.update(payload)
        return result



class StrategyParams(Base):
    __tablename__ = 'strategy_params'
    id = Column(Integer, primary_key=True)
    strategy_name = Column(String(50), nullable=False, index=True)
    param_key = Column(String(50), nullable=False)
    param_value = Column(Float, nullable=False)
    description = Column(String(200), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint('strategy_name', 'param_key', name='_strategy_param_uc'),
    )

class StockCategory(Base):
    """
    股票分类体系定义表

    支持科技、农业、建筑、计算机、通信等内置与自定义扩展分类
    """
    __tablename__ = 'stock_categories'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(32), nullable=False, unique=True, index=True)  # 类别唯一英文Key，如 tech, agri, computer, comm
    name = Column(String(64), nullable=False, index=True)               # 类别中文名，如 科技、农业、计算机、通信
    color = Column(String(32), nullable=False, default="#8B5CF6")       # 专属颜色代号 (#8B5CF6, #10B981, #3B82F6 等)
    icon = Column(String(32), nullable=True)                            # 图标标识
    description = Column(String(255), nullable=True)                    # 类别描述
    keywords = Column(Text, nullable=True)                              # 匹配规则关键词列表（JSON字符串）
    priority = Column(Integer, nullable=False, default=10)              # 匹配优先级（越大越优先）
    sort_order = Column(Integer, nullable=False, default=0)             # 展示排序
    is_system = Column(Boolean, nullable=False, default=False)          # 是否系统内置预设
    is_active = Column(Boolean, nullable=False, default=True)           # 是否启用
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        kw_list = []
        if self.keywords:
            try:
                kw_list = json.loads(self.keywords) if isinstance(self.keywords, str) else self.keywords
            except Exception as exc:  # 审计 H3：脏行降级留痕  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.debug("keywords JSON 解析失败（降级为逗号切分）id=%s: %s", self.id, exc)
                kw_list = [k.strip() for k in str(self.keywords).split(",") if k.strip()]
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "color": self.color,
            "icon": self.icon,
            "description": self.description,
            "keywords": kw_list,
            "priority": self.priority,
            "sort_order": self.sort_order,
            "is_system": bool(self.is_system),
            "is_active": bool(self.is_active),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class StockCategoryMapping(Base):
    """
    股票个股类别映射表

    记录每只股票对应的类别标记，支持多维算法自动判定与手动指定覆盖
    """
    __tablename__ = 'stock_category_mappings'

    id = Column(Integer, primary_key=True, autoincrement=True)
    stock_code = Column(String(32), nullable=False, unique=True, index=True)  # 标准股票代码
    category_code = Column(String(32), nullable=False, index=True)            # 关联的分类代码
    stock_name = Column(String(64), nullable=True)                            # 股票名称缓存
    source = Column(String(16), nullable=False, default="auto")                # 分类来源：auto（算法自动判定）/ manual（手动指定锁定）
    confidence = Column(Float, nullable=False, default=1.0)                   # 判定置信度 (0.0 - 1.0)
    reason = Column(String(512), nullable=True)                               # 分类依据/解释
    industry = Column(String(64), nullable=True)                              # 原始所属行业
    business_summary = Column(Text, nullable=True)                            # 主营业务/产品摘要
    concept_tags = Column(Text, nullable=True)                                # 算法匹配的概念/题材标签列表 (JSON字符串)
    custom_tags = Column(Text, nullable=True)                                 # 用户自定义标签列表 (JSON字符串)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)

    def to_dict(self):
        def _parse_json_list(val):
            if not val:
                return []
            try:
                return json.loads(val) if isinstance(val, str) else list(val)
            except Exception as exc:  # 审计 H3：脏行降级留痕  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.debug("JSON 列表解析失败（降级为逗号切分）: %s", exc)
                return [x.strip() for x in str(val).split(",") if x.strip()]

        return {
            "id": self.id,
            "stock_code": self.stock_code,
            "category_code": self.category_code,
            "stock_name": self.stock_name,
            "source": self.source,
            "confidence": round(float(self.confidence), 2) if self.confidence is not None else 1.0,
            "reason": self.reason,
            "industry": self.industry,
            "business_summary": self.business_summary,
            "concept_tags": _parse_json_list(self.concept_tags),
            "custom_tags": _parse_json_list(self.custom_tags),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class NewStockRegistry(Base):
    """新股识别台账：单只新股的上市日多源校验与窗口状态主记录。"""

    __tablename__ = 'new_stock_registry'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, unique=True, index=True)
    name = Column(String(64))
    listing_date = Column(Date)
    first_trading_date = Column(Date)
    regular_start_date = Column(Date)
    window_trading_days = Column(Integer, nullable=False, default=5)
    market = Column(String(8), nullable=False, default='cn')
    verified = Column(Boolean, nullable=False, default=False)
    verified_by = Column(String(16))
    conflict = Column(Boolean, nullable=False, default=False)
    conflict_detail = Column(Text)
    first_bar_date = Column(Date)
    bars_count = Column(Integer)
    ipo_date = Column(Date)
    sources_json = Column(Text)
    review_status = Column(String(16), nullable=False, default='none', index=True)
    review_note = Column(Text)
    reviewed_at = Column(DateTime)
    last_computed_at = Column(DateTime, index=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, index=True)


class NewStockNotice(Base):
    """新股窗口提醒台账：按 (code, notice_type, trading_date) 唯一去重。"""

    __tablename__ = 'new_stock_notices'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    notice_type = Column(String(32), nullable=False, index=True)
    trading_date = Column(Date, nullable=False, index=True)
    title = Column(String(128))
    message = Column(Text)
    severity = Column(String(16), nullable=False, default='warning')
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint('code', 'notice_type', 'trading_date', name='uq_new_stock_notice'),
    )


class NewStockReviewLog(Base):
    """新股人工复核日志：记录上市日纠正的旧值/新值与备注。"""

    __tablename__ = 'new_stock_review_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(16), nullable=False, index=True)
    decision = Column(String(16), nullable=False, index=True)
    previous_listing_date = Column(Date)
    new_listing_date = Column(Date)
    note = Column(Text)
    created_at = Column(DateTime, default=datetime.now)


class NewStockAccuracySnapshot(Base):
    """新股识别准确率日快照：snapshot_date 唯一。"""

    __tablename__ = 'new_stock_accuracy_snapshots'

    id = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_date = Column(Date, nullable=False, unique=True, index=True)
    total = Column(Integer, nullable=False, default=0)
    verified = Column(Integer, nullable=False, default=0)
    conflicts = Column(Integer, nullable=False, default=0)
    unverified = Column(Integer, nullable=False, default=0)
    reviewed = Column(Integer, nullable=False, default=0)
    corrected = Column(Integer, nullable=False, default=0)
    accuracy_pct = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, default=datetime.now)


class UITextOverride(Base):
    """界面文案覆盖值：默认文案仍在代码中，这里只保存后台改写的 override。"""

    __tablename__ = 'ui_text_overrides'

    key = Column(String(255), primary_key=True)
    language = Column(String(16), primary_key=True)
    text = Column(Text, nullable=False)
    updated_at = Column(String(64))
    updated_by = Column(String(128))


class UITextVersion(Base):
    """界面文案覆盖值的全量快照版本记录。"""

    __tablename__ = 'ui_text_versions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    created_at = Column(String(64))
    operator = Column(String(128))
    summary = Column(Text)
    snapshot = Column(Text, nullable=False)


class PromptOverride(Base):
    """LLM prompt / 报告模板覆盖值：默认内容仍在代码 / 模板文件中，这里只保存后台改写的 override。"""

    __tablename__ = 'prompt_overrides'

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_id = Column(String(128), nullable=False, unique=True, index=True)
    content = Column(Text, nullable=False)
    content_hash = Column(String(64))
    updated_at = Column(String(64))
    updated_by = Column(String(128))


class PromptVersion(Base):
    """单个 prompt / 模板覆盖值的版本快照，每个 prompt_id 独立保留最近若干条。"""

    __tablename__ = 'prompt_versions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_id = Column(String(128), nullable=False, index=True)
    content = Column(Text, nullable=False)
    content_hash = Column(String(64))
    created_at = Column(String(64))
    operator = Column(String(128))
    summary = Column(Text)
    action = Column(String(32))


# ============================================================
# 静研堂 (Sanctum) 模块 —— 股民投研静室数据模型
# ============================================================

class SanctumSeat(Base):
    """静研堂座位/工位基础信息（支持禅静区/自习区/研讨舱等类型）。"""

    __tablename__ = 'sanctum_seats'

    id = Column(Integer, primary_key=True, autoincrement=True)
    seat_code = Column(String(32), nullable=False, unique=True, index=True)
    zone = Column(String(32), nullable=False)                        # zen 禅静区 / study 自习区 / booth 研讨舱 / lounge 缓冲
    capacity = Column(Integer, nullable=False, default=1)          # 研讨舱可容纳人数
    amenities = Column(Text)                                        # JSON: 显示器、白板、投屏等
    status = Column(String(16), nullable=False, default='active')  # active / disabled
    hourly_rate = Column(Float, default=0.0)
    description = Column(Text)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index('ix_sanctum_seats_zone_status', 'zone', 'status'),
    )


class SanctumReservation(Base):
    """静研堂座位预约记录。"""

    __tablename__ = 'sanctum_reservations'

    id = Column(Integer, primary_key=True, autoincrement=True)
    seat_id = Column(Integer, ForeignKey('sanctum_seats.id', ondelete='CASCADE'), nullable=False)
    seat_code = Column(String(32), nullable=False, index=True)
    user_id = Column(String(64), nullable=False)
    user_name = Column(String(128))
    start_time = Column(DateTime, nullable=False, index=True)
    end_time = Column(DateTime, nullable=False, index=True)
    status = Column(String(16), nullable=False, default='reserved')  # reserved / checked_in / cancelled / completed
    check_in_at = Column(DateTime)
    check_out_at = Column(DateTime)
    total_amount = Column(Float, default=0.0)
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index('ix_sanctum_reservations_user', 'user_id', 'start_time'),
        Index('ix_sanctum_reservations_seat_time', 'seat_id', 'start_time', 'status'),
    )


class SanctumUserWorkspace(Base):
    """用户投研工作台：自选股/观察池/标签（与系统个股表松耦合）。"""

    __tablename__ = 'sanctum_user_workspace'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, index=True)
    group_name = Column(String(64), nullable=False, default='默认池', index=True)
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))
    market = Column(String(10))
    tags = Column(String(255))                                       # 逗号分隔标签：等待买点、风险高、跟踪观察
    priority = Column(Integer, default=0)
    notes = Column(Text)                                             # 个人备注（买入逻辑、风险点、推演记录）
    source = Column(String(32), default='sanctum')                   # sanctum / import / system（来自系统 watchlist）
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint('user_id', 'group_name', 'code', name='uix_sanctum_workspace_user_group_code'),
    )


class SanctumHolding(Base):
    """用户持仓（仅用户侧管理，服务器不存盈亏成本明文——按合规要求只存引用和标签）。
    实际持仓明细应由用户在客户端本地管理，此处仅做"持仓存在性 + 个股关联"的索引。"""

    __tablename__ = 'sanctum_holdings'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, index=True)
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))
    market = Column(String(10))
    notes = Column(Text)                                             # 买入逻辑、风险点、推演
    tags = Column(String(255))
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint('user_id', 'code', name='uix_sanctum_holdings_user_code'),
    )


class SanctumStockNote(Base):
    """个股档案/研报笔记（粘贴财报摘要、K线截图描述、基本面要点）。"""

    __tablename__ = 'sanctum_stock_notes'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False)
    code = Column(String(10), nullable=False, index=True)
    name = Column(String(50))
    title = Column(String(200), nullable=False)
    category = Column(String(32), default='研报摘要')                # 研报摘要 / 财报阅读 / K线推演 / 基本面 / 其他
    content = Column(Text, nullable=False)
    image_refs = Column(Text)                                        # JSON：[{caption, url}]
    tags = Column(String(255))
    created_at = Column(DateTime, default=datetime.now, index=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index('ix_sanctum_stock_notes_user_code', 'user_id', 'code'),
        Index('ix_sanctum_stock_notes_created', 'user_id', 'created_at'),
    )


class SanctumReviewLog(Base):
    """复盘日志：每日交易心态记录、盘面观察、情绪管理。"""

    __tablename__ = 'sanctum_review_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, index=True)
    log_date = Column(Date, nullable=False, index=True)
    mood = Column(String(16))                                        # calm / anxious / confident / hesitant ...
    market_observation = Column(Text)                                # 盘面观察
    trades_summary = Column(Text)                                     # 交易心态/执行总结
    lessons = Column(Text)                                           # 教训与改进
    gratitude = Column(Text)                                         # 禅静风格：今日感恩/觉察
    stocks_focused = Column(Text)                                     # JSON: [code, ...]
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint('user_id', 'log_date', name='uix_sanctum_review_user_date'),
    )


class SanctumOnlinePresence(Base):
    """在线用户心跳记录（用于展示"系统中谁在线"）。"""

    __tablename__ = 'sanctum_online_presence'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), nullable=False, unique=True, index=True)
    user_name = Column(String(128))
    avatar = Column(String(255))
    zone = Column(String(32))                                        # 当前所在区域：zen / study / booth / online
    allow_contact = Column(Boolean, nullable=False, default=True)    # 是否接受他人沟通请求
    status_message = Column(String(255))                              # "正在盯盘600519" / "研报阅读中" / ...
    last_heartbeat = Column(DateTime, default=datetime.now, index=True)
    joined_at = Column(DateTime, default=datetime.now)


class SanctumMessage(Base):
    """静研堂站内消息（个人沟通 + 研讨舱临时会话）。"""

    __tablename__ = 'sanctum_messages'

    id = Column(Integer, primary_key=True, autoincrement=True)
    sender_id = Column(String(64), nullable=False, index=True)
    sender_name = Column(String(128))
    receiver_id = Column(String(64), nullable=False)
    session_id = Column(String(64))                                  # 私聊双方哈希 或 研讨舱会话ID
    content = Column(Text, nullable=False)
    msg_type = Column(String(16), nullable=False, default='text')    # text / invite / system
    seat_booth_code = Column(String(32))                             # 若在研讨舱会话内
    risk_check = Column(String(16), default='pass')                   # pass / warned / blocked（风控关键词标记）
    created_at = Column(DateTime, default=datetime.now, index=True)
    is_read = Column(Boolean, default=False)

    __table_args__ = (
        Index('ix_sanctum_messages_session', 'session_id', 'created_at'),
        Index('ix_sanctum_messages_receiver_unread', 'receiver_id', 'is_read'),
    )


class SanctumComplianceLog(Base):
    """风控合规日志：消息审核、研讨舱巡查、违规行为记录。"""

    __tablename__ = 'sanctum_compliance_logs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(64), index=True)
    actor_id = Column(String(64), index=True)                         # 操作人（本人 / 系统 / 管理员）
    action = Column(String(32), nullable=False, index=True)          # message_flagged / booth_warning / membership_revoked ...
    target = Column(String(128))                                      # seat_code / session_id / user_id
    reason = Column(Text)
    evidence = Column(Text)                                           # JSON
    created_at = Column(DateTime, default=datetime.now, index=True)


class _DatabaseManagerMeta(type):
    """Serialize DatabaseManager construction across __new__ and __init__."""

    def __call__(cls, *args, **kwargs):
        with cls._init_lock:
            return super().__call__(*args, **kwargs)


class DatabaseManager(metaclass=_DatabaseManagerMeta):
    """
    数据库管理器 - 单例模式
    
    职责：
    1. 管理数据库连接池
    2. 提供 Session 上下文管理
    3. 封装数据存取操作
    """

    _instance: Optional['DatabaseManager'] = None
    _user_instances: "OrderedDict[int, DatabaseManager]" = OrderedDict()
    _init_lock = threading.RLock()
    _initialized: bool = False

    def __new__(cls, *args, **kwargs):
        """单例模式实现"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, db_url: Optional[str] = None):
        """
        初始化数据库管理器
        
        Args:
            db_url: 数据库连接 URL（可选，默认从配置读取）
        """
        if getattr(self, '_initialized', False):
            return

        self._initialize_database(db_url)

    def _initialize_database(
        self,
        db_url: Optional[str] = None,
        *,
        provided_db_url: Optional[bool] = None,
        reset_singleton_on_error: bool = True,
    ) -> None:
        """Initialize one manager instance against an explicit or default URL."""
        if provided_db_url is None:
            provided_db_url = db_url is not None
        created_engine = None

        try:
            config = get_config()
            if db_url is None:
                db_url = config.get_db_url()

            self._db_url = db_url
            self._sqlite_wal_enabled = config.sqlite_wal_enabled
            self._sqlite_busy_timeout_ms = config.sqlite_busy_timeout_ms
            self._sqlite_write_retry_max = config.sqlite_write_retry_max
            self._sqlite_write_retry_base_delay = config.sqlite_write_retry_base_delay

            engine_kwargs = {
                "echo": False,
                "pool_pre_ping": True,
            }
            if str(db_url).startswith("sqlite:") and self._sqlite_busy_timeout_ms > 0:
                engine_kwargs["connect_args"] = {
                    "timeout": self._sqlite_busy_timeout_ms / 1000,
                }
            if str(db_url).startswith("sqlite:"):
                engine_kwargs["poolclass"] = StaticPool if ":memory:" in str(db_url) else NullPool

            # 创建数据库引擎
            created_engine = create_engine(
                db_url,
                **engine_kwargs,
            )
            self._engine = created_engine
            self._is_sqlite_engine = self._engine.url.get_backend_name() == 'sqlite'
            self._sqlite_file_db = self._is_sqlite_engine and self._is_file_sqlite_database()
            self._install_sqlite_pragma_handler()

            # 创建 Session 工厂
            self._SessionLocal = sessionmaker(
                bind=self._engine,
                autocommit=False,
                autoflush=False,
            )

            # 创建所有表
            Base.metadata.create_all(self._engine)
            self._ensure_llm_usage_telemetry_columns()
            self._ensure_intelligence_item_scope_values()
            self._ensure_schema_migration_record()
            self._ensure_intelligence_items_unique_index()
            self._ensure_tracked_prediction_columns()
            self._ensure_locked_stock_buy_fee()
            self._ensure_locked_stock_extra_columns()
            self._ensure_intraday_execution_signal_columns()
            self._ensure_backtest_experiment_columns()
            self._ensure_stock_category_mapping_columns()
            self._ensure_default_stock_categories()
            self._ensure_new_stock_columns()
            self._ensure_backtest_results_cascade_fk()
            self._ensure_declared_fk_ondelete()

            self._initialized = True
            logger.info(f"数据库初始化完成: {db_url}")

            # 异步清理过期数据，生命周期内仅启动一次避免并发锁竞争
            disable_startup_cleanup = os.getenv(
                "DSA_DISABLE_STARTUP_CLEANUP", ""
            ).strip().lower() in {"1", "true", "yes", "on"}
            if (
                not provided_db_url
                and not disable_startup_cleanup
                and not getattr(DatabaseManager, "_cleanup_started", False)
            ):
                DatabaseManager._cleanup_started = True
                import threading as _threading
                _threading.Thread(target=self.cleanup_old_data, daemon=True, name="db_cleanup_thread").start()

            # 注册退出钩子，确保程序退出时关闭数据库连接
            atexit.register(DatabaseManager._cleanup_engine, self._engine)
        except Exception:
            self._initialized = False
            try:
                if created_engine is not None:
                    created_engine.dispose()
            except Exception as cleanup_exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.warning("数据库初始化失败后的引擎清理也失败: %s", cleanup_exc)
            self._engine = None
            self._SessionLocal = None
            if reset_singleton_on_error and self is self.__class__._instance:
                self.__class__._instance = None
            raise

    def _ensure_schema_migration_record(self) -> None:
        session = self._SessionLocal()
        values = {
            "version": CURRENT_SCHEMA_VERSION,
            "description": "Baseline schema created through SQLAlchemy metadata.create_all",
        }
        try:
            if self._is_sqlite_engine:
                statement = sqlite_insert(DatabaseSchemaMigration).values(**values)
                statement = statement.on_conflict_do_nothing(index_elements=["version"])
                session.execute(statement)
            else:
                session.execute(DatabaseSchemaMigration.__table__.insert().values(**values))
            session.commit()
        except IntegrityError:
            session.rollback()
            with self._SessionLocal() as verify_session:
                existing = verify_session.get(DatabaseSchemaMigration, CURRENT_SCHEMA_VERSION)
            if existing is None:
                raise
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _ensure_intelligence_items_unique_index(self) -> None:
        if not self._is_sqlite_engine:
            return

        if not inspect(self._engine).has_table("intelligence_items"):
            return

        try:
            unique_indexes = self._list_sqlite_unique_indexes("intelligence_items")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Intelligence items] failed to inspect unique indexes; "
                "skip migration/repair: %s",
                exc,
            )
            return

        target_columns = ("source_id", "url", "scope_type", "scope_value", "market")
        has_target_index = any(tuple(cols) == target_columns for cols in unique_indexes)
        has_legacy_url_unique = any(tuple(cols) == ("url",) for cols in unique_indexes)

        if has_target_index:
            return
        if unique_indexes and not has_legacy_url_unique:
            # Table has other unique index shapes; avoid aggressive changes and add
            # the expected scoped uniqueness directly.
            self._ensure_intelligence_items_scoped_unique_index_once()
            return

        self._rebuild_intelligence_items_table()

    def _rebuild_intelligence_items_table(self) -> None:
        temporary_table = f"intelligence_items_recreate_tmp_{int(time.time() * 1_000_000_000)}"
        columns = [column.name for column in IntelligenceItem.__table__.columns]
        select_clause = ", ".join(f'"{column}"' for column in columns)
        scoped_index_columns = ", ".join(["source_id", "url", "scope_type", "scope_value", "market"])
        scoped_index_name = "uix_intel_item_scope"

        tmp_metadata = MetaData()
        tmp_table = Table(
            temporary_table,
            tmp_metadata,
            *(column.copy() for column in IntelligenceItem.__table__.columns),
        )
        logger.info("Rebuilding intelligence_items table to align composite uniqueness constraints.")
        with self._engine.begin() as connection:
            connection.execute(text(f'DROP TABLE IF EXISTS "{temporary_table}"'))
            tmp_table.create(connection)
            connection.execute(
                text(
                    f"INSERT INTO \"{temporary_table}\" ({select_clause}) "
                    f"SELECT {select_clause} FROM intelligence_items"
                )
            )
            connection.execute(text('DROP TABLE "intelligence_items"'))
            connection.execute(
                text(f'ALTER TABLE "{temporary_table}" RENAME TO intelligence_items')
            )
            connection.execute(
                text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {scoped_index_name} ON "
                    f"intelligence_items ({scoped_index_columns})"
                )
            )

    def _ensure_intelligence_items_scoped_unique_index_once(self) -> None:
        target_index_name = "uix_intel_item_scope"
        with self._engine.begin() as connection:
            rows = connection.execute(
                text("PRAGMA index_list(intelligence_items)")
            ).fetchall()
            for row in rows:
                if row[1] == target_index_name:
                    return
            index_columns = ", ".join(["source_id", "url", "scope_type", "scope_value", "market"])
            connection.execute(
                text(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {target_index_name} ON "
                    f"intelligence_items ({index_columns})"
                )
            )

    def _list_sqlite_unique_indexes(self, table_name: str):
        with self._engine.connect() as connection:
            rows = connection.execute(
                text(f"PRAGMA index_list({table_name})")
            ).fetchall()
            unique_indexes = []
            for row in rows:
                # row: (seq, name, unique, origin, partial)
                if int(row[2]) != 1:
                    continue
                index_name = row[1]
                index_columns = []
                for index_info in connection.execute(
                    text(f"PRAGMA index_xinfo({index_name})")
                ).fetchall():
                    # index_xinfo: (seqno, cid, name, desc, coll, key, ... )
                    column_name = index_info[2]
                    if column_name is None:
                        continue
                    index_columns.append(column_name)
                unique_indexes.append(index_columns)
            return unique_indexes

    def _ensure_llm_usage_telemetry_columns(self) -> None:
        """Add nullable P0a usage telemetry columns to existing SQLite DBs."""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(LLMUsage.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[LLM usage] failed to inspect telemetry columns; "
                "skipping best-effort SQLite telemetry column backfill: %s",
                exc,
            )
            return

        max_retries = self._sqlite_write_retry_max
        for column, column_type in _LLM_USAGE_TELEMETRY_COLUMN_SQL.items():
            if column in existing:
                continue
            for attempt in range(max_retries + 1):
                try:
                    with self._engine.begin() as connection:
                        connection.exec_driver_sql(
                            f"ALTER TABLE {LLMUsage.__tablename__} "
                            f"ADD COLUMN {column} {column_type}"
                        )
                    existing.add(column)
                    break
                except OperationalError as exc:
                    if self._is_sqlite_duplicate_column_error(exc, column):
                        existing.add(column)
                        break
                    if self._is_sqlite_locked_error(exc) and attempt < max_retries:
                        delay = self._sqlite_write_retry_base_delay * (2 ** attempt)
                        logger.warning(
                            "[LLM usage] SQLite telemetry column backfill locked, "
                            "retrying: %s (%s/%s, %.2fs)",
                            column,
                            attempt + 1,
                            max_retries,
                            delay,
                        )
                        if delay > 0:
                            time.sleep(delay)
                        continue
                    raise

    def _ensure_tracked_prediction_columns(self) -> None:
        """为既有 SQLite 库幂等补加 tracked_predictions 的新列。"""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(TrackedPrediction.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Tracked predictions] failed to inspect columns; skipping columns backfill: %s",
                exc,
            )
            return
            
        columns_to_add = []
        if "screening_tag" not in existing:
            columns_to_add.append("ADD COLUMN screening_tag VARCHAR(20)")
        if "secondary_eval_date" not in existing:
            columns_to_add.append("ADD COLUMN secondary_eval_date DATETIME")
        if "secondary_eval_price" not in existing:
            columns_to_add.append("ADD COLUMN secondary_eval_price FLOAT")
        if "secondary_status" not in existing:
            columns_to_add.append("ADD COLUMN secondary_status VARCHAR(20)")
        if "payload" not in existing:
            columns_to_add.append("ADD COLUMN payload TEXT DEFAULT '{}'")
            
        if not columns_to_add:
            return
            
        for col_def in columns_to_add:
            try:
                with self._engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {TrackedPrediction.__tablename__} {col_def}"
                    )
                logger.info(f"[Tracked predictions] {col_def}")
            except OperationalError as exc:
                if "duplicate column name" in str(exc).lower():
                    continue
                raise

    def _ensure_locked_stock_buy_fee(self) -> None:
        """为既有 SQLite 库幂等补加 locked_stocks.buy_fee 列。"""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(LockedStock.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Locked stocks] failed to inspect columns; skipping buy_fee backfill: %s",
                exc,
            )
            return
        if "buy_fee" in existing:
            return
        try:
            with self._engine.begin() as connection:
                connection.exec_driver_sql(
                    f"ALTER TABLE {LockedStock.__tablename__} "
                    "ADD COLUMN buy_fee FLOAT NOT NULL DEFAULT 0.0"
                )
            logger.info("[Locked stocks] added buy_fee column")
        except OperationalError as exc:
            if self._is_sqlite_duplicate_column_error(exc, "buy_fee"):
                return
            raise

    def _ensure_locked_stock_extra_columns(self) -> None:
        """为既有 SQLite 库幂等补加 locked_stocks 扩展列（value_level/is_today/industry/盈亏与费用）。"""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(LockedStock.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Locked stocks] failed to inspect columns; skipping extra columns backfill: %s",
                exc,
            )
            return

        column_sql = {
            "value_level": "VARCHAR(32)",
            "is_today": "BOOLEAN DEFAULT 0",
            "industry": "VARCHAR(32)",
            "total_realized_pnl": "FLOAT NOT NULL DEFAULT 0.0",
            "total_fee": "FLOAT NOT NULL DEFAULT 0.0",
            "target_price": "FLOAT",
            "stop_loss_price": "FLOAT",
        }
        for column, column_type in column_sql.items():
            if column in existing:
                continue
            try:
                with self._engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {LockedStock.__tablename__} "
                        f"ADD COLUMN {column} {column_type}"
                    )
                logger.info("[Locked stocks] added %s column", column)
            except OperationalError as exc:
                if self._is_sqlite_duplicate_column_error(exc, column):
                    continue
                raise

    def _ensure_intraday_execution_signal_columns(self) -> None:
        """为既有 SQLite 库幂等补加 intraday_execution_signals 扩展列（换手率×量比交叉场景）。"""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(IntradayExecutionSignalRecord.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Intraday execution signals] failed to inspect columns; "
                "skipping best-effort SQLite columns backfill: %s",
                exc,
            )
            return

        column_sql = {
            "turnover_cross": "VARCHAR(64)",
        }
        for column, column_type in column_sql.items():
            if column in existing:
                continue
            try:
                with self._engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {IntradayExecutionSignalRecord.__tablename__} "
                        f"ADD COLUMN {column} {column_type}"
                    )
                logger.info("[Intraday execution signals] added %s column", column)
            except OperationalError as exc:
                if self._is_sqlite_duplicate_column_error(exc, column):
                    continue
                raise

    def _ensure_backtest_experiment_columns(self) -> None:
        """为既有 SQLite 库幂等补加 backtest_experiments 扩展列（context_json）。

        ``Base.metadata.create_all()`` 只创建缺失的**表**，不会给已存在的表补列；
        因此本表后续新增的列必须显式迁移，否则老库上创建实验会直接报
        ``table backtest_experiments has no column named context_json``。
        """
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(
                    BacktestExperiment.__tablename__
                )
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Backtest experiments] failed to inspect columns; skipping backfill: %s", exc
            )
            return

        if "context_json" in existing:
            return
        try:
            with self._engine.begin() as connection:
                connection.exec_driver_sql(
                    f"ALTER TABLE {BacktestExperiment.__tablename__} "
                    "ADD COLUMN context_json TEXT NOT NULL DEFAULT '{}'"
                )
            logger.info("[Backtest experiments] added context_json column")
        except OperationalError as exc:
            if self._is_sqlite_duplicate_column_error(exc, "context_json"):
                return
            raise

    def _ensure_stock_category_mapping_columns(self) -> None:
        """Backfill JSON tag columns added after the original category schema."""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(
                    StockCategoryMapping.__tablename__
                )
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[Stock categories] failed to inspect mapping columns; skipping backfill: %s",
                exc,
            )
            return

        for column in ("concept_tags", "custom_tags"):
            if column in existing:
                continue
            try:
                with self._engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {StockCategoryMapping.__tablename__} "
                        f"ADD COLUMN {column} TEXT"
                    )
                logger.info("[Stock categories] added %s column", column)
            except OperationalError as exc:
                if self._is_sqlite_duplicate_column_error(exc, column):
                    continue
                raise

    def _ensure_intelligence_item_scope_values(self) -> None:
        """Backfill nullable intelligence item scopes so SQLite unique keys work."""
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(IntelligenceItem.__tablename__)
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning("资讯池 scope_value 回填检查失败，已跳过: %s", exc)
            return
        if "scope_value" not in existing:
            return
        try:
            with self._engine.begin() as connection:
                connection.exec_driver_sql(
                    f"UPDATE {IntelligenceItem.__tablename__} "
                    "SET scope_value = ? "
                    "WHERE scope_value IS NULL OR scope_value = ''",
                    (INTELLIGENCE_ITEM_NULL_SCOPE_VALUE,),
                )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning("资讯池 scope_value 回填失败，已跳过: %s", exc)

    def _ensure_default_stock_categories(self) -> None:
        """确保内置默认股票分类（科技、农业、建筑、计算机、通信等）初始化"""
        default_categories = [
            {
                "code": "tech",
                "name": "科技",
                "color": "#8B5CF6",  # 优雅紫
                "icon": "Cpu",
                "description": "电子元器件、半导体芯片、光电、新材料等硬科技产业",
                "keywords": json.dumps([
                    "半导体", "芯片", "集成电路", "晶圆", "封测", "电子", "元器件", "PCB", "印制电路板",
                    "显示面板", "OLED", "LED", "新材料", "石墨烯", "光刻机", "EDA", "传感器", "被动元件"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 1,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "agri",
                "name": "农业",
                "color": "#10B981",  # 翡翠绿
                "icon": "Sprout",
                "description": "农林牧渔、种业、饲料养殖、农药化肥、农业机械等农牧产业",
                "keywords": json.dumps([
                    "农业", "种业", "种子", "育种", "林业", "畜牧", "养殖", "生猪", "水产", "渔业",
                    "饲料", "化肥", "农药", "农机", "农产品", "种植", "粮食", "农林牧渔"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 2,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "construct",
                "name": "建筑",
                "color": "#F59E0B",  # 暖琥珀
                "icon": "Building2",
                "description": "房屋建筑、基础设施、路桥水利、工程总包、建材装饰等基建工程",
                "keywords": json.dumps([
                    "建筑", "基建", "工程", "施工", "路桥", "水利", "隧道", "勘察设计", "钢结构",
                    "建材", "水泥", "玻璃", "陶瓷", "装饰", "园林", "土木", "房建", "基础设施"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 3,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "computer",
                "name": "计算机",
                "color": "#3B82F6",  # 科技蓝
                "icon": "Laptop",
                "description": "基础软件、应用软件、IT服务、云计算、人工智能、信息安全与数据中心",
                "keywords": json.dumps([
                    "计算机", "软件", "系统集成", "IT服务", "云计算", "云原生", "大数据", "人工智能",
                    "AI", "大模型", "信创", "操作系统", "数据库", "网络安全", "信息安全", "SaaS", "算力", "服务器"
                ], ensure_ascii=False),
                "priority": 15,
                "sort_order": 4,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "comm",
                "name": "通信",
                "color": "#06B6D4",  # 青碧色
                "icon": "Radio",
                "description": "通信设备、5G/6G网络、光通信与光模块、卫星互联网、通信运营商与网络工程",
                "keywords": json.dumps([
                    "通信", "5G", "6G", "光模块", "光器件", "光纤", "光缆", "基站", "天线",
                    "射频", "交换机", "路由器", "卫星通信", "卫星互联网", "电信运营", "移动通信", "物联网模组"
                ], ensure_ascii=False),
                "priority": 15,
                "sort_order": 5,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "finance",
                "name": "金融",
                "color": "#EF4444",  # 尊贵红
                "icon": "Landmark",
                "description": "银行、证券经纪、保险、多元金融、期货信托与金融科技",
                "keywords": json.dumps([
                    "银行", "证券", "券商", "保险", "信托", "期货", "多元金融", "租赁", "金融科技", "支付", "资管"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 6,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "medical",
                "name": "医药生物",
                "color": "#EC4899",  # 玫粉色
                "icon": "HeartPulse",
                "description": "化学制药、中药、生物制品、医疗器械、医药商业与医疗服务",
                "keywords": json.dumps([
                    "医药", "中药", "化学药", "生物制药", "疫苗", "血液制品", "医疗器械", "医疗服务",
                    "CXO", "CRO", "CDMO", "基因测序", "诊疗", "药店", "医药商业", "耗材"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 7,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "consumer",
                "name": "消费",
                "color": "#F97316",  # 活力橙
                "icon": "ShoppingBag",
                "description": "食品饮料、白酒、家用电器、纺织服装、轻工日用、商贸零售与餐饮旅游",
                "keywords": json.dumps([
                    "食品", "饮料", "白酒", "啤酒", "调味品", "家电", "智能家居", "服装", "纺织",
                    "零售", "超市", "电商", "旅游", "酒店", "餐饮", "美妆", "日化", "消费电子"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 8,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "energy",
                "name": "能源化工",
                "color": "#14B8A6",  # 松石绿
                "icon": "Flame",
                "description": "石油石化、煤炭开采、电力电网、新能源、光伏风电、基础化工与精细化工",
                "keywords": json.dumps([
                    "石油", "天然气", "煤炭", "电力", "电网", "光伏", "风电", "储能", "氢能",
                    "锂电", "电池", "化工", "基础化工", "精细化工", "化纤", "塑料", "橡胶", "核电"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 9,
                "is_system": True,
                "is_active": True,
            },
            {
                "code": "manufacturing",
                "name": "高端制造",
                "color": "#6366F1",  # 靛青蓝
                "icon": "Cog",
                "description": "工业母机、机器人自动化、汽车及新能源车产业链、国防军工、航空航天与重工装备",
                "keywords": json.dumps([
                    "机械", "装备", "机器人", "自动化", "工业母机", "数控机床", "汽车", "新能源汽车",
                    "零部件", "军工", "国防", "航空", "航天", "船舶", "轨道交通", "重工", "减速器", "激光"
                ], ensure_ascii=False),
                "priority": 10,
                "sort_order": 10,
                "is_system": True,
                "is_active": True,
            },
        ]
        try:
            with self._SessionLocal() as session:
                existing_codes = {row[0] for row in session.query(StockCategory.code).all()}
                to_add = [StockCategory(**cat) for cat in default_categories if cat["code"] not in existing_codes]
                if to_add:
                    session.add_all(to_add)
                    session.commit()
                    logger.info(f"初始化股票分类完成，新增 {len(to_add)} 个默认分类")
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning("初始化默认股票分类失败，已跳过: %s", exc)

    def _ensure_new_stock_columns(self) -> None:
        """为既有 SQLite 库幂等补加 new_stock_registry 扩展列。

        ``Base.metadata.create_all()`` 只创建缺失的表、不给已存在的表补列；
        这里为新股台账后续新增的列做 best-effort 迁移，保证老库升级安全。
        """
        if not self._is_sqlite_engine:
            return
        try:
            existing = {
                column["name"]
                for column in inspect(self._engine).get_columns(
                    NewStockRegistry.__tablename__
                )
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "[New stock] failed to inspect columns; skipping backfill: %s", exc
            )
            return

        column_sql = {
            "ipo_date": "DATE",
            "verified_by": "VARCHAR(16)",
            "sources_json": "TEXT",
            "review_status": "VARCHAR(16) NOT NULL DEFAULT 'none'",
            "review_note": "TEXT",
            "reviewed_at": "DATETIME",
            "last_computed_at": "DATETIME",
        }
        for column, column_type in column_sql.items():
            if column in existing:
                continue
            try:
                with self._engine.begin() as connection:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {NewStockRegistry.__tablename__} "
                        f"ADD COLUMN {column} {column_type}"
                    )
                logger.info("[New stock] added %s column", column)
            except OperationalError as exc:
                if self._is_sqlite_duplicate_column_error(exc, column):
                    continue
                raise

    def _ensure_backtest_results_cascade_fk(self) -> None:
        """把 ``backtest_results.analysis_history_id`` 的外键动作补成 ON DELETE CASCADE。

        SQLite 不支持 ``ALTER TABLE ... ADD / DROP CONSTRAINT``，只能用「临时表 → 拷贝 → 替换」
        的方式重建 ``backtest_results``。触发条件：检测到外键存在但 on_delete 不是 CASCADE。

        为什么要做：``DatabaseManager.cleanup_old_data`` 会按时间窗口删 ``analysis_history``，
        而旧库的外键是 ``NO ACTION``，只要还有一条 ``backtest_results`` 引用到父行就会抛
        ``FOREIGN KEY constraint failed`` 并跳过整个 ``analysis_history`` 表的清理 —— 告警
        里看到的就是这个。级联后删父行时子行自动跟着没，再也不需要关心清理顺序。
        """
        if not self._is_sqlite_engine:
            return
        if not inspect(self._engine).has_table("backtest_results"):
            return

        try:
            with self._engine.begin() as connection:
                rows = connection.execute(
                    text("PRAGMA foreign_key_list(backtest_results)")
                ).fetchall()
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning("[BacktestResult] failed to inspect FKs; skip migration: %s", exc)
            return

        target_table = "analysis_history"
        target_column = "analysis_history_id"
        needs_rebuild = True  # 默认重建：FK 不存在也要重建回去（之前测试中曾把表换成无 FK 版本）
        for row in rows:
            # PRAGMA foreign_key_list 列顺序
            # (id, seq, table=父表, from=子表列名, to=父表列名, on_update, on_delete, match)
            if row[2] == target_table and row[3] == target_column:
                # row[6] = on_delete，SQLite 的默认值字符串是 "NO ACTION"
                if str(row[6] or "").upper() == "CASCADE":
                    needs_rebuild = False  # FK 存在且是 CASCADE → 跳过
                break
        # 如果循环结束 needs_rebuild 仍是 True 且没有找到这个 FK，说明 FK 完全不存在 → 重建
        # 如果循环里 break 过但 needs_rebuild 仍是 True，说明 FK 存在但 on_delete ≠ CASCADE → 重建
        if not needs_rebuild:
            # FK 已存在且为 CASCADE，无需重建。否则每次数据库初始化都会白重建整张表
            # （DROP + CREATE + COPY + RENAME），违背本节幂等意图。
            return

        logger.info(
            "Rebuilding backtest_results to add ON DELETE CASCADE on analysis_history FK"
        )
        temporary_table = f"backtest_results_rebuild_tmp_{int(time.time() * 1_000_000_000)}"
        columns = [column.name for column in BacktestResult.__table__.columns]
        select_clause = ", ".join(f'"{column}"' for column in columns)

        # 用 CreateTable 生成 DDL，然后手工把 FK 子句改成 ON DELETE CASCADE。
        # Column.copy() 会丢掉 ForeignKey，不能用来重建临时表；让 SQLAlchemy
        # 整体生成再补丁替换是最稳的办法。
        dialect = self._engine.dialect
        create_sql = str(
            CreateTable(BacktestResult.__table__).compile(dialect=dialect)
        )
        # SQLAlchemy 默认生成 "REFERENCES analysis_history(id)"（无 ON DELETE 子句），
        # 替换成 "REFERENCES analysis_history(id) ON DELETE CASCADE"。
        create_sql = create_sql.replace(
            'REFERENCES analysis_history(id)',
            'REFERENCES analysis_history(id) ON DELETE CASCADE',
        )
        create_sql = create_sql.replace('backtest_results', f'"{temporary_table}"', 1)

        with self._engine.begin() as connection:
            connection.execute(text(f'DROP TABLE IF EXISTS "{temporary_table}"'))
            connection.execute(text(create_sql))
            connection.execute(
                text(
                    f"INSERT INTO \"{temporary_table}\" ({select_clause}) "
                    f"SELECT {select_clause} FROM backtest_results"
                )
            )
            connection.execute(text('DROP TABLE "backtest_results"'))
            connection.execute(
                text(f'ALTER TABLE "{temporary_table}" RENAME TO backtest_results')
            )
        logger.info("backtest_results FK on analysis_history_id rebuilt with ON DELETE CASCADE")

    # 子表清单：这些表历史上外键是 NO ACTION（ORM 未声明 ondelete），
    # 需通过迁移把真实库的 FK ON DELETE 动作对齐到 ORM 声明。
    # 覆盖 SQLite / MySQL / PostgreSQL 三种方言；不支持的方言仅做验证告警。
    _FK_ONDELETE_SYNC_MODELS = (
        BacktestResult,
        BacktestExperimentRun,
        PortfolioCashLedger,
        PortfolioCorporateAction,
        PortfolioDailySnapshot,
        PortfolioPosition,
        PortfolioPositionLot,
        PortfolioTrade,
        SanctumReservation,
    )

    @staticmethod
    def _normalize_fk_ondelete(value: Any) -> str:
        """把 ondelete 值归一化为大写枚举（None / 空串视为 NO ACTION）。"""
        return str(value or "").strip().upper() or "NO ACTION"

    def _collect_fk_ondelete_mismatches(self) -> List[Dict[str, Any]]:
        """跨方言收集「真实库 FK on_delete 与 ORM 声明不一致」的清单（只读）。

        使用 ``Inspector.get_foreign_keys`` 内省，兼容 SQLite（ondelete 位于
        ``options`` 子字典）与 MySQL / PostgreSQL（ondelete 位于顶层）。

        每条 mismatch 字段：table / parent_table / child_column / parent_column /
        constraint_name / expected / actual。供迁移或验证复用；不修改数据库。
        """
        inspector = inspect(self._engine)
        mismatches: List[Dict[str, Any]] = []
        for model in self._FK_ONDELETE_SYNC_MODELS:
            table_name = model.__tablename__
            try:
                if not inspector.has_table(table_name):
                    continue
                db_fk_rows = inspector.get_foreign_keys(table_name)
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.warning(
                    "[FK migration] introspect FK for %s failed, skip: %s",
                    table_name, exc,
                )
                continue
            # (父表, 子列) -> (ondelete, constraint_name, 父列)
            db_fks: Dict[Tuple[str, str], Tuple[str, str, str]] = {}
            for row in db_fk_rows:
                parent_table = str(row.get("referred_table") or "")
                child_cols = row.get("constrained_columns") or []
                parent_cols = row.get("referred_columns") or []
                # 仅处理单列外键；本仓库清单内无复合外键
                if len(child_cols) != 1 or len(parent_cols) != 1:
                    continue
                ondelete = row.get("ondelete")
                if not ondelete:
                    ondelete = (row.get("options") or {}).get("ondelete")
                db_fks[(parent_table, str(child_cols[0]))] = (
                    self._normalize_fk_ondelete(ondelete),
                    str(row.get("name") or ""),
                    str(parent_cols[0]),
                )
            for fk in model.__table__.foreign_keys:
                parent_table = fk.column.table.name
                child_column = fk.parent.name
                parent_column = fk.column.name
                expected = self._normalize_fk_ondelete(fk.ondelete)
                actual_row = db_fks.get((parent_table, child_column))
                actual = actual_row[0] if actual_row else None
                if actual != expected:
                    mismatches.append({
                        "table": table_name,
                        "model": model,
                        "parent_table": parent_table,
                        "child_column": child_column,
                        "parent_column": parent_column,
                        "constraint_name": actual_row[1] if actual_row else None,
                        "expected": expected,
                        "actual": actual,
                    })
        return mismatches

    def check_fk_ondelete_mismatches(self) -> List[Dict[str, Any]]:
        """对外只读验证入口：返回当前库与 ORM 声明不一致的 FK on_delete 清单。

        适用于所有 ``Inspector`` 支持的方言（SQLite / MySQL / PostgreSQL 等），
        不修改数据库。返回空列表表示全部对齐。
        """
        return self._collect_fk_ondelete_mismatches()

    @staticmethod
    def _mysql_alter_fk_ondelete_sql(
        table: str,
        changes: List[Tuple[str, str, str, str, str]],
    ) -> str:
        """生成 MySQL 的 ALTER TABLE 语句：替换若干外键的 ON DELETE 动作。

        ``changes`` 每项为 ``(child_column, parent_table, parent_column,
        constraint_name, ondelete)``；多条合并到一个 ALTER。
        """
        clauses = []
        for child_column, parent_table, parent_column, name, ondelete in changes:
            clauses.append(f"DROP FOREIGN KEY `{name}`")
            clauses.append(
                f"ADD CONSTRAINT `{name}` FOREIGN KEY (`{child_column}`) "
                f"REFERENCES `{parent_table}` (`{parent_column}`) "
                f"ON DELETE {ondelete}"
            )
        return f"ALTER TABLE `{table}` " + ", ".join(clauses)

    @staticmethod
    def _postgresql_alter_fk_ondelete_sql(
        table: str,
        changes: List[Tuple[str, str, str, str, str]],
    ) -> str:
        """生成 PostgreSQL 的 ALTER TABLE 语句：替换若干外键的 ON DELETE 动作。"""
        clauses = []
        for child_column, parent_table, parent_column, name, ondelete in changes:
            clauses.append(f'DROP CONSTRAINT IF EXISTS "{name}"')
            clauses.append(
                f'ADD CONSTRAINT "{name}" FOREIGN KEY ("{child_column}") '
                f'REFERENCES "{parent_table}" ("{parent_column}") '
                f'ON DELETE {ondelete}'
            )
        return f'ALTER TABLE "{table}" ' + ", ".join(clauses)

    def _migrate_fk_ondelete_mysql(self, mismatches: List[Dict[str, Any]]) -> None:
        """MySQL：按约束名 ALTER TABLE 替换外键 ON DELETE。"""
        by_table: Dict[str, List[Tuple[str, str, str, str, str]]] = {}
        skipped = 0
        for m in mismatches:
            name = m.get("constraint_name")
            if not name:
                skipped += 1
                logger.warning(
                    "[FK migration] mysql: skip %s.%s -> %s, no constraint name",
                    m["table"], m["child_column"], m["parent_table"],
                )
                continue
            by_table.setdefault(m["table"], []).append((
                m["child_column"], m["parent_table"], m["parent_column"],
                name, m["expected"],
            ))
        if not by_table:
            if skipped:
                logger.warning("[FK migration] mysql: %d FK(s) skipped (no name)", skipped)
            return
        logger.info(
            "[FK migration] mysql: aligning FK ON DELETE on %d table(s): %s",
            len(by_table), list(by_table),
        )
        # 注意：MySQL 的 DDL 会隐式提交事务，无法跨多条 DDL 保证原子；
        # 但 NO ACTION -> CASCADE/SET NULL 不会使既有数据失效，故中断仅可能
        # 临时丢失某条外键约束，不会造成数据不一致。
        with self._engine.begin() as connection:
            for table, changes in by_table.items():
                connection.execute(
                    text(self._mysql_alter_fk_ondelete_sql(table, changes))
                )

    def _migrate_fk_ondelete_postgresql(self, mismatches: List[Dict[str, Any]]) -> None:
        """PostgreSQL：按约束名 ALTER TABLE 替换外键 ON DELETE（事务内 DDL 原子）。"""
        by_table: Dict[str, List[Tuple[str, str, str, str, str]]] = {}
        skipped = 0
        for m in mismatches:
            name = m.get("constraint_name")
            if not name:
                skipped += 1
                logger.warning(
                    "[FK migration] postgresql: skip %s.%s -> %s, no constraint name",
                    m["table"], m["child_column"], m["parent_table"],
                )
                continue
            by_table.setdefault(m["table"], []).append((
                m["child_column"], m["parent_table"], m["parent_column"],
                name, m["expected"],
            ))
        if not by_table:
            if skipped:
                logger.warning("[FK migration] postgresql: %d FK(s) skipped (no name)", skipped)
            return
        logger.info(
            "[FK migration] postgresql: aligning FK ON DELETE on %d table(s): %s",
            len(by_table), list(by_table),
        )
        with self._engine.begin() as connection:
            for table, changes in by_table.items():
                connection.execute(
                    text(self._postgresql_alter_fk_ondelete_sql(table, changes))
                )

    def _migrate_fk_ondelete_sqlite(self, mismatches: List[Dict[str, Any]]) -> None:
        """SQLite 不支持 ALTER CONSTRAINT：对含不一致的表做 temp-table 重建。"""
        dialect = self._engine.dialect
        model_by_table = {m.__tablename__: m for m in self._FK_ONDELETE_SYNC_MODELS}
        to_rebuild: List[Tuple[Any, str]] = []
        seen = set()
        for m in mismatches:
            table = m["table"]
            if table in seen:
                continue
            seen.add(table)
            model = model_by_table.get(table)
            if model is None:
                continue
            to_rebuild.append((
                model,
                str(CreateTable(model.__table__).compile(dialect=dialect)),
            ))

        if not to_rebuild:
            return

        logger.info(
            "[FK migration] sqlite: rebuilding %d table(s) to align FK ON DELETE: %s",
            len(to_rebuild), [m.__tablename__ for m, _ in to_rebuild],
        )

        # 用 raw_connection 关闭外键后批量重建（一个事务，原子）
        dbapi_conn = self._engine.raw_connection()
        try:
            cur = dbapi_conn.cursor()
            # PRAGMA foreign_keys 必须在事务外设置才能生效
            cur.execute("PRAGMA foreign_keys=OFF")
            cur.execute("BEGIN")
            try:
                for model, create_sql in to_rebuild:
                    table_name = model.__tablename__
                    tmp_name = (
                        f"{table_name}_rebuild_tmp_{int(time.time() * 1_000_000_000)}"
                    )
                    # 把 CREATE TABLE 语句里的表名换成临时表名（兼容带/不带双引号）
                    tmp_create_sql = re.sub(
                        r'CREATE TABLE "?([A-Za-z0-9_]+)"?',
                        f'CREATE TABLE "{tmp_name}"',
                        create_sql,
                        count=1,
                    )
                    cur.execute(f'DROP TABLE IF EXISTS "{tmp_name}"')
                    cur.execute(tmp_create_sql)
                    columns = [col.name for col in model.__table__.columns]
                    select_clause = ", ".join(f'"{c}"' for c in columns)
                    cur.execute(
                        f'INSERT INTO "{tmp_name}" ({select_clause}) '
                        f'SELECT {select_clause} FROM "{table_name}"'
                    )
                    cur.execute(f'DROP TABLE "{table_name}"')
                    cur.execute(
                        f'ALTER TABLE "{tmp_name}" RENAME TO "{table_name}"'
                    )
                # 提交前校验数据无孤儿；有问题则回滚，不动真实库
                problems = cur.execute("PRAGMA foreign_key_check").fetchall()
                if problems:
                    cur.execute("ROLLBACK")
                    logger.error(
                        "[FK migration] foreign_key_check found violations after "
                        "rebuild, rolled back. Violations: %s", problems,
                    )
                    return
                cur.execute("COMMIT")
                logger.info(
                    "[FK migration] sqlite: rebuilt %d table(s) successfully",
                    len(to_rebuild),
                )
            except Exception:
                cur.execute("ROLLBACK")
                raise
            finally:
                # 无论成败都还原外键，避免把 OFF 状态的连接还给连接池
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        finally:
            dbapi_conn.close()

    def _ensure_declared_fk_ondelete(self) -> None:
        """确保真实库中子表外键的 ON DELETE 与 ORM 声明一致。

        覆盖 ``backtest_results`` / ``backtest_experiment_runs`` / ``portfolio_*`` /
        ``sanctum_reservations`` 等子表。这些表历史建表时外键是默认的 ``NO ACTION``
        （ORM 未声明 ondelete），现在 ORM 已显式声明 ``CASCADE`` / ``SET NULL``。

        按方言分发：
        * SQLite：不支持 ``ALTER CONSTRAINT``，对含不一致的表做 temp-table 重建
          （关闭外键 → 单事务重建 → ``foreign_key_check`` 校验 → 还原外键）。
        * MySQL / PostgreSQL：``ALTER TABLE ... DROP ... ADD CONSTRAINT ...``
          按约束名替换 ondelete。
        * 其它方言：仅通过 ``check_fk_ondelete_mismatches`` 记录告警，不修改库。

        幂等：已对齐的外键跳过；启动时自动执行，可重复调用。
        """
        mismatches = self._collect_fk_ondelete_mismatches()
        if not mismatches:
            return
        backend = self._engine.url.get_backend_name()
        if backend == "sqlite":
            self._migrate_fk_ondelete_sqlite(mismatches)
        elif backend == "mysql":
            self._migrate_fk_ondelete_mysql(mismatches)
        elif backend == "postgresql":
            self._migrate_fk_ondelete_postgresql(mismatches)
        else:
            for m in mismatches:
                logger.warning(
                    "[FK migration] %s: %s.%s -> %s expected %s but actual %s "
                    "(dialect not auto-migrated)",
                    backend, m["table"], m["child_column"], m["parent_table"],
                    m["expected"], m["actual"],
                )
            return
        # 迁移后复核：仍有不一致则记录错误（正常不应发生）
        remaining = self._collect_fk_ondelete_mismatches()
        if remaining:
            logger.error(
                "[FK migration] %d FK mismatch(es) remain after migration: %s",
                len(remaining),
                [(r["table"], r["child_column"], r["actual"], r["expected"])
                 for r in remaining],
            )

    @classmethod
    def get_instance(cls) -> 'DatabaseManager':
        """Return the manager for the current request scope or the global default."""
        from src.stock_platform.user_context import get_user_data_user_id

        user_id = get_user_data_user_id()
        if user_id is not None:
            return cls.for_user(user_id)

        with cls._init_lock:
            if cls._instance is None:
                cls()
            return cls._instance

    @classmethod
    def get_global_instance(cls) -> 'DatabaseManager':
        """全局（非用户作用域）管理器。

        公共池报告（``pool_analysis``）必须落在全局库：按用户分库时，"别的账户跑过的报告"
        对本账户不可见，用户点开个股就只能重新提交任务。这里显式绕开用户上下文。
        """
        with cls._init_lock:
            if cls._instance is None:
                cls()
            return cls._instance

    @classmethod
    def for_user(cls, user_id: int) -> 'DatabaseManager':
        """Return the persistent business database manager for one platform user."""
        normalized_user_id = int(user_id)
        if normalized_user_id <= 0:
            raise ValueError("user_id must be positive")

        from src.stock_platform.user_data import PlatformUserDatabaseManager

        user_databases = PlatformUserDatabaseManager.get_instance()
        store = user_databases.ensure_store(normalized_user_id)
        db_url = user_databases.resolve_database_url(
            normalized_user_id,
            store.storage_key,
        )

        with cls._init_lock:
            existing = cls._user_instances.get(normalized_user_id)
            if existing is not None and getattr(existing, "_db_url", None) == db_url:
                cls._user_instances.move_to_end(normalized_user_id)
                return existing
            if existing is not None:
                existing._dispose()

            instance = object.__new__(cls)
            instance._initialize_database(
                db_url,
                provided_db_url=True,
                reset_singleton_on_error=False,
            )
            cls._user_instances[normalized_user_id] = instance
            max_cached = int(os.getenv("STOCK_PLATFORM_USER_DB_CACHE_SIZE", "32"))
            while len(cls._user_instances) > max(1, max_cached):
                _user_id, stale_instance = cls._user_instances.popitem(last=False)
                stale_instance._dispose()
            return instance

    @classmethod
    def reset_instance(cls) -> None:
        """重置单例（用于测试）"""
        with cls._init_lock:
            for instance in list(cls._user_instances.values()):
                instance._dispose()
            cls._user_instances.clear()
            if cls._instance is not None:
                cls._instance._dispose()
                cls._instance = None

    def _dispose(self) -> None:
        """Dispose this manager's engine and mark it uninitialized."""
        engine = getattr(self, "_engine", None)
        if engine is not None:
            engine.dispose()
        self._initialized = False

    @classmethod
    def _cleanup_engine(cls, engine) -> None:
        """
        清理数据库引擎（atexit 钩子）

        确保程序退出时关闭所有数据库连接，避免 ResourceWarning

        Args:
            engine: SQLAlchemy 引擎对象
        """
        try:
            if engine is not None:
                engine.dispose()
                logger.debug("数据库引擎已清理")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(f"清理数据库引擎时出错: {e}")

    def _install_sqlite_pragma_handler(self) -> None:
        """为 SQLite 连接安装竞争保护参数。"""
        if not self._is_sqlite_engine:
            return

        @event.listens_for(self._engine, "connect")
        def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute(f"PRAGMA busy_timeout={int(self._sqlite_busy_timeout_ms)}")
                cursor.execute("PRAGMA cache_size=-10000")
                cursor.execute("PRAGMA synchronous=NORMAL")
                cursor.execute("PRAGMA mmap_size=268435456")
                cursor.execute("PRAGMA foreign_keys=ON")  # 强制开启外键约束，保证级联删除
                if self._sqlite_file_db and self._sqlite_wal_enabled:
                    cursor.execute("PRAGMA journal_mode=WAL")
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.warning("初始化 SQLite PRAGMA 失败: %s", exc)
            finally:
                cursor.close()

    def _is_file_sqlite_database(self) -> bool:
        database = (self._engine.url.database or "").strip()
        return bool(database) and database.lower() != ":memory:"

    def _run_write_transaction(
        self,
        operation_name: str,
        write_operation: Callable[[Session], T],
    ) -> T:
        max_retries = self._sqlite_write_retry_max if self._is_sqlite_engine else 0

        for attempt in range(max_retries + 1):
            session = self.get_session()
            try:
                if self._is_sqlite_engine:
                    # Acquire the SQLite writer lock before any reads inside
                    # `write_operation()` so pre-write existence checks and the
                    # later upsert share one consistent write window.
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                result = write_operation(session)
                session.commit()
                return result
            except OperationalError as exc:
                session.rollback()
                if (
                    self._is_sqlite_engine
                    and self._is_sqlite_locked_error(exc)
                    and attempt < max_retries
                ):
                    delay = self._sqlite_write_retry_base_delay * (2 ** attempt)
                    logger.warning(
                        "SQLite 写入锁冲突，准备重试: %s (%s/%s, %.2fs)",
                        operation_name,
                        attempt + 1,
                        max_retries,
                        delay,
                    )
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise
            except Exception:
                session.rollback()
                raise
            finally:
                session.close()

    @staticmethod
    def _is_sqlite_locked_error(exc: OperationalError) -> bool:
        err_text = str(getattr(exc, "orig", exc)).lower()
        return any(
            token in err_text
            for token in (
                "database is locked",
                "database schema is locked",
                "database table is locked",
            )
        )

    @staticmethod
    def _is_sqlite_duplicate_column_error(exc: OperationalError, column: str) -> bool:
        err_text = str(getattr(exc, "orig", exc)).lower()
        return "duplicate column name" in err_text and column.lower() in err_text

    @staticmethod
    def _normalize_daily_date(value: Any) -> Any:
        if isinstance(value, str):
            return datetime.strptime(value, '%Y-%m-%d').date()
        if isinstance(value, pd.Timestamp):
            return value.date()
        if isinstance(value, datetime):
            return value.date()
        return value

    @staticmethod
    def _normalize_sql_value(value: Any) -> Any:
        return None if pd.isna(value) else value

    def cleanup_old_data(self) -> None:
        """异步清理超过 90 天的历史数据，防止 SQLite 数据库文件无限膨胀。"""
        import time
        try:
            # 延迟 10 秒执行，避免影响启动期的性能
            time.sleep(10)

            # 逐表清理 90 天前的历史数据：各表时间列不同（analysis_history 用
            # created_at、intelligence_items 用 fetched_at、llm_usage 用 called_at）。
            # 此前统一用 created_at 导致后两张表清理永远跳过（"no such column"）。
            #
            # 每张表**各自一个事务**（session_scope 成功即 commit、失败只回滚该表）：
            # 原先三张表共用一个事务、失败时在循环里 session.rollback()，会把此前已成功
            # 的 DELETE 一并回滚，而循环继续、末尾照常 commit —— 最终清掉哪几张表取决于
            # 失败发生在第几张，结果不确定（tests/test_storage_cleanup.py 有守卫）。
            cleaned: List[str] = []
            failed: List[str] = []
            try:
                # 先清子表 backtest_results（analysis_history_id 外键引用 analysis_history.id）。
                # 即便已走 _ensure_backtest_results_cascade_fk 把 FK 改成 ON DELETE CASCADE，
                # 这里保留兜底：万一遇到仍为 NO ACTION 的旧库且迁移未生效，也不会让
                # analysis_history 清理因外键约束跳过整个表。
                child_cutoff_sql = (
                    "DELETE FROM backtest_results WHERE analysis_history_id IN ("
                    "SELECT id FROM analysis_history "
                    "WHERE created_at < datetime('now', 'localtime', '-90 days'))"
                )
                with self.session_scope() as session:
                    session.execute(text(child_cutoff_sql))
                logger.info("过期清理：已从 backtest_results 删除孤立子行（如有）")
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                # 子表不存在 / 外键检查异常时只记录日志，不阻断三张主表清理
                logger.warning("清理 backtest_results 子行失败（跳过，继续主表清理）: %s", exc)

            for table, time_col in (
                ("analysis_history", "created_at"),
                ("intelligence_items", "fetched_at"),
                ("llm_usage", "called_at"),
            ):
                try:
                    with self.session_scope() as session:
                        # 阈值必须与列**实际写入的时间域**一致：这三列都由
                        # ``default=datetime.now`` 写入（本地 naive），而 SQLite 的
                        # ``datetime('now')`` 是 **UTC**，两者相差一个时区偏移
                        # （Asia/Shanghai 下 8 小时）—— 用 UTC 阈值会让「90 天前」整体
                        # 后移 8 小时，本该清理的行多留 8 小时。
                        session.execute(text(
                            f"DELETE FROM {table} "
                            f"WHERE {time_col} < datetime('now', 'localtime', '-90 days')"
                        ))
                    cleaned.append(table)
                except Exception as exc:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第八批）
                    failed.append(table)
                    logger.warning("清理 %s 过期数据失败（跳过）: %s", table, exc)

            logger.info(
                "定期清理 90 天前的历史数据完成：成功 [%s]，失败 [%s]",
                ",".join(cleaned) or "无",
                ",".join(failed) or "无",
            )

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(f"清理过期数据失败: {e}")

    def get_session(self) -> Session:
        """
        获取数据库 Session
        
        使用示例:
            with db.get_session() as session:
                # 执行查询
                session.commit()  # 如果需要
        """
        if not getattr(self, '_initialized', False) or not hasattr(self, '_SessionLocal'):
            raise RuntimeError(
                "DatabaseManager 未正确初始化。"
                "请确保通过 DatabaseManager.get_instance() 获取实例。"
            )
        session = self._SessionLocal()
        try:
            return session
        except Exception:
            session.close()
            raise

    @contextmanager
    def session_scope(self):
        """Provide a transactional scope around a series of operations."""
        session = self.get_session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def has_today_data(self, code: str, target_date: Optional[date] = None) -> bool:
        """
        检查是否已有指定日期的数据
        
        用于断点续传逻辑：如果已有数据则跳过网络请求
        
        Args:
            code: 股票代码
            target_date: 目标日期（默认今天）
            
        Returns:
            是否存在数据
        """
        if target_date is None:
            target_date = date.today()
        # 注意：这里的 target_date 语义是“自然日”，而不是“最新交易日”。
        # 在周末/节假日/非交易日运行时，即使数据库已有最新交易日数据，这里也会返回 False。
        # 该行为目前保留（按需求不改逻辑）。

        with self.get_session() as session:
            result = session.execute(
                select(StockDaily).where(
                    and_(
                        StockDaily.code == code,
                        StockDaily.date == target_date
                    )
                )
            ).scalar_one_or_none()

            return result is not None

    def get_latest_data(
        self,
        code: str,
        days: int = 2
    ) -> List[StockDaily]:
        """
        获取最近 N 天的数据
        
        用于计算"相比昨日"的变化
        
        Args:
            code: 股票代码
            days: 获取天数
            
        Returns:
            StockDaily 对象列表（按日期降序）
        """
        with self.get_session() as session:
            results = session.execute(
                select(StockDaily)
                .where(StockDaily.code == code)
                .order_by(desc(StockDaily.date))
                .limit(days)
            ).scalars().all()

            return list(results)

    def save_news_intel(
        self,
        code: str,
        name: str,
        dimension: str,
        query: str,
        response: 'SearchResponse',
        query_context: Optional[Dict[str, str]] = None
    ) -> int:
        """
        保存新闻情报到数据库

        去重策略：
        - 优先按 URL 去重（唯一约束）
        - URL 缺失时按 title + source + published_date 进行软去重

        关联策略：
        - query_context 记录用户查询信息（平台、用户、会话、原始指令等）
        """
        if not response or not response.results:
            return 0

        saved_count = 0
        query_ctx = query_context or {}
        current_query_id = (query_ctx.get("query_id") or "").strip()

        def _write(session: Session) -> int:
            local_saved_count = 0

            for item in response.results:
                title = (item.title or '').strip()
                url = (item.url or '').strip()
                source = (item.source or '').strip()
                snippet = (item.snippet or '').strip()
                published_date = self._parse_published_date(item.published_date)

                if not title and not url:
                    continue

                url_key = url or self._build_fallback_url_key(
                    code=code,
                    title=title,
                    source=source,
                    published_date=published_date
                )

                existing = session.execute(
                    select(NewsIntel).where(NewsIntel.url == url_key)
                ).scalar_one_or_none()

                if existing:
                    existing.name = name or existing.name
                    existing.dimension = dimension or existing.dimension
                    existing.query = query or existing.query
                    existing.provider = response.provider or existing.provider
                    existing.snippet = snippet or existing.snippet
                    existing.source = source or existing.source
                    existing.published_date = published_date or existing.published_date
                    existing.fetched_at = datetime.now()

                    if query_context:
                        if not existing.query_id and current_query_id:
                            existing.query_id = current_query_id
                        existing.query_source = (
                            query_context.get("query_source") or existing.query_source
                        )
                        existing.requester_platform = (
                            query_context.get("requester_platform") or existing.requester_platform
                        )
                        existing.requester_user_id = (
                            query_context.get("requester_user_id") or existing.requester_user_id
                        )
                        existing.requester_user_name = (
                            query_context.get("requester_user_name") or existing.requester_user_name
                        )
                        existing.requester_chat_id = (
                            query_context.get("requester_chat_id") or existing.requester_chat_id
                        )
                        existing.requester_message_id = (
                            query_context.get("requester_message_id") or existing.requester_message_id
                        )
                        existing.requester_query = (
                            query_context.get("requester_query") or existing.requester_query
                        )
                    continue

                try:
                    with session.begin_nested():
                        record = NewsIntel(
                            code=code,
                            name=name,
                            dimension=dimension,
                            query=query,
                            provider=response.provider,
                            title=title,
                            snippet=snippet,
                            url=url_key,
                            source=source,
                            published_date=published_date,
                            fetched_at=datetime.now(),
                            query_id=current_query_id or None,
                            query_source=query_ctx.get("query_source"),
                            requester_platform=query_ctx.get("requester_platform"),
                            requester_user_id=query_ctx.get("requester_user_id"),
                            requester_user_name=query_ctx.get("requester_user_name"),
                            requester_chat_id=query_ctx.get("requester_chat_id"),
                            requester_message_id=query_ctx.get("requester_message_id"),
                            requester_query=query_ctx.get("requester_query"),
                        )
                        session.add(record)
                        session.flush()
                    local_saved_count += 1
                except IntegrityError:
                    logger.debug("新闻情报重复（已跳过）: %s %s", code, url_key)

            return local_saved_count

        try:
            saved_count = self._run_write_transaction(
                f"save_news_intel[{code}]",
                _write,
            )
            logger.info(f"保存新闻情报成功: {code}, 新增 {saved_count} 条")
        except Exception as e:
            logger.error(f"保存新闻情报失败: {e}")
            raise

        return saved_count

    def save_fundamental_snapshot(
        self,
        query_id: str,
        code: str,
        payload: Optional[Dict[str, Any]],
        source_chain: Optional[Any] = None,
        coverage: Optional[Any] = None,
    ) -> int:
        """
        保存基本面快照（P0 write-only）。失败不抛异常，返回写入条数 0/1。
        """
        if not query_id or not code or payload is None:
            return 0

        try:
            def _write(session: Session) -> int:
                session.add(
                    FundamentalSnapshot(
                        query_id=query_id,
                        code=code,
                        payload=self._safe_json_dumps(payload),
                        source_chain=self._safe_json_dumps(source_chain or []),
                        coverage=self._safe_json_dumps(coverage or {}),
                    )
                )
                return 1
            return self._run_write_transaction(
                f"save_fundamental_snapshot[{query_id}:{code}]",
                _write,
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.debug(
                "基本面快照写入失败（fail-open）: query_id=%s code=%s err=%s",
                query_id,
                code,
                e,
            )
            return 0

    def save_chip_distribution(
        self,
        code: str,
        chip_data: Any,
    ) -> int:
        """
        保存筹码分布快照。失败不抛异常，返回写入条数 0/1。
        """
        if not code or not chip_data:
            return 0

        try:
            def _write(session: Session) -> int:
                session.add(
                    ChipDistributionSnapshot(
                        code=code,
                        profit_ratio=getattr(chip_data, "profit_ratio", None),
                        avg_cost=getattr(chip_data, "avg_cost", None),
                        concentration_90=getattr(chip_data, "concentration_90", None),
                        concentration_70=getattr(chip_data, "concentration_70", None),
                    )
                )
                return 1
            return self._run_write_transaction(
                f"save_chip_distribution[{code}]",
                _write,
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.debug(f"保存筹码分布失败 [{code}]: {e}")
            return 0

    def get_latest_chip_distribution(self, code: str) -> Optional[Dict[str, Any]]:
        """
        获取当日最新的筹码分布快照。
        返回字典结构，与 chip_data 对象的主要属性一致。
        """
        try:
            with self.get_session() as session:
                today = datetime.now().date()
                record = (
                    session.query(ChipDistributionSnapshot)
                    .filter(ChipDistributionSnapshot.code == code)
                    .filter(func.date(ChipDistributionSnapshot.created_at) == today)
                    .order_by(desc(ChipDistributionSnapshot.created_at))
                    .first()
                )
                if not record:
                    return None
                return {
                    "profit_ratio": record.profit_ratio,
                    "avg_cost": record.avg_cost,
                    "concentration_90": record.concentration_90,
                    "concentration_70": record.concentration_70,
                }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.debug(f"获取最新筹码分布失败 [{code}]: {e}")
            return None


    def get_latest_fundamental_snapshot(
        self,
        query_id: str,
        code: str,
    ) -> Optional[Dict[str, Any]]:
        """
        获取指定 query_id + code 的最新基本面快照 payload。

        读取失败或不存在时返回 None（fail-open）。
        """
        if not query_id or not code:
            return None

        with self.get_session() as session:
            try:
                row = session.execute(
                    select(FundamentalSnapshot)
                    .where(
                        and_(
                            FundamentalSnapshot.query_id == query_id,
                            FundamentalSnapshot.code == code,
                        )
                    )
                    .order_by(desc(FundamentalSnapshot.created_at))
                    .limit(1)
                ).scalar_one_or_none()
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.debug(
                    "基本面快照读取失败（fail-open）: query_id=%s code=%s err=%s",
                    query_id,
                    code,
                    e,
                )
                return None

            if row is None:
                return None
            payload = safe_json_loads(row.payload or "{}", None)
            return payload if isinstance(payload, dict) else None

    def get_recent_news(self, code: str, days: int = 7, limit: int = 20) -> List[NewsIntel]:
        """
        获取指定股票最近 N 天的新闻情报
        """
        cutoff_date = datetime.now() - timedelta(days=days)

        with self.get_session() as session:
            results = session.execute(
                select(NewsIntel)
                .where(
                    and_(
                        NewsIntel.code == code,
                        NewsIntel.fetched_at >= cutoff_date
                    )
                )
                .order_by(desc(NewsIntel.fetched_at))
                .limit(limit)
            ).scalars().all()

            return list(results)

    def get_news_intel_by_query_id(self, query_id: str, limit: int = 20) -> List[NewsIntel]:
        """
        根据 query_id 获取新闻情报列表

        Args:
            query_id: 分析记录唯一标识
            limit: 返回数量限制

        Returns:
            NewsIntel 列表（按发布时间或抓取时间倒序）
        """
        from sqlalchemy import func

        with self.get_session() as session:
            results = session.execute(
                select(NewsIntel)
                .where(NewsIntel.query_id == query_id)
                .order_by(
                    desc(func.coalesce(NewsIntel.published_date, NewsIntel.fetched_at)),
                    desc(NewsIntel.fetched_at)
                )
                .limit(limit)
            ).scalars().all()

            return list(results)

    # ── 公共池报告（pool_analysis）：任何账户点开个股直接可查看 ──────────
    def upsert_pool_analysis(
        self,
        stock_code: str,
        payload: Dict[str, Any],
        *,
        stock_name: str = '',
        model: str = '',
        source: str = 'user',
        report_id: int = 0,
    ) -> bool:
        """写入 / 刷新公共池里这只票的报告（payload 与 /history/{id} 详情同构）。"""
        code = str(stock_code or '').strip().upper()
        if not code:
            return False
        text = self._safe_json_dumps(payload)

        def _write(session: Session) -> bool:
            row = session.query(PoolAnalysis).filter(PoolAnalysis.stock_code == code).one_or_none()
            now = datetime.now()
            if row is None:
                row = PoolAnalysis(stock_code=code, generated_at=now)
                session.add(row)
            row.stock_name = (stock_name or row.stock_name or '')[:64]
            row.payload = text
            row.model = (model or '')[:64]
            row.source = (source or 'user')[:16]
            row.report_id = int(report_id or 0)
            row.generated_at = now
            row.updated_at = now
            return True

        try:
            return bool(self._run_write_transaction(f"pool_analysis[{code}]", _write))
        except Exception as exc:  # noqa: BLE001 - 写池失败绝不能影响分析主链路
            logger.warning("[pool] 写入公共池报告失败 %s: %s", code, exc)
            return False

    def get_pool_analysis(self, stock_code: str) -> Optional[Dict[str, Any]]:
        """读公共池里这只票的报告（无则 None）。

        查不到时按 ``pool_code_key`` 做一次**后缀归一**再试：池里可能存着 ``000333.SZ``
        这类历史回填代码，而调用方（榜单/行情/个股栏）给的是裸 6 位码，或反过来。
        不归一的话这部分池条目等于"写着却打不开"（2026-10-17 线上实测 52 行）。
        """
        code = str(stock_code or '').strip().upper()
        if not code:
            return None
        with self.get_session() as session:
            row = session.query(PoolAnalysis).filter(PoolAnalysis.stock_code == code).one_or_none()
            if row is None:
                bare = pool_code_key(code)
                if bare and bare != code:
                    # 调用方给的是带后缀的代码，池里存的是裸码
                    row = session.query(PoolAnalysis).filter(
                        PoolAnalysis.stock_code == bare
                    ).one_or_none()
                if row is None and bare:
                    # 调用方给的是裸码（或另一个后缀），池里存的是带后缀的
                    row = (
                        session.query(PoolAnalysis)
                        .filter(PoolAnalysis.stock_code.like(f"{bare}.%"))
                        .order_by(PoolAnalysis.generated_at.desc())
                        .first()
                    )
            if row is None:
                return None
            try:
                payload = json.loads(row.payload or "{}")
            except Exception:  # noqa: BLE001
                payload = {}
            return {
                "pool_id": int(row.id),
                "stock_code": row.stock_code,
                "stock_name": row.stock_name or "",
                "generated_at": row.generated_at.isoformat() if row.generated_at else None,
                "source": row.source or "",
                "model": row.model or "",
                "report": payload,
            }

    def pool_analysis_code_keys(self) -> List[str]:
        """池内代码的**规范化键**（``pool_code_key`` 去重后排序）。

        覆盖率要用它当分子：直接数行数会把同一只票的"裸码 + 带后缀"两行算两次
        （线上实测 284 行里 10 对重复），把覆盖率算虚高。
        """
        with self.get_session() as session:
            rows = session.query(PoolAnalysis.stock_code).all()
        return sorted({key for key in (pool_code_key(r[0]) for r in rows) if key})

    def pool_rows_missing_action(self, limit: int = 300) -> List[tuple[str, str]]:
        """池里还没补 action 的条目（code, payload JSON）——一次性回填用。

        卡面一致性补丁（2026-10-17）：老条目写池时还没有"从 advice 反推 action"这一步，
        这里把它们挑出来，回填时**只改 payload**（见 ``update_pool_analysis_payload``）。
        """
        cap = max(1, int(limit or 300))
        from sqlalchemy import func

        with self.get_session() as session:
            rows = (
                session.query(PoolAnalysis.stock_code, PoolAnalysis.payload)
                .filter(PoolAnalysis.payload.isnot(None))
                .filter(func.json_extract(PoolAnalysis.payload, "$.summary.action").is_(None))
                .order_by(PoolAnalysis.generated_at.desc(), PoolAnalysis.id.desc())
                .limit(cap)
                .all()
            )
        return [(str(code), str(payload or "{}")) for code, payload in rows]

    def update_pool_analysis_payload(self, stock_code: str, payload: Dict[str, Any]) -> bool:
        """只替换池条目的 payload，**保留 generated_at**。

        为什么不能复用 upsert：``upsert_pool_analysis`` 会把 generated_at 刷成 now ——
        回填修补会把一份旧报告伪装成"刚刚更新的新报告"，直接污染过期判定与覆盖率新鲜度。
        """
        code = str(stock_code or "").strip().upper()
        if not code:
            return False
        text = self._safe_json_dumps(payload)

        def _write(session: Session) -> bool:
            row = session.query(PoolAnalysis).filter(PoolAnalysis.stock_code == code).one_or_none()
            if row is None:
                return False
            row.payload = text
            row.updated_at = datetime.now()
            return True

        try:
            return bool(self._run_write_transaction(f"pool_analysis_payload[{code}]", _write))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[pool] 更新池 payload 失败 %s: %s", code, exc)
            return False

    def pool_analysis_stats(self) -> Dict[str, Any]:
        """公共池覆盖情况（预热进度看这个）。"""
        from sqlalchemy import func

        fresh_cut = datetime.now() - timedelta(hours=24)
        with self.get_session() as session:
            total = session.query(func.count(PoolAnalysis.id)).scalar() or 0
            fresh = (
                session.query(func.count(PoolAnalysis.id))
                .filter(PoolAnalysis.generated_at >= fresh_cut)
                .scalar()
                or 0
            )
            newest = session.query(func.max(PoolAnalysis.generated_at)).scalar()
            oldest = session.query(func.min(PoolAnalysis.generated_at)).scalar()
        return {
            "total": int(total),
            "fresh_24h": int(fresh),
            "newest_at": newest.isoformat() if newest else None,
            "oldest_at": oldest.isoformat() if oldest else None,
        }

    def list_pool_analysis(
        self,
        limit: int = 120,
        codes: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """公共池里的个股（最新在前）——「个股栏」把池报告并进列表时用。

        只取列表卡片要用的几个字段，而且**用 SQLite 的 json_extract 在库内取**：
        payload 每份 ~70KB（248 只就有 17MB），拉回 Python 再解析 200 条要 320ms+，
        库内取字段实测 90ms（2026-10-17 现场量过），也不用把十几 MB JSON 搬进内存。

        ``codes`` 是**额外的两路来源**（2026-10-17 用户诉求 ④）：池子会长大，"最新 N 只"
        窗口会越来越窄。前端会把「本账户看过的池报告」+「本账户自己有个股记录的代码」
        一起带上来，这里一并取回，按代码去重、仍按生成时间倒序 —— 于是
        **看过的 / 最新的 / 本账户有的** 三路都能在列表里拿到。
        """
        cap = max(1, int(limit or 120))
        wanted = []
        for raw in codes or []:
            code = str(raw or "").strip().upper()
            if code and code not in wanted:
                wanted.append(code)
        wanted = wanted[:400]        # 三路上限（看过的 + 本账户有记录的）
        from sqlalchemy import func

        field_map = {
            "report_type": "$.meta.report_type",
            "sentiment_score": "$.summary.sentiment_score",
            "operation_advice": "$.summary.operation_advice",
            "action": "$.summary.action",
            "action_label": "$.summary.action_label",
            "payload_name": "$.meta.stock_name",
            # 卡面一致：本账户个股栏卡片的「市场阶段」角标来自它，池卡片不能少
            "market_phase_summary": "$.meta.market_phase_summary",
        }
        columns = [
            PoolAnalysis.id,
            PoolAnalysis.stock_code,
            PoolAnalysis.stock_name,
            PoolAnalysis.generated_at,
            PoolAnalysis.source,
            PoolAnalysis.model,
            PoolAnalysis.report_id,
        ]
        with self.get_session() as session:
            try:
                rows = (
                    session.query(
                        *columns,
                        *(func.json_extract(PoolAnalysis.payload, path) for path in field_map.values()),
                    )
                    .order_by(PoolAnalysis.generated_at.desc(), PoolAnalysis.id.desc())
                    .limit(cap)
                    .all()
                )
                extra_rows = []
                if wanted:
                    extra_rows = (
                        session.query(
                            *columns,
                            *(func.json_extract(PoolAnalysis.payload, path) for path in field_map.values()),
                        )
                        .filter(PoolAnalysis.stock_code.in_(wanted))
                        .order_by(PoolAnalysis.generated_at.desc(), PoolAnalysis.id.desc())
                        .all()
                    )
            except Exception as exc:  # noqa: BLE001 - JSON1 不可用/payload 非 JSON：退回纯列查询
                logger.warning("[pool] 池列表字段提取失败，退回纯列查询: %s", exc)
                rows = (
                    session.query(*columns)
                    .order_by(PoolAnalysis.generated_at.desc(), PoolAnalysis.id.desc())
                    .limit(cap)
                    .all()
                )
                extra_rows = (
                    session.query(*columns).filter(PoolAnalysis.stock_code.in_(wanted)).all()
                    if wanted
                    else []
                )

        keys = list(field_map.keys())
        items: List[Dict[str, Any]] = []
        seen_codes: set = set()
        for row in list(rows) + list(extra_rows):
            values = list(row)
            extra = values[len(columns):]
            merged = dict(zip(keys, extra, strict=False))
            code_key = str(values[1] or "").strip().upper()
            if not code_key or code_key in seen_codes:
                continue      # 两路来源按代码去重（新鲜那份先出现，直接留它）
            seen_codes.add(code_key)
            phase = merged.get("market_phase_summary")
            if isinstance(phase, str):
                try:
                    phase = json.loads(phase)
                except Exception:  # noqa: BLE001 - 阶段文本坏了就当没有
                    phase = None
            items.append(
                {
                    "pool_id": int(values[0]),
                    "stock_code": values[1],
                    "stock_name": merged.get("payload_name") or values[2] or "",
                    "generated_at": values[3].isoformat() if values[3] else None,
                    "source": values[4] or "",
                    "model": values[5] or "",
                    "report_id": int(values[6] or 0),
                    "report_type": merged.get("report_type"),
                    "sentiment_score": merged.get("sentiment_score"),
                    "operation_advice": merged.get("operation_advice"),
                    "action": merged.get("action"),
                    "action_label": merged.get("action_label"),
                    "market_phase_summary": phase if isinstance(phase, dict) else None,
                }
            )
        return items

    def pool_analysis_stale_codes(self, codes: List[str], max_age_hours: float) -> List[str]:
        """在给定代码里挑出「池里没有 / 已过期」的那些，供预热任务按优先级补跑。

        两条口径要点（都是线上踩出来的）：
        · **按 ``pool_code_key`` 归一后比较**：池里存着 ``000333.SZ`` 这类历史回填代码，
          直接拿裸码 ``IN (...)`` 查会把它们当"池里没有"——每天重复补跑一遍，还会在池里
          多写一条裸码行（池表"同一只票两行"就是这么来的，覆盖率也因此在两个口径间漂移）。
        · **不再分批 IN**：旧实现用 ``IN (?, …×5373)`` 会撞 SQLite 999 绑定变量上限
          （2026-10-16 线上：预热接口 500、后台定时器每跳静默失败，池子一直爬不动）。
          现在一次性取回池内 ``(stock_code, generated_at)``（池表至多几千行），
          在 Python 里归一 + 取每只票最新一次写入判新鲜度。
        """
        normalized: List[str] = []
        for raw in codes or []:
            code = str(raw or "").strip().upper()
            if code and code not in normalized:
                normalized.append(code)
        if not normalized:
            return []
        cutoff = datetime.now() - timedelta(hours=float(max_age_hours))
        latest: Dict[str, datetime] = {}
        with self.get_session() as session:
            rows = session.query(PoolAnalysis.stock_code, PoolAnalysis.generated_at).all()
        for code, at in rows:
            key = pool_code_key(code)
            if not key or at is None:
                continue
            if key not in latest or at > latest[key]:
                latest[key] = at
        stale: List[str] = []
        for code in normalized:
            written_at = latest.get(pool_code_key(code))
            if written_at is None or written_at < cutoff:
                stale.append(code)
        return stale

    def save_analysis_history(
        self,
        result: Any,
        query_id: str,
        report_type: str,
        news_content: Optional[str],
        context_snapshot: Optional[Dict[str, Any]] = None,
        save_snapshot: bool = True
    ) -> int:
        """
        保存分析结果历史记录。

        Returns:
            新保存的 AnalysisHistory.id；保存失败返回 0。
        """
        if result is None:
            return 0

        sniper_points = self._extract_sniper_points(result)
        raw_result = self._build_raw_result(result)
        context_text = None
        if save_snapshot and context_snapshot is not None:
            context_text = self._safe_json_dumps(context_snapshot)

        try:
            def _write(session: Session) -> int:
                history = AnalysisHistory(
                    query_id=query_id,
                    code=result.code,
                    name=result.name,
                    report_type=report_type,
                    sentiment_score=result.sentiment_score,
                    operation_advice=result.operation_advice,
                    trend_prediction=result.trend_prediction,
                    analysis_summary=result.analysis_summary,
                    raw_result=self._safe_json_dumps(raw_result),
                    news_content=news_content,
                    context_snapshot=context_text,
                    ideal_buy=sniper_points.get("ideal_buy"),
                    secondary_buy=sniper_points.get("secondary_buy"),
                    stop_loss=sniper_points.get("stop_loss"),
                    take_profit=sniper_points.get("take_profit"),
                    created_at=datetime.now(),
                )
                session.add(history)
                session.flush()
                return int(history.id or 0)
            new_id = self._run_write_transaction(
                f"save_analysis_history[{result.code}]",
                _write,
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.error(f"保存分析历史失败: {e}")
            return 0

        # 写回公共池（跨用户共享）：任何账户点开这只票都能直接看到这份报告。
        # 放在这里是因为它是**所有分析产物**的唯一落库口；失败只记日志，绝不影响主链路。
        try:
            from src.services.pool_analysis_cache import cache_report_from_history

            cache_report_from_history(int(new_id or 0), source="user", db_manager=self)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[pool] 写回公共池失败（忽略）: %s", exc)
            try:
                from src.services.pool_analysis_cache import record_writeback_failure

                record_writeback_failure(
                    reason=f"hook_error: {type(exc).__name__}: {str(exc)[:120]}",
                    record_id=int(new_id or 0),
                )
            except Exception:  # noqa: BLE001
                pass
        return new_id

    def import_pool_analysis_to_history(
        self,
        stock_code: str,
        payload: Dict[str, Any],
        *,
        pool_id: int = 0,
        pool_generated_at: Optional[str] = None,
    ) -> int:
        """把公共池里那份报告**落成本账户的一条分析历史**（2026-10-17 用户诉求 ①）。

        口径（一句话）：一键把池里那份**照搬**进本账户 —— 不烧模型、秒回，之后它就和
        本账户自己跑出来的记录一样能看诊断、能删、能进个股栏。
        · `query_id = pool-import-<池行 id>`：同一条池报告重复导入**幂等**（直接返回已有 id）；
        · `raw_result` 里存整份 pool payload（详情端点据此还原报告结构），并记
          `pool_source_record_id` 与 `pool_imported_at` 便于追溯；
        · 想在本账户跑一份**新的**深度分析，仍然走「重新分析」（那条才烧模型）。
        """
        code = str(stock_code or "").strip().upper()
        if not code:
            return 0
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
        strategy = payload.get("strategy") if isinstance(payload.get("strategy"), dict) else {}

        def _f(value: Any) -> Optional[float]:
            try:
                return float(str(value).strip())
            except (TypeError, ValueError):
                return None

        query_id = f"pool-import-{int(pool_id) if pool_id else code}"
        raw_result = dict(payload)
        raw_result["query_id"] = query_id
        raw_result["pool_source_record_id"] = meta.get("pool_source_record_id")
        raw_result["pool_imported_at"] = datetime.now().isoformat(timespec="seconds")
        raw_result["pool_generated_at"] = pool_generated_at

        try:
            def _write(session: Session) -> int:
                existing = (
                    session.execute(
                        select(AnalysisHistory.id)
                        .where(
                            and_(
                                AnalysisHistory.query_id == query_id,
                                AnalysisHistory.code == code,
                            )
                        )
                        .order_by(desc(AnalysisHistory.id))
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                if existing:
                    return int(existing)
                history = AnalysisHistory(
                    query_id=query_id,
                    code=code,
                    name=str(meta.get("stock_name") or meta.get("stockName") or ""),
                    report_type=str(meta.get("report_type") or "detailed"),
                    sentiment_score=summary.get("sentiment_score"),
                    operation_advice=str(summary.get("operation_advice") or "")[:20],
                    trend_prediction=str(summary.get("trend_prediction") or "")[:50],
                    analysis_summary=str(summary.get("analysis_summary") or ""),
                    raw_result=self._safe_json_dumps(raw_result),
                    news_content=None,
                    context_snapshot=None,
                    ideal_buy=_f(strategy.get("ideal_buy")),
                    secondary_buy=_f(strategy.get("secondary_buy")),
                    stop_loss=_f(strategy.get("stop_loss")),
                    take_profit=_f(strategy.get("take_profit")),
                    created_at=datetime.now(),
                )
                session.add(history)
                session.flush()
                return int(history.id or 0)

            return int(self._run_write_transaction(f"pool_import[{code}]", _write) or 0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[pool] 池报告导入本账户失败 %s: %s", code, exc)
            return 0

    def update_analysis_history_diagnostics(
        self,
        *,
        query_id: str,
        code: Optional[str] = None,
        diagnostics: Optional[Dict[str, Any]] = None,
        notification_runs: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """
        更新已保存分析历史的运行诊断快照。

        通知结果通常在分析历史落库后才产生，因此这里仅补写
        context_snapshot.diagnostics，不改变报告正文或其它历史字段。
        """
        if not query_id or (diagnostics is None and not notification_runs):
            return 0

        try:
            def _write(session: Session) -> int:
                conditions = [AnalysisHistory.query_id == query_id]
                if code:
                    conditions.append(AnalysisHistory.code == code)

                # 排序键必须带 id 兜底：批量分析会在同一微秒写入多条 AnalysisHistory，
                # 仅按 created_at 排序时 limit(1) 取到哪一行未定义。而读侧
                # get_latest_analysis_history_id 已按 (created_at, id) 取最大 id 的行，
                # 两处序不一致会出现「写进去的 diagnostics」与「读出来的行」不是同一条。
                row = session.execute(
                    select(AnalysisHistory)
                    .where(and_(*conditions))
                    .order_by(desc(AnalysisHistory.created_at), desc(AnalysisHistory.id))
                    .limit(1)
                ).scalars().first()
                if row is None:
                    return 0

                context_snapshot: Dict[str, Any] = {}
                parsed_snapshot = safe_json_loads(row.context_snapshot, {})
                if isinstance(parsed_snapshot, dict):
                    context_snapshot = parsed_snapshot

                if diagnostics is not None:
                    context_snapshot["diagnostics"] = diagnostics
                else:
                    existing_diagnostics = context_snapshot.get("diagnostics")
                    if not isinstance(existing_diagnostics, dict):
                        existing_diagnostics = {
                            "query_id": query_id,
                            "stock_code": code,
                            "notification_runs": [],
                        }
                    runs = existing_diagnostics.get("notification_runs")
                    if not isinstance(runs, list):
                        runs = []
                    trace_id = existing_diagnostics.get("trace_id")
                    for run in notification_runs or []:
                        if isinstance(run, dict):
                            run_payload = dict(run)
                            if trace_id and not run_payload.get("trace_id"):
                                run_payload["trace_id"] = trace_id
                            runs.append(run_payload)
                    existing_diagnostics["notification_runs"] = runs
                    context_snapshot["diagnostics"] = existing_diagnostics
                row.context_snapshot = self._safe_json_dumps(context_snapshot)
                return 1

            return self._run_write_transaction(
                f"update_analysis_history_diagnostics[{query_id}:{code or '*'}]",
                _write,
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.warning(
                "更新分析历史诊断快照失败（fail-open）: query_id=%s code=%s err=%s",
                query_id,
                code,
                e,
            )
            return 0

    def get_analysis_history(
        self,
        code: Optional[str] = None,
        query_id: Optional[str] = None,
        days: int = 30,
        limit: int = 50,
        exclude_query_id: Optional[str] = None,
    ) -> List[AnalysisHistory]:
        """
        Query analysis history records.

        Notes:
        - If query_id is provided, perform exact lookup and ignore days window.
        - If query_id is not provided, apply days-based time filtering.
        - exclude_query_id: exclude records with this query_id (for history comparison).
        """
        cutoff_date = datetime.now() - timedelta(days=days)

        with self.get_session() as session:
            conditions = []

            if query_id:
                conditions.append(AnalysisHistory.query_id == query_id)
            else:
                conditions.append(AnalysisHistory.created_at >= cutoff_date)

            if code:
                conditions.append(AnalysisHistory.code == code)

            # exclude_query_id only applies when not doing exact lookup (query_id is None)
            if exclude_query_id and not query_id:
                conditions.append(AnalysisHistory.query_id != exclude_query_id)

            # 调用方普遍以 limit=1 取「最新一条」；并列时取到哪条未定义，
            # 而该结果被用于任务结果回退、告警可见性判断、兜底新闻选码。
            results = session.execute(
                select(AnalysisHistory)
                .where(and_(*conditions))
                .order_by(desc(AnalysisHistory.created_at), desc(AnalysisHistory.id))
                .limit(limit)
            ).scalars().all()

            return list(results)

    def get_latest_analysis_history_id(
        self,
        *,
        query_id: str,
        code: str,
        report_type: str,
    ) -> Optional[int]:
        """Return the latest matching history id for read-only lookups.

        P2 automatic DecisionSignal extraction receives the freshly saved id
        directly from ``save_analysis_history()`` and does not use this helper.
        """

        if not query_id or not code or not report_type:
            return None

        with self.get_session() as session:
            return session.execute(
                select(AnalysisHistory.id)
                .where(
                    AnalysisHistory.query_id == query_id,
                    AnalysisHistory.code == code,
                    AnalysisHistory.report_type == report_type,
                )
                .order_by(desc(AnalysisHistory.created_at), desc(AnalysisHistory.id))
                .limit(1)
            ).scalar_one_or_none()

    def get_analysis_history_paginated(
        self,
        code: Optional[Union[str, List[str]]] = None,
        report_type: Optional[str] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        offset: int = 0,
        limit: int = 20
    ) -> Tuple[List[AnalysisHistory], int]:
        """
        分页查询分析历史记录（带总数）
        
        Args:
            code: 股票代码筛选
            report_type: 报告类型筛选
            start_date: 开始日期（含）
            end_date: 结束日期（含）
            offset: 偏移量（跳过前 N 条）
            limit: 每页数量
            
        Returns:
            Tuple[List[AnalysisHistory], int]: (记录列表, 总数)
        """
        from sqlalchemy import func

        with self.get_session() as session:
            conditions = []

            if code:
                if isinstance(code, list):
                    codes = [c for c in code if c]
                    if codes:
                        conditions.append(AnalysisHistory.code.in_(codes))
                else:
                    conditions.append(AnalysisHistory.code == code)
            if report_type:
                conditions.append(AnalysisHistory.report_type == report_type)
            if start_date:
                # created_at >= start_date 00:00:00
                conditions.append(AnalysisHistory.created_at >= datetime.combine(start_date, datetime.min.time()))
            if end_date:
                # created_at < end_date+1 00:00:00 (即 <= end_date 23:59:59)
                conditions.append(AnalysisHistory.created_at < datetime.combine(end_date + timedelta(days=1), datetime.min.time()))

            # 构建 where 子句
            where_clause = and_(*conditions) if conditions else True

            # 查询总数
            total_query = select(func.count(AnalysisHistory.id)).where(where_clause)
            total = session.execute(total_query).scalar() or 0

            # 查询分页数据
            from sqlalchemy.orm import defer
            data_query = (
                select(AnalysisHistory)
                .where(where_clause)
                .options(
                    # 列表消费方在会话关闭后读取 raw_result / analysis_summary，
                    # 这两列不能 defer（否则 DetachedInstanceError）；news_content 列表不读，保留延迟加载。
                    defer(AnalysisHistory.news_content)
                )
                # offset 分页必须配全序排序键：created_at 并列组跨越页边界时，
                # 相邻页会重复返回同一条、或某条记录从未出现（翻页重复/漏行）。
                .order_by(desc(AnalysisHistory.created_at), desc(AnalysisHistory.id))
                .offset(offset)
                .limit(limit)
            )
            results = session.execute(data_query).scalars().all()

            return list(results), total

    # SQLite 单条语句的绑定变量上限是 999；线上个股栏一次会带 1500+ 个代码变体，
    # 直接 in_() 会抛 "too many SQL variables"。按 500 一批分片统计后合并计数。
    _COUNT_CODES_BATCH = 500

    def count_analysis_history_by_codes(self, codes: List[str]) -> Dict[str, int]:
        """批量统计各 code（含变体）的历史记录条数。

        ``/history/stocks`` 原先对每只股票各跑一次 ``get_analysis_history_paginated``
        只为拿总数（每只 2 条 SQL + 一次会话），200 只就是数百次查询，把首页个股栏
        拖到 10s 级。改成一次 GROUP BY 后由调用方按股票累加变体条数。
        """
        from sqlalchemy import func

        cleaned = sorted({str(code).strip() for code in codes if str(code or "").strip()})
        if not cleaned:
            return {}
        batch_size = max(1, int(self._COUNT_CODES_BATCH))
        counts: Dict[str, int] = {}
        with self.get_session() as session:
            for start in range(0, len(cleaned), batch_size):
                batch = cleaned[start:start + batch_size]
                rows = session.execute(
                    select(AnalysisHistory.code, func.count(AnalysisHistory.id))
                    .where(AnalysisHistory.code.in_(batch))
                    .group_by(AnalysisHistory.code)
                ).all()
                for code, count in rows:
                    if code:
                        key = str(code)
                        counts[key] = counts.get(key, 0) + int(count)
        return counts

    def get_analysis_history_by_id(self, record_id: int) -> Optional[AnalysisHistory]:
        """
        根据数据库主键 ID 查询单条分析历史记录
        
        由于 query_id 可能重复（批量分析时多条记录共享同一 query_id），
        使用主键 ID 确保精确查询唯一记录。
        
        Args:
            record_id: 分析历史记录的主键 ID
            
        Returns:
            AnalysisHistory 对象，不存在返回 None
        """
        with self.get_session() as session:
            result = session.execute(
                select(AnalysisHistory).where(AnalysisHistory.id == record_id)
            ).scalars().first()
            return result

    def delete_analysis_history_records(self, record_ids: List[int]) -> int:
        """
        删除指定的分析历史记录。

        同时清理依赖这些历史记录的回测结果和分析来源决策信号，避免
        依赖历史记录的派生数据残留。DecisionSignal 的 source_report_id
        允许弱引用，因此这里只清理 source_type=analysis 的真实历史绑定信号。

        Args:
            record_ids: 要删除的历史记录主键 ID 列表

        Returns:
            实际删除的历史记录数量
        """
        ids = sorted({int(record_id) for record_id in record_ids if record_id is not None})
        if not ids:
            return 0

        with self.session_scope() as session:
            existing_ids = sorted(
                session.execute(
                    select(AnalysisHistory.id).where(AnalysisHistory.id.in_(ids))
                ).scalars().all()
            )
            if not existing_ids:
                return 0

            linked_signal_ids = sorted(
                session.execute(
                    select(DecisionSignalRecord.id).where(
                        and_(
                            DecisionSignalRecord.source_type == "analysis",
                            DecisionSignalRecord.source_report_id.in_(existing_ids),
                        )
                    )
                ).scalars().all()
            )
            if linked_signal_ids:
                session.execute(
                    delete(DecisionSignalOutcomeRecord).where(
                        DecisionSignalOutcomeRecord.signal_id.in_(linked_signal_ids)
                    )
                )
                session.execute(
                    delete(DecisionSignalFeedbackRecord).where(
                        DecisionSignalFeedbackRecord.signal_id.in_(linked_signal_ids)
                    )
                )
                session.execute(
                    delete(DecisionSignalRecord).where(DecisionSignalRecord.id.in_(linked_signal_ids))
                )
            session.execute(
                delete(BacktestResult).where(BacktestResult.analysis_history_id.in_(existing_ids))
            )
            result = session.execute(
                delete(AnalysisHistory).where(AnalysisHistory.id.in_(existing_ids))
            )
            return result.rowcount or 0

    def get_analysis_history_max_id(self) -> int:
        """历史记录的最大主键（空表返回 0）。

        仅供只读列表缓存做「数据版本」判定：新记录入库会推高 ``MAX(id)``，
        让 ``/history/stocks`` 的缓存 key 自然失效，而不必等 TTL 到期。
        走主键索引，代价远小于列表本身的聚合查询。
        """
        with self.get_session() as session:
            value = session.execute(select(func.max(AnalysisHistory.id))).scalar()
        return int(value or 0)

    def get_distinct_stocks_from_history(
        self,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: int = 200,
        include_market_review: bool = False,
    ) -> List[AnalysisHistory]:
        """
        获取历史记录中的不重复股票列表，每只股票取最新一条记录。

        使用子查询按 code 分组取 MAX(id)，再 JOIN 回查完整记录。
        默认排除大盘复盘，避免混入普通个股栏。

        Args:
            start_date: 开始日期
            end_date: 结束日期
            limit: 最大返回数量
            include_market_review: 是否包含大盘复盘记录

        Returns:
            每条股票最新一条 AnalysisHistory 记录列表
        """
        with self.get_session() as session:
            subq = (
                select(
                    AnalysisHistory.code,
                    func.max(AnalysisHistory.id).label("max_id"),
                )
            )
            if start_date:
                subq = subq.where(
                    AnalysisHistory.created_at >= datetime.combine(start_date, datetime.min.time())
                )
            if end_date:
                subq = subq.where(
                    AnalysisHistory.created_at < datetime.combine(end_date + timedelta(days=1), datetime.min.time())
                )
            if not include_market_review:
                subq = subq.where(
                    and_(
                        AnalysisHistory.code != "MARKET",
                        or_(
                            AnalysisHistory.report_type.is_(None),
                            AnalysisHistory.report_type != "market_review",
                        ),
                    )
                )
            subq = subq.group_by(AnalysisHistory.code).subquery()

            # 只投影个股栏真正消费的列：
            # ``context_snapshot`` 平均 73KB/条（500 条 ≈ 35MB），整列拉回来要 3.5~4s，
            # 而调用方只读其中的 ``market_phase_summary``。改成库内 json_extract 后
            # 单次查询降到百毫秒级；``raw_result``（平均 8.5KB）仍需整列给动作/模型字段。
            #
            # 注意：历史上有 3 条记录的 context_snapshot 是被截断的非法 JSON（如 id 6044），
            # SQLite 的 json_extract 遇到它会直接抛 "malformed JSON" 让整条查询失败
            # （limit=500 的个股栏因此整页报错）。用 json_valid 先判合法，非法行退化为
            # 无阶段摘要，与「该字段缺失」的既有语义一致。
            rows = session.execute(
                select(
                    AnalysisHistory.id,
                    AnalysisHistory.code,
                    AnalysisHistory.name,
                    AnalysisHistory.report_type,
                    AnalysisHistory.sentiment_score,
                    AnalysisHistory.operation_advice,
                    AnalysisHistory.created_at,
                    AnalysisHistory.raw_result,
                    case(
                        (
                            func.json_valid(AnalysisHistory.context_snapshot) == 1,
                            func.json_extract(
                                AnalysisHistory.context_snapshot,
                                "$.market_phase_summary",
                            ),
                        ),
                        else_=None,
                    ).label("market_phase_summary"),
                )
                .join(subq, AnalysisHistory.id == subq.c.max_id)
                .order_by(
                    desc(AnalysisHistory.created_at),
                )
                .limit(limit)
            ).all()

            records: List[Any] = []
            for row in rows:
                phase_summary = safe_json_loads(getattr(row, "market_phase_summary", None))
                records.append(
                    SimpleNamespace(
                        id=row.id,
                        code=row.code,
                        name=row.name,
                        report_type=row.report_type,
                        sentiment_score=row.sentiment_score,
                        operation_advice=row.operation_advice,
                        created_at=row.created_at,
                        raw_result=row.raw_result,
                        context_snapshot=(
                            {"market_phase_summary": phase_summary}
                            if isinstance(phase_summary, dict)
                            else None
                        ),
                    )
                )
            return records

    def get_latest_analysis_by_query_id(
        self,
        query_id: str,
        *,
        code: Optional[str] = None,
        report_type: Optional[str] = None,
    ) -> Optional[AnalysisHistory]:
        """
        根据 query_id 查询最新一条分析历史记录

        query_id 在批量分析时可能重复，故返回最近创建的一条。

        Args:
            query_id: 分析记录关联的 query_id
            code: 可选股票代码过滤，用于区分同一 query_id 下的 MARKET 与个股记录
            report_type: 可选报告类型过滤

        Returns:
            AnalysisHistory 对象，不存在返回 None
        """
        with self.get_session() as session:
            conditions = [AnalysisHistory.query_id == query_id]
            if code:
                conditions.append(AnalysisHistory.code == code)
            if report_type:
                conditions.append(AnalysisHistory.report_type == report_type)

            # 本方法 docstring 已写明 query_id 在批量分析时可能重复，
            # 正是 created_at 并列的高发场景，必须补 id 兜底才确定取到「最近创建」的那条。
            result = session.execute(
                select(AnalysisHistory)
                .where(and_(*conditions))
                .order_by(desc(AnalysisHistory.created_at), desc(AnalysisHistory.id))
                .limit(1)
            ).scalars().first()
            return result

    def add_tracked_prediction(
        self,
        code: str,
        name: str,
        prediction_price: float,
        prediction_score: float,
        short_term_prediction: str,
        mid_term_prediction: str,
        reason: str,
        screening_tag: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> TrackedPrediction:
        """
        添加预测追踪记录
        """
        with self.get_session() as session:
            # 判断是否已经存在当天的追踪记录
            today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
            existing = session.query(TrackedPrediction).filter(
                TrackedPrediction.code == code,
                TrackedPrediction.prediction_date >= today_start
            ).first()

            if existing:
                return existing

            record = TrackedPrediction(
                code=code,
                name=name,
                prediction_price=prediction_price,
                prediction_score=prediction_score,
                short_term_prediction=short_term_prediction,
                mid_term_prediction=mid_term_prediction,
                reason=reason,
                screening_tag=screening_tag,
                payload=json.dumps(payload or {}, ensure_ascii=False, default=str),
            )
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def delete_tracked_prediction(self, prediction_id: int) -> bool:
        """
        删除指定的预测追踪记录
        """
        with self.get_session() as session:
            record = session.query(TrackedPrediction).filter(TrackedPrediction.id == prediction_id).first()
            if record:
                session.delete(record)
                session.commit()
                return True
            return False

    def delete_tracked_predictions_by_code(self, code: str) -> int:
        """
        删除指定股票代码的全部预测追踪记录，返回删除行数。

        DOCK 按代码去重只展示最新一条，同代码的历史行仍在表里；只删单条 id 后
        刷新就会「长回来」。这里按规范化代码（忽略 .SH/.SZ/.BJ/.HK 后缀与大小写）
        一次性清理，幂等：没有匹配记录时返回 0。
        """
        normalized = (code or "").strip().upper()
        for suffix in (".SH", ".SZ", ".BJ", ".HK"):
            if normalized.endswith(suffix):
                normalized = normalized[: -len(suffix)]
                break
        if not normalized:
            return 0

        candidates = [
            normalized,
            f"{normalized}.SH",
            f"{normalized}.SZ",
            f"{normalized}.BJ",
            f"{normalized}.HK",
        ]
        with self.get_session() as session:
            records = session.query(TrackedPrediction).filter(
                func.upper(TrackedPrediction.code).in_(candidates)
            ).all()
            for record in records:
                session.delete(record)
            session.commit()
            return len(records)

    def delete_all_tracked_predictions(self) -> int:
        """
        清空预测追踪表，返回删除行数（DOCK「一键清空」用）。
        """
        with self.get_session() as session:
            records = session.query(TrackedPrediction).all()
            for record in records:
                session.delete(record)
            session.commit()
            return len(records)

    def get_tracked_predictions(self, limit: int = 50) -> List[Dict[str, Any]]:
        """
        获取预测追踪记录列表
        """
        with self.get_session() as session:
            # prediction_date 是**日期**粒度，同一天的预测天然共享同值，不补 id 兜底时
            # LIMIT 截断的成员不确定：批量对账用 limit=500，边界外的同日预测永远不会被
            # 验证（状态长期停在 pending）；单条接口用同一列表查找，落在边界外会误报 404。
            records = session.query(TrackedPrediction).order_by(
                desc(TrackedPrediction.prediction_date),
                desc(TrackedPrediction.id),
            ).limit(limit).all()
            return [r.to_dict() for r in records]

    def update_tracked_prediction_verification(self, prediction_id: int, hit_status: str, verification_price: float) -> Optional[TrackedPrediction]:
        with self.get_session() as session:
            record = session.query(TrackedPrediction).filter(TrackedPrediction.id == prediction_id).first()
            if not record:
                return None
            record.is_verified = True
            record.verification_date = datetime.now()
            record.verification_price = verification_price
            record.hit_status = hit_status
            session.commit()
            session.refresh(record)
            return record

    def update_tracked_prediction_secondary_eval(self, prediction_id: int, secondary_status: str, eval_price: float) -> Optional[TrackedPrediction]:
        with self.get_session() as session:
            record = session.query(TrackedPrediction).filter(TrackedPrediction.id == prediction_id).first()
            if not record:
                return None
            record.secondary_eval_date = datetime.now()
            record.secondary_eval_price = eval_price
            record.secondary_status = secondary_status
            session.commit()
            session.refresh(record)
            return record

    def update_tracked_prediction_payload(
        self,
        prediction_id: int,
        payload: Dict[str, Any],
    ) -> Optional[TrackedPrediction]:
        """覆盖结构化预测/验证快照。"""
        with self.get_session() as session:
            record = session.query(TrackedPrediction).filter(TrackedPrediction.id == prediction_id).first()
            if not record:
                return None
            record.payload = json.dumps(payload or {}, ensure_ascii=False, default=str)
            session.commit()
            session.refresh(record)
            return record

    def get_data_range(
        self,
        code: str,
        start_date: date,
        end_date: date
    ) -> List[StockDaily]:
        """
        获取指定日期范围的数据
        
        Args:
            code: 股票代码
            start_date: 开始日期
            end_date: 结束日期
            
        Returns:
            StockDaily 对象列表
        """
        with self.get_session() as session:
            results = session.execute(
                select(StockDaily)
                .where(
                    and_(
                        StockDaily.code == code,
                        StockDaily.date >= start_date,
                        StockDaily.date <= end_date
                    )
                )
                .order_by(StockDaily.date)
            ).scalars().all()

            return list(results)

    def save_daily_data(
        self,
        df: pd.DataFrame,
        code: str,
        data_source: str = "Unknown"
    ) -> int:
        """
        保存日线数据到数据库
        
        策略：
        - 按 `(code, date)` 做批量 UPSERT，已存在记录会覆盖更新
        - 同一批次内若存在重复日期，以最后一条记录为准
        - SQLite 分支按 chunk 写入以避免绑定参数上限
        
        Args:
            df: 包含日线数据的 DataFrame
            code: 股票代码
            data_source: 数据来源名称
            
        Returns:
            本次实际新增的记录数（不含更新）
        """
        if df is None or df.empty:
            logger.warning(f"保存数据为空，跳过 {code}")
            return 0

        now = datetime.now()
        records_by_date: Dict[date, Dict[str, Any]] = {}
        for row in df.to_dict(orient='records'):
            row_date = self._normalize_daily_date(row.get('date'))
            records_by_date[row_date] = {
                'code': code,
                'date': row_date,
                'open': self._normalize_sql_value(row.get('open')),
                'high': self._normalize_sql_value(row.get('high')),
                'low': self._normalize_sql_value(row.get('low')),
                'close': self._normalize_sql_value(row.get('close')),
                'volume': self._normalize_sql_value(row.get('volume')),
                'amount': self._normalize_sql_value(row.get('amount')),
                'pct_chg': self._normalize_sql_value(row.get('pct_chg')),
                'ma5': self._normalize_sql_value(row.get('ma5')),
                'ma10': self._normalize_sql_value(row.get('ma10')),
                'ma20': self._normalize_sql_value(row.get('ma20')),
                'volume_ratio': self._normalize_sql_value(row.get('volume_ratio')),
                'data_source': data_source,
                'created_at': now,
                'updated_at': now,
            }

        if not records_by_date:
            return 0

        records = list(records_by_date.values())
        batch_dates = list(records_by_date.keys())

        def _write(session: Session) -> int:
            if self._is_sqlite_engine:
                # SQLite has a per-statement bind-parameter limit (commonly 999).
                # Each record has ~15 columns, so chunk upserts to stay within bounds.
                _SQLITE_CHUNK = 50
                # `_run_write_transaction()` opens SQLite writes with
                # `BEGIN IMMEDIATE`, so existence checks and upsert execute
                # within one stable write window.
                existing_dates = set()
                _COUNT_CHUNK = 500
                for j in range(0, len(batch_dates), _COUNT_CHUNK):
                    chunk_dates = batch_dates[j : j + _COUNT_CHUNK]
                    if not chunk_dates:
                        continue
                    existing_dates.update(
                        session.execute(
                            select(StockDaily.date).where(
                                and_(
                                    StockDaily.code == code,
                                    StockDaily.date.in_(chunk_dates),
                                )
                            )
                        ).scalars().all()
                    )
                new_records = [
                    record for record in records if record['date'] not in existing_dates
                ]
                for i in range(0, len(records), _SQLITE_CHUNK):
                    chunk = records[i : i + _SQLITE_CHUNK]
                    stmt = sqlite_insert(StockDaily).values(chunk)
                    excluded = stmt.excluded
                    session.execute(
                        stmt.on_conflict_do_update(
                            index_elements=['code', 'date'],
                            set_={
                                'open': excluded.open,
                                'high': excluded.high,
                                'low': excluded.low,
                                'close': excluded.close,
                                'volume': excluded.volume,
                                'amount': excluded.amount,
                                'pct_chg': excluded.pct_chg,
                                'ma5': excluded.ma5,
                                'ma10': excluded.ma10,
                                'ma20': excluded.ma20,
                                'volume_ratio': excluded.volume_ratio,
                                'data_source': excluded.data_source,
                                'updated_at': excluded.updated_at,
                            },
                        )
                    )
                return len(new_records)
            else:
                existing_rows = {
                    row.date: row
                    for row in session.execute(
                        select(StockDaily).where(
                            and_(
                                StockDaily.code == code,
                                StockDaily.date.in_(batch_dates),
                            )
                        )
                    ).scalars().all()
                }
                new_count = 0
                for record in records:
                    existing = existing_rows.get(record['date'])
                    if existing is None:
                        session.add(StockDaily(**record))
                        new_count += 1
                        continue
                    existing.open = record['open']
                    existing.high = record['high']
                    existing.low = record['low']
                    existing.close = record['close']
                    existing.volume = record['volume']
                    existing.amount = record['amount']
                    existing.pct_chg = record['pct_chg']
                    existing.ma5 = record['ma5']
                    existing.ma10 = record['ma10']
                    existing.ma20 = record['ma20']
                    existing.volume_ratio = record['volume_ratio']
                    existing.data_source = record['data_source']
                    existing.updated_at = record['updated_at']
                return new_count

        try:
            saved_count = self._run_write_transaction(
                f"save_daily_data[{code}]",
                _write,
            )
            logger.info(f"保存 {code} 数据成功，新增 {saved_count} 条")
            return saved_count
        except Exception as e:
            logger.error(f"保存 {code} 数据失败: {e}")
            raise

    def get_analysis_context(
        self,
        code: str,
        target_date: Optional[date] = None
    ) -> Optional[Dict[str, Any]]:
        """
        获取分析所需的上下文数据
        
        返回今日数据 + 昨日数据的对比信息
        
        Args:
            code: 股票代码
            target_date: 目标日期（默认今天）
            
        Returns:
            包含今日数据、昨日对比等信息的字典
        """
        if target_date is None:
            target_date = date.today()
        # 注意：尽管入参提供了 target_date，但当前实现实际使用的是“最新两天数据”（get_latest_data），
        # 并不会按 target_date 精确取当日/前一交易日的上下文。
        # 因此若未来需要支持“按历史某天复盘/重算”的可解释性，这里需要调整。
        # 该行为目前保留（按需求不改逻辑）。

        # 获取最近2天数据
        recent_data = self.get_latest_data(code, days=2)

        if not recent_data:
            logger.warning(f"未找到 {code} 的数据")
            return None

        today_data = recent_data[0]
        yesterday_data = recent_data[1] if len(recent_data) > 1 else None

        context = {
            'code': code,
            'date': today_data.date.isoformat(),
            'today': today_data.to_dict(),
        }

        if yesterday_data:
            context['yesterday'] = yesterday_data.to_dict()

            # 计算相比昨日的变化
            if yesterday_data.volume and yesterday_data.volume > 0:
                context['volume_change_ratio'] = round(
                    today_data.volume / yesterday_data.volume, 2
                )

            if yesterday_data.close and yesterday_data.close > 0:
                context['price_change_ratio'] = round(
                    (today_data.close - yesterday_data.close) / yesterday_data.close * 100, 2
                )

            # 均线形态判断
            context['ma_status'] = self._analyze_ma_status(today_data)

        return context

    def _analyze_ma_status(self, data: StockDaily) -> str:
        """
        分析均线形态
        
        判断条件：
        - 多头排列：close > ma5 > ma10 > ma20
        - 空头排列：close < ma5 < ma10 < ma20
        - 震荡整理：其他情况
        """
        # 注意：这里的均线形态判断基于“close/ma5/ma10/ma20”静态比较，
        # 未考虑均线拐点、斜率、或不同数据源复权口径差异。
        # 该行为目前保留（按需求不改逻辑）。
        close = data.close or 0
        ma5 = data.ma5 or 0
        ma10 = data.ma10 or 0
        ma20 = data.ma20 or 0

        if close > ma5 > ma10 > ma20 > 0:
            return "多头排列 📈"
        elif close < ma5 < ma10 < ma20 and ma20 > 0:
            return "空头排列 📉"
        elif close > ma5 and ma5 > ma10:
            return "短期向好 🔼"
        elif close < ma5 and ma5 < ma10:
            return "短期走弱 🔽"
        else:
            return "震荡整理 ↔️"

    @staticmethod
    def _parse_published_date(value: Optional[str]) -> Optional[datetime]:
        """
        解析发布时间字符串（失败返回 None）
        """
        if not value:
            return None

        if isinstance(value, datetime):
            return value

        text = str(value).strip()
        if not text:
            return None

        # 优先尝试 ISO 格式
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            pass

        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
            "%Y/%m/%d",
        ):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue

        return None

    @staticmethod
    def _safe_json_dumps(data: Any) -> str:
        """
        安全序列化为 JSON 字符串
        """
        try:
            return json.dumps(data, ensure_ascii=False, default=str)
        except Exception as exc:  # 审计 H3：序列化降级留痕  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
            logger.debug("JSON 序列化失败（降级为 str）: %s", exc)
            return json.dumps(str(data), ensure_ascii=False)

    @staticmethod
    def _build_raw_result(result: Any) -> Dict[str, Any]:
        """
        生成完整分析结果字典
        """
        data = result.to_dict() if hasattr(result, "to_dict") else {}
        data.update({
            'data_sources': getattr(result, 'data_sources', ''),
            'raw_response': getattr(result, 'raw_response', None),
        })
        return data

    @staticmethod
    def _parse_sniper_value(value: Any) -> Optional[float]:
        return parse_sniper_value(value)

    def _extract_sniper_points(self, result: Any) -> Dict[str, Optional[float]]:
        """Extract normalized sniper point values from an AnalysisResult."""

        return extract_sniper_points(result)

    @staticmethod
    def _build_fallback_url_key(
        code: str,
        title: str,
        source: str,
        published_date: Optional[datetime]
    ) -> str:
        """
        生成无 URL 时的去重键（确保稳定且较短）
        """
        date_str = published_date.isoformat() if published_date else ""
        raw_key = f"{code}|{title}|{source}|{date_str}"
        digest = hashlib.md5(raw_key.encode("utf-8")).hexdigest()
        return f"no-url:{code}:{digest}"

    def save_conversation_message(self, session_id: str, role: str, content: str) -> int:
        """
        保存 Agent 对话消息
        """
        with self.session_scope() as session:
            msg = ConversationMessage(
                session_id=session_id,
                role=role,
                content=content
            )
            session.add(msg)
            session.flush()
            return int(msg.id)

    def get_conversation_history(self, session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        """
        获取 Agent 对话历史
        """
        with self.session_scope() as session:
            stmt = select(ConversationMessage).filter(
                ConversationMessage.session_id == session_id
            ).order_by(
                ConversationMessage.created_at.desc(), ConversationMessage.id.desc()
            ).limit(limit)
            messages = session.execute(stmt).scalars().all()

            # 倒序返回，保证时间顺序。
            # 排序键必须带 id 兜底：连续写入的两条消息可能落在**同一微秒**（实测 created_at
            # 完全相同），此时仅按 created_at 排序，SQLite 对并列行的返回顺序未定义，
            # reversed() 之后顺序会随机颠倒。
            return [{"role": msg.role, "content": msg.content} for msg in reversed(messages)]

    def get_visible_conversation_messages(self, session_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Return visible user/assistant conversation messages in chronological order."""
        with self.session_scope() as session:
            stmt = (
                select(ConversationMessage)
                .where(
                    and_(
                        ConversationMessage.session_id == session_id,
                        ConversationMessage.role.in_(["user", "assistant"]),
                    )
                )
                .order_by(ConversationMessage.created_at, ConversationMessage.id)
            )
            if limit is not None:
                stmt = (
                    stmt.order_by(None)
                    .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
                    .limit(limit)
                )
            messages = session.execute(stmt).scalars().all()
            if limit is not None:
                messages = list(reversed(messages))
            return [
                {
                    "id": msg.id,
                    "role": msg.role,
                    "content": msg.content,
                    "created_at": msg.created_at,
                }
                for msg in messages
                if msg.content
            ]

    def get_conversation_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Return the rolling summary for a conversation session, if present."""
        with self.session_scope() as session:
            stmt = select(ConversationSummary).where(
                ConversationSummary.session_id == session_id
            )
            row = session.execute(stmt).scalar_one_or_none()
            if row is None:
                return None
            return {
                "id": row.id,
                "session_id": row.session_id,
                "summary": row.summary,
                "covered_message_id": row.covered_message_id,
                "source_message_count": row.source_message_count,
                "estimated_tokens": row.estimated_tokens,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }

    def save_agent_provider_turn(
        self,
        *,
        session_id: str,
        run_id: str,
        provider: str,
        model: str,
        anchor_user_message_id: int,
        anchor_assistant_message_id: int,
        messages: List[Dict[str, Any]],
        contains_reasoning: bool,
        contains_tool_calls: bool,
        contains_thinking_blocks: bool,
        must_roundtrip: bool,
        estimated_tokens: int,
    ) -> int:
        """Persist one provider protocol trace and enforce per-model retention."""
        with self.session_scope() as session:
            row = AgentProviderTurn(
                session_id=session_id,
                run_id=run_id,
                provider=provider,
                model=model,
                anchor_user_message_id=int(anchor_user_message_id or 0),
                anchor_assistant_message_id=int(anchor_assistant_message_id or 0),
                messages_json=json.dumps(messages or [], ensure_ascii=False, default=str),
                contains_reasoning=bool(contains_reasoning),
                contains_tool_calls=bool(contains_tool_calls),
                contains_thinking_blocks=bool(contains_thinking_blocks),
                must_roundtrip=bool(must_roundtrip),
                estimated_tokens=int(estimated_tokens or 0),
            )
            session.add(row)
            session.flush()
            row_id = int(row.id)
            if row.must_roundtrip:
                self._trim_agent_provider_turns(
                    session=session,
                    session_id=session_id,
                    provider=provider,
                    model=model,
                    keep=PROVIDER_TRACE_RETENTION_LIMIT,
                )
            return row_id

    def get_agent_provider_turns(
        self,
        session_id: str,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        must_roundtrip_only: bool = True,
    ) -> List[Dict[str, Any]]:
        """Return provider trace turns in chronological order."""
        with self.session_scope() as session:
            conditions = [AgentProviderTurn.session_id == session_id]
            if provider:
                conditions.append(AgentProviderTurn.provider == provider)
            if model:
                conditions.append(AgentProviderTurn.model == model)
            if must_roundtrip_only:
                conditions.append(AgentProviderTurn.must_roundtrip.is_(True))
            stmt = (
                select(AgentProviderTurn)
                .where(and_(*conditions))
                .order_by(AgentProviderTurn.created_at, AgentProviderTurn.id)
            )
            rows = session.execute(stmt).scalars().all()
            result = []
            for row in rows:
                try:
                    messages = json.loads(row.messages_json or "[]")
                except json.JSONDecodeError as exc:
                    logger.warning(
                        "Invalid provider trace messages_json skipped for session %s turn %s: %s",
                        row.session_id,
                        row.id,
                        exc,
                    )
                    messages = []
                result.append({
                    "id": row.id,
                    "session_id": row.session_id,
                    "run_id": row.run_id,
                    "provider": row.provider,
                    "model": row.model,
                    "anchor_user_message_id": row.anchor_user_message_id,
                    "anchor_assistant_message_id": row.anchor_assistant_message_id,
                    "messages": messages if isinstance(messages, list) else [],
                    "messages_json": row.messages_json,
                    "contains_reasoning": row.contains_reasoning,
                    "contains_tool_calls": row.contains_tool_calls,
                    "contains_thinking_blocks": row.contains_thinking_blocks,
                    "must_roundtrip": row.must_roundtrip,
                    "estimated_tokens": row.estimated_tokens,
                    "created_at": row.created_at,
                })
            return result

    def _trim_agent_provider_turns(
        self,
        *,
        session: Session,
        session_id: str,
        provider: str,
        model: str,
        keep: int,
    ) -> int:
        old_ids_stmt = (
            select(AgentProviderTurn.id)
            .where(
                and_(
                    AgentProviderTurn.session_id == session_id,
                    AgentProviderTurn.provider == provider,
                    AgentProviderTurn.model == model,
                    AgentProviderTurn.must_roundtrip.is_(True),
                )
            )
            .order_by(AgentProviderTurn.created_at.desc(), AgentProviderTurn.id.desc())
            .offset(max(0, int(keep)))
        )
        old_ids = list(session.execute(old_ids_stmt).scalars().all())
        if not old_ids:
            return 0
        result = session.execute(
            delete(AgentProviderTurn).where(AgentProviderTurn.id.in_(old_ids))
        )
        return int(result.rowcount or 0)

    def upsert_conversation_summary(
        self,
        session_id: str,
        summary: str,
        covered_message_id: int,
        source_message_count: int,
        estimated_tokens: int,
    ) -> None:
        """Create or update the rolling summary for a conversation session."""
        with self.session_scope() as session:
            now = datetime.now()
            values = {
                "session_id": session_id,
                "summary": summary,
                "covered_message_id": int(covered_message_id or 0),
                "source_message_count": int(source_message_count or 0),
                "estimated_tokens": int(estimated_tokens or 0),
                "updated_at": now,
            }
            stmt = sqlite_insert(ConversationSummary).values(**values)
            session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["session_id"],
                    set_=values,
                )
            )

    def conversation_session_exists(self, session_id: str) -> bool:
        """Return True when at least one message exists for the given session."""
        with self.session_scope() as session:
            stmt = (
                select(ConversationMessage.id)
                .where(ConversationMessage.session_id == session_id)
                .limit(1)
            )
            return session.execute(stmt).scalar() is not None

    def get_chat_sessions(
        self,
        limit: int = 50,
        session_prefix: Optional[str] = None,
        extra_session_ids: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        获取聊天会话列表（从 conversation_messages 聚合）

        Args:
            limit: Maximum number of sessions to return.
            session_prefix: If provided, only return sessions whose session_id
                starts with this prefix.  Used for per-user isolation (e.g.
                ``"telegram_12345"``).
            extra_session_ids: Optional exact session ids to include in
                addition to the scoped prefix.

        Returns:
            按最近活跃时间倒序的会话列表，每条包含 session_id, title, message_count, last_active
        """
        from sqlalchemy import func

        with self.session_scope() as session:
            normalized_prefix = None
            if session_prefix:
                normalized_prefix = session_prefix if session_prefix.endswith(":") else f"{session_prefix}:"
            exact_ids = [sid for sid in (extra_session_ids or []) if sid]

            # 聚合每个 session 的消息数和最后活跃时间
            base = (
                select(
                    ConversationMessage.session_id,
                    func.count(ConversationMessage.id).label("message_count"),
                    func.min(ConversationMessage.created_at).label("created_at"),
                    func.max(ConversationMessage.created_at).label("last_active"),
                )
            )
            conditions = []
            if normalized_prefix:
                conditions.append(ConversationMessage.session_id.startswith(normalized_prefix))
            if exact_ids:
                conditions.append(ConversationMessage.session_id.in_(exact_ids))
            if conditions:
                base = base.where(or_(*conditions))
            stmt = (
                base
                .group_by(ConversationMessage.session_id)
                # last_active 并列时需兜底：多个会话的最后一条消息可能落在**同一微秒**，
                # 仅按 created_at 排序时并列会话的顺序由数据库自行决定（实测 SQLite 返回
                # 升序、即并非「最近活跃在前」的语义）。补 max(id) 作为次级键——id 全局唯一，
                # 因此 (max(created_at), max(id)) 构成全序，既确定又能表达「最近活跃在前」。
                .order_by(
                    desc(func.max(ConversationMessage.created_at)),
                    desc(func.max(ConversationMessage.id)),
                )
                .limit(limit)
            )
            rows = session.execute(stmt).all()

            results = []
            for row in rows:
                sid = row.session_id
                # 取该会话第一条 user 消息作为标题。
                # 排序键必须带 id 兜底：同一微秒内连续写入的两条 user 消息 created_at 完全相同，
                # 而 SQL 对并列行的顺序未定义，仅按 created_at 排序时 limit(1) 取到哪一条不受保证
                # （SQLite 当前执行计划恰好按 rowid 返回、结果正确，但换执行计划/索引/后端都可能翻转）。
                first_user_msg = session.execute(
                    select(ConversationMessage.content)
                    .where(
                        and_(
                            ConversationMessage.session_id == sid,
                            ConversationMessage.role == "user",
                        )
                    )
                    .order_by(ConversationMessage.created_at, ConversationMessage.id)
                    .limit(1)
                ).scalar()
                title = (first_user_msg or "新对话")[:60]

                results.append({
                    "session_id": sid,
                    "title": title,
                    "message_count": row.message_count,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "last_active": row.last_active.isoformat() if row.last_active else None,
                })
            return results

    def get_conversation_messages(self, session_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """
        获取单个会话的完整消息列表（用于前端恢复历史）
        """
        with self.session_scope() as session:
            stmt = (
                select(ConversationMessage)
                .where(ConversationMessage.session_id == session_id)
                .order_by(ConversationMessage.created_at, ConversationMessage.id)
                .limit(limit)
            )
            messages = session.execute(stmt).scalars().all()
            return [
                {
                    "id": str(msg.id),
                    "role": msg.role,
                    "content": msg.content,
                    "created_at": msg.created_at.isoformat() if msg.created_at else None,
                }
                for msg in messages
            ]

    def delete_conversation_session(self, session_id: str) -> int:
        """
        删除指定会话的所有消息

        Returns:
            删除的消息数
        """
        with self.session_scope() as session:
            session.execute(
                delete(AgentProviderTurn).where(
                    AgentProviderTurn.session_id == session_id
                )
            )
            session.execute(
                delete(ConversationSummary).where(
                    ConversationSummary.session_id == session_id
                )
            )
            result = session.execute(
                delete(ConversationMessage).where(
                    ConversationMessage.session_id == session_id
                )
            )
            return result.rowcount

    # ------------------------------------------------------------------
    # LLM usage tracking
    # ------------------------------------------------------------------

    def record_llm_usage(
        self,
        call_type: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        stock_code: Optional[str] = None,
        **telemetry: Any,
    ) -> None:
        """Append one LLM call record to llm_usage."""
        row_values: Dict[str, Any] = {
            "call_type": call_type,
            "model": model or "unknown",
            "stock_code": stock_code,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }
        for column in _LLM_USAGE_TELEMETRY_COLUMN_SQL:
            row_values[column] = None if column in _LLM_USAGE_DROPPED_FREE_TEXT_COLUMNS else telemetry.get(column)
        row = LLMUsage(**row_values)
        with self.session_scope() as session:
            session.add(row)

    def get_llm_usage_summary(
        self,
        from_dt: datetime,
        to_dt: datetime,
    ) -> Dict[str, Any]:
        """Return aggregated token usage between from_dt and to_dt.

        Returns a dict with keys:
          total_calls, total_prompt_tokens, total_completion_tokens, total_tokens,
          by_call_type: list of {call_type, calls, prompt_tokens,
            completion_tokens, total_tokens},
          by_model: list of {model, calls, prompt_tokens, completion_tokens,
            total_tokens, max_total_tokens}
        """
        with self.session_scope() as session:
            base_filter = and_(
                LLMUsage.called_at >= from_dt,
                LLMUsage.called_at <= to_dt,
            )

            # Overall totals
            totals = session.execute(
                select(
                    func.count(LLMUsage.id).label("calls"),
                    func.coalesce(func.sum(LLMUsage.prompt_tokens), 0).label("prompt_tokens"),
                    func.coalesce(func.sum(LLMUsage.completion_tokens), 0).label("completion_tokens"),
                    func.coalesce(func.sum(LLMUsage.total_tokens), 0).label("tokens"),
                ).where(base_filter)
            ).one()

            # Breakdown by call_type
            by_type_rows = session.execute(
                select(
                    LLMUsage.call_type,
                    func.count(LLMUsage.id).label("calls"),
                    func.coalesce(func.sum(LLMUsage.prompt_tokens), 0).label("prompt_tokens"),
                    func.coalesce(func.sum(LLMUsage.completion_tokens), 0).label("completion_tokens"),
                    func.coalesce(func.sum(LLMUsage.total_tokens), 0).label("tokens"),
                )
                .where(base_filter)
                .group_by(LLMUsage.call_type)
                .order_by(desc(func.sum(LLMUsage.total_tokens)))
            ).all()

            # Breakdown by model
            by_model_rows = session.execute(
                select(
                    LLMUsage.model,
                    func.count(LLMUsage.id).label("calls"),
                    func.coalesce(func.sum(LLMUsage.prompt_tokens), 0).label("prompt_tokens"),
                    func.coalesce(func.sum(LLMUsage.completion_tokens), 0).label("completion_tokens"),
                    func.coalesce(func.sum(LLMUsage.total_tokens), 0).label("tokens"),
                    func.coalesce(func.max(LLMUsage.total_tokens), 0).label("max_total_tokens"),
                )
                .where(base_filter)
                .group_by(LLMUsage.model)
                .order_by(desc(func.sum(LLMUsage.total_tokens)))
            ).all()

        return {
            "total_calls": totals.calls,
            "total_prompt_tokens": totals.prompt_tokens,
            "total_completion_tokens": totals.completion_tokens,
            "total_tokens": totals.tokens,
            "by_call_type": [
                {
                    "call_type": r.call_type,
                    "calls": r.calls,
                    "prompt_tokens": r.prompt_tokens,
                    "completion_tokens": r.completion_tokens,
                    "total_tokens": r.tokens,
                }
                for r in by_type_rows
            ],
            "by_model": [
                {
                    "model": r.model,
                    "calls": r.calls,
                    "prompt_tokens": r.prompt_tokens,
                    "completion_tokens": r.completion_tokens,
                    "total_tokens": r.tokens,
                    "max_total_tokens": r.max_total_tokens,
                }
                for r in by_model_rows
            ],
        }

    def get_llm_usage_records(
        self,
        from_dt: datetime,
        to_dt: datetime,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """Return recent LLM usage audit rows between from_dt and to_dt.

        Each row contains id, call_type, model, stock_code, prompt_tokens,
        completion_tokens, total_tokens, and called_at. Results are ordered by
        newest call first, and limit is clamped to the public API range.
        """
        normalized_limit = max(1, min(int(limit or 50), 200))
        with self.session_scope() as session:
            rows = session.execute(
                select(
                    LLMUsage.id,
                    LLMUsage.call_type,
                    LLMUsage.model,
                    LLMUsage.stock_code,
                    LLMUsage.prompt_tokens,
                    LLMUsage.completion_tokens,
                    LLMUsage.total_tokens,
                    LLMUsage.called_at,
                )
                .where(
                    and_(
                        LLMUsage.called_at >= from_dt,
                        LLMUsage.called_at <= to_dt,
                    )
                )
                .order_by(desc(LLMUsage.called_at), desc(LLMUsage.id))
                .limit(normalized_limit)
            ).all()

        return [
            {
                "id": r.id,
                "call_type": r.call_type,
                "model": r.model,
                "stock_code": r.stock_code,
                "prompt_tokens": r.prompt_tokens,
                "completion_tokens": r.completion_tokens,
                "total_tokens": r.total_tokens,
                "called_at": r.called_at,
            }
            for r in rows
        ]


# 便捷函数
def get_db() -> DatabaseManager:
    """获取数据库管理器实例的快捷方式"""
    return DatabaseManager.get_instance()


def persist_llm_usage(
    usage: Dict[str, Any],
    model: str,
    call_type: str,
    stock_code: Optional[str] = None,
) -> None:
    """Fire-and-forget: write one LLM call record to llm_usage. Never raises."""
    try:
        if usage is None:
            usage = {}
        prompt_cache_telemetry_disabled = bool(
            getattr(usage, _LLM_PROMPT_CACHE_TELEMETRY_DISABLED_ATTR, False)
        )
        prompt_tokens = _coerce_llm_usage_non_negative_int(usage.get("prompt_tokens")) or 0
        completion_tokens = _coerce_llm_usage_non_negative_int(usage.get("completion_tokens")) or 0
        total_tokens = _coerce_llm_usage_non_negative_int(usage.get("total_tokens")) or 0
        telemetry = {
            column: usage.get(column)
            for column in _LLM_USAGE_TELEMETRY_COLUMN_SQL
        }
        if prompt_cache_telemetry_disabled:
            for column in _LLM_PROMPT_CACHE_TELEMETRY_COLUMNS:
                telemetry[column] = None
        for column in _LLM_USAGE_INTEGER_TELEMETRY_COLUMNS:
            telemetry[column] = _coerce_llm_usage_non_negative_int(telemetry.get(column))
        telemetry["normalized_prompt_tokens"] = (
            telemetry.get("normalized_prompt_tokens")
            if telemetry.get("normalized_prompt_tokens") is not None
            else prompt_tokens
        )
        telemetry["normalized_completion_tokens"] = (
            telemetry.get("normalized_completion_tokens")
            if telemetry.get("normalized_completion_tokens") is not None
            else completion_tokens
        )
        telemetry["normalized_total_tokens"] = (
            telemetry.get("normalized_total_tokens")
            if telemetry.get("normalized_total_tokens") is not None
            else total_tokens
        )
        has_usage_payload = bool(usage.get("provider_usage_json")) or any(
            key in usage
            for key in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "normalized_prompt_tokens",
                "normalized_completion_tokens",
                "normalized_total_tokens",
            )
        )
        if not prompt_cache_telemetry_disabled:
            telemetry["cache_capability"] = usage.get("cache_capability") or "unknown"
            telemetry["cache_eligibility"] = usage.get("cache_eligibility") or "unknown"
            telemetry["cache_observation"] = usage.get("cache_observation") or (
                "no_usage" if not has_usage_payload else "unknown"
            )
        db = DatabaseManager.get_instance()
        db.record_llm_usage(
            call_type=call_type,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            stock_code=stock_code,
            **telemetry,
        )
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
        logging.getLogger(__name__).warning("[LLM usage] failed to persist usage record: %s", exc)


def _coerce_llm_usage_non_negative_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if value < 0 or not value.is_integer():
            return None
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text or not text.isdigit():
            return None
        return int(text)
    return None


if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.DEBUG)

    db = get_db()

    print("=== 数据库测试 ===")
    print("数据库初始化成功")

    # 测试检查今日数据
    has_data = db.has_today_data('600519')
    print(f"茅台今日是否有数据: {has_data}")

    # 测试保存数据
    test_df = pd.DataFrame({
        'date': [date.today()],
        'open': [1800.0],
        'high': [1850.0],
        'low': [1780.0],
        'close': [1820.0],
        'volume': [10000000],
        'amount': [18200000000],
        'pct_chg': [1.5],
        'ma5': [1810.0],
        'ma10': [1800.0],
        'ma20': [1790.0],
        'volume_ratio': [1.2],
    })

    saved = db.save_daily_data(test_df, '600519', 'TestSource')
    print(f"保存测试数据: {saved} 条")

    # 测试获取上下文
    context = db.get_analysis_context('600519')
    print(f"分析上下文: {context}")
