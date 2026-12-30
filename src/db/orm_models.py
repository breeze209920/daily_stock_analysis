# -*- coding: utf-8 -*-
"""SQLAlchemy ORM 数据模型（由 ``src.storage`` 统一 re-export）。

拆自 ``storage.py``（P2-1 按职责拆分）：只移动 ORM 基类 ``Base``、模型类与建模所需
的纯工具（UTC 规整、``pool_code_key``、LLM 用量遥测列常量）；``src.storage`` 仍导出
全部同名对象（``Base`` / 各模型类 / 工具函数），既有 import 路径与行为不变。
"""

import json
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, TypeVar

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base

from src.utils.data_processing import safe_json_loads

logger = logging.getLogger(__name__)
T = TypeVar("T")

INTELLIGENCE_ITEM_NULL_SCOPE_VALUE = "__dsa_null_scope__"

# SQLAlchemy ORM 基类
Base = declarative_base()

if TYPE_CHECKING:
    from src.search_service import SearchResponse  # noqa: F401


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
    # 统一预测身份（S1 身份主轴）：把决策信号与预测/验证/学习链路对齐。
    # 可空 + 索引：存量信号为 NULL（向后兼容），新信号写入时按身份字段确定性生成。
    prediction_id = Column(String(32), nullable=True, index=True)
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
    # 四维强度分快照（S4 数据前置）：上游如 predictor.forecast_next 产出真实
    # {trend/momentum/volume/volatility} 时可透传落库；可空 + 无默认值——存量信号
    # 与未透传的上游保持 NULL（向后兼容），供 S2 验证→学习桥接作为真实证据读回。
    dimensions_json = Column(Text)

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
