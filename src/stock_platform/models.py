"""SQLAlchemy models for the multi-user stock trading platform."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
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

StockPlatformBase = declarative_base()


def utcnow_naive() -> datetime:
    """Return UTC without tzinfo for database portability."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
        index=True,
    )


class PlatformUser(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(64), nullable=False, unique=True, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(24), nullable=False, default="viewer", index=True)
    status = Column(String(24), nullable=False, default="active", index=True)
    display_name = Column(String(128), default="", nullable=False)
    email = Column(String(255), default="", nullable=False)
    token_version = Column(Integer, nullable=False, default=1)
    must_change_password = Column(Boolean, nullable=False, default=False)
    last_login_at = Column(DateTime)
    legacy_source = Column(String(64), default="", nullable=False, index=True)
    legacy_id = Column(String(64), default="", nullable=False, index=True)

    __table_args__ = (
        Index("ix_sp_users_legacy", "legacy_source", "legacy_id"),
    )


class PlatformLoginAttempt(StockPlatformBase):
    __tablename__ = "sp_login_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    identifier = Column(String(255), nullable=False, unique=True, index=True)
    failure_count = Column(Integer, nullable=False, default=0)
    first_failed_at = Column(DateTime)
    last_failed_at = Column(DateTime)
    locked_until = Column(DateTime)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )


class PlatformAuditLog(StockPlatformBase):
    __tablename__ = "sp_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("sp_users.id", ondelete="SET NULL"), index=True)
    action = Column(String(64), nullable=False, index=True)
    target_type = Column(String(64), default="", nullable=False, index=True)
    target_id = Column(String(128), default="", nullable=False, index=True)
    request_id = Column(String(64), default="", nullable=False, index=True)
    client_ip = Column(String(64), default="", nullable=False)
    details_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class PlatformSession(StockPlatformBase, TimestampMixin):
    """One independently revocable browser or device session."""

    __tablename__ = "sp_sessions"

    session_id = Column(String(64), primary_key=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_version = Column(Integer, nullable=False, default=1)
    machine_code = Column(String(255), default="", nullable=False, index=True)
    last_seen_at = Column(DateTime, nullable=False, default=utcnow_naive)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, index=True)
    revoked_reason = Column(String(64), default="", nullable=False)


class PlatformMachineTrial(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_machine_trials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    machine_key = Column(String(64), nullable=False, unique=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    started_at = Column(DateTime, default=utcnow_naive, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)


class PlatformMachineLicense(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_machine_licenses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    machine_key = Column(String(64), nullable=False, unique=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    plan = Column(String(64), nullable=False, default="")
    is_permanent = Column(Boolean, nullable=False, default=False)
    expires_at = Column(DateTime)
    registration_code_hash = Column(String(64), nullable=False, default="")


class PlatformDeviceBinding(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_device_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    machine_key = Column(String(64), nullable=False, index=True)
    machine_code = Column(String(256), nullable=False, default="")
    label = Column(String(128), nullable=False, default="")
    is_primary = Column(Boolean, nullable=False, default=False, index=True)
    last_seen_at = Column(DateTime, nullable=False, default=utcnow_naive)

    __table_args__ = (
        UniqueConstraint("user_id", "machine_key", name="uq_sp_device_user_machine"),
        Index("ix_sp_device_user_primary", "user_id", "is_primary"),
    )


class PlatformUserDataStore(StockPlatformBase, TimestampMixin):
    """Registry entry for one user's isolated application data store."""

    __tablename__ = "sp_user_data_stores"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    storage_key = Column(String(96), nullable=False, unique=True, index=True)
    backend = Column(String(24), nullable=False, default="sqlite", index=True)
    status = Column(String(24), nullable=False, default="active", index=True)
    schema_version = Column(Integer, nullable=False, default=1)
    last_accessed_at = Column(DateTime)


class InstrumentRecord(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_instruments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    market = Column(String(16), nullable=False, index=True)
    exchange = Column(String(32), nullable=False, default="", index=True)
    symbol = Column(String(64), nullable=False, index=True)
    name = Column(String(160), default="", nullable=False, index=True)
    asset_class = Column(String(24), nullable=False, default="stock", index=True)
    currency = Column(String(16), default="", nullable=False, index=True)
    timezone = Column(String(64), default="", nullable=False)
    lot_size = Column(Float, nullable=False, default=1.0)
    price_tick = Column(Float, nullable=False, default=0.01)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    is_hot = Column(Boolean, nullable=False, default=False, index=True)
    sort_order = Column(Integer, nullable=False, default=0, index=True)
    metadata_json = Column(Text, default="{}", nullable=False)
    legacy_source = Column(String(64), default="", nullable=False, index=True)
    legacy_id = Column(String(64), default="", nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "market",
            "exchange",
            "symbol",
            "asset_class",
            name="uq_sp_instrument_identity",
        ),
        Index("ix_sp_instrument_search", "market", "is_active", "symbol"),
    )


class InstrumentProviderSymbol(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_instrument_provider_symbols"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider = Column(String(32), nullable=False, index=True)
    provider_symbol = Column(String(96), nullable=False)
    is_primary = Column(Boolean, nullable=False, default=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_symbol",
            name="uq_sp_provider_symbol",
        ),
        UniqueConstraint(
            "instrument_id",
            "provider",
            name="uq_sp_instrument_provider",
        ),
    )


class InstrumentAlias(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_instrument_aliases"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    alias = Column(String(255), nullable=False, index=True)
    alias_type = Column(String(32), nullable=False, default="name", index=True)

    __table_args__ = (
        UniqueConstraint("instrument_id", "alias", "alias_type", name="uq_sp_alias"),
    )


class UniverseRecord(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_universes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(Integer, ForeignKey("sp_users.id", ondelete="CASCADE"), index=True)
    code = Column(String(96), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    market = Column(String(16), nullable=False, default="", index=True)
    universe_type = Column(String(32), nullable=False, default="manual", index=True)
    source = Column(String(64), nullable=False, default="manual", index=True)
    is_system = Column(Boolean, nullable=False, default=False, index=True)
    status = Column(String(24), nullable=False, default="active", index=True)
    metadata_json = Column(Text, default="{}", nullable=False)
    legacy_source = Column(String(64), default="", nullable=False)
    legacy_id = Column(String(64), default="", nullable=False)

    __table_args__ = (
        UniqueConstraint("owner_id", "code", name="uq_sp_universe_owner_code"),
    )


class UniverseMemberRecord(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_universe_members"

    id = Column(Integer, primary_key=True, autoincrement=True)
    universe_id = Column(
        Integer,
        ForeignKey("sp_universes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    weight = Column(Float)
    rank = Column(Integer)
    valid_from = Column(Date, nullable=False, index=True)
    valid_to = Column(Date, index=True)
    metadata_json = Column(Text, default="{}", nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "universe_id",
            "instrument_id",
            "valid_from",
            name="uq_sp_universe_member_version",
        ),
    )


class UniverseSnapshotRecord(StockPlatformBase):
    __tablename__ = "sp_universe_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    universe_id = Column(
        Integer,
        ForeignKey("sp_universes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    as_of = Column(Date, nullable=False, index=True)
    content_hash = Column(String(64), nullable=False, index=True)
    member_count = Column(Integer, nullable=False, default=0)
    members_json = Column(Text, default="[]", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("universe_id", "as_of", "content_hash", name="uq_sp_universe_snapshot"),
    )


class FundamentalSnapshotRecord(StockPlatformBase):
    __tablename__ = "sp_fundamental_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period_end = Column(Date, nullable=False, index=True)
    available_at = Column(Date, nullable=False, index=True)
    frequency = Column(String(24), nullable=False, default="quarterly", index=True)
    currency = Column(String(16), nullable=False, default="")
    revenue = Column(Float)
    net_income = Column(Float)
    book_value = Column(Float)
    shareholder_equity = Column(Float)
    total_debt = Column(Float)
    free_cash_flow = Column(Float)
    shares_outstanding = Column(Float)
    market_cap = Column(Float)
    pe_ratio = Column(Float)
    pb_ratio = Column(Float)
    return_on_equity = Column(Float)
    revenue_growth = Column(Float)
    debt_to_equity = Column(Float)
    source = Column(String(64), nullable=False, default="", index=True)
    source_version = Column(String(64), nullable=False, default="")
    payload_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "period_end",
            "available_at",
            "frequency",
            "source",
            name="uq_sp_fundamental_snapshot",
        ),
        Index(
            "ix_sp_fundamental_pit",
            "instrument_id",
            "available_at",
            "period_end",
        ),
    )


class MarketBarRecord(StockPlatformBase):
    __tablename__ = "sp_market_bars"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    timeframe = Column(String(16), nullable=False, index=True)
    timestamp_utc = Column(Integer, nullable=False, index=True)
    trade_date = Column(Date, nullable=False, index=True)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False, default=0.0)
    amount = Column(Float)
    source = Column(String(64), nullable=False, default="", index=True)
    fetched_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "timeframe",
            "timestamp_utc",
            "source",
            name="uq_sp_market_bar",
        ),
        Index(
            "ix_sp_market_bar_query",
            "instrument_id",
            "timeframe",
            "timestamp_utc",
        ),
    )


class QuoteSnapshotRecord(StockPlatformBase):
    __tablename__ = "sp_quote_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source = Column(String(64), nullable=False, default="", index=True)
    price = Column(Float)
    open = Column(Float)
    high = Column(Float)
    low = Column(Float)
    previous_close = Column(Float)
    change = Column(Float)
    change_percent = Column(Float)
    volume = Column(Float)
    amount = Column(Float)
    currency = Column(String(16), default="", nullable=False)
    provider_timestamp = Column(DateTime)
    fetched_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    raw_json = Column(Text, default="{}", nullable=False)

    __table_args__ = (
        Index("ix_sp_quote_latest", "instrument_id", "fetched_at"),
    )


class StrategyRecord(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_strategies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False, index=True)
    description = Column(Text, default="", nullable=False)
    market = Column(String(16), nullable=False, index=True)
    symbol = Column(String(64), default="", nullable=False, index=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="SET NULL"),
        index=True,
    )
    strategy_type = Column(String(32), nullable=False, default="code", index=True)
    execution_mode = Column(String(24), nullable=False, default="paper", index=True)
    broker_id = Column(String(32), nullable=False, default="paper", index=True)
    status = Column(String(24), nullable=False, default="stopped", index=True)
    initial_capital = Column(Float, nullable=False, default=100000.0)
    current_version_id = Column(Integer, index=True)
    config_json = Column(Text, default="{}", nullable=False)
    legacy_source = Column(String(64), default="", nullable=False)
    legacy_id = Column(String(64), default="", nullable=False)

    __table_args__ = (
        Index("ix_sp_strategy_owner_status", "owner_id", "status"),
    )


class StrategyAccountRecord(StockPlatformBase):
    """策略资金账户。

    金额一律为 ``Numeric(18, 2)``（精确到分），Python 侧用 ``Decimal`` 计算（见 ``cash.py``）。
    可用余额的不变式为 ``sum(ledger.amount) == cash_available``，可用 ``CashService.verify_invariant`` 对账。
    """

    __tablename__ = "sp_strategy_accounts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    initial_capital = Column(Numeric(18, 2), nullable=False, default=0)
    cash_available = Column(Numeric(18, 2), nullable=False, default=0)
    cash_frozen = Column(Numeric(18, 2), nullable=False, default=0)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False)


class StrategyCashLedgerRecord(StockPlatformBase):
    """策略资金流水：每笔资金变动一条，并记录变动后的余额快照，便于逐笔对账。"""

    __tablename__ = "sp_strategy_cash_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # initial(初始资金) / freeze(买入冻结) / unfreeze(冻结释放) / buy(买入成交) / sell(卖出成交)
    event_type = Column(String(24), nullable=False, index=True)
    amount = Column(Numeric(18, 2), nullable=False, default=0)
    cash_after = Column(Numeric(18, 2), nullable=False, default=0)
    frozen_after = Column(Numeric(18, 2), nullable=False, default=0)
    order_intent_id = Column(
        Integer,
        ForeignKey("sp_order_intents.id", ondelete="SET NULL"),
        index=True,
    )
    note = Column(String(255), default="", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class StrategyCashReservationRecord(StockPlatformBase):
    """买入订单的资金冻结记录（与数量冻结 ``sp_order_reservations`` 同构）。"""

    __tablename__ = "sp_strategy_cash_reservations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_intent_id = Column(
        Integer,
        ForeignKey("sp_order_intents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount = Column(Numeric(18, 2), nullable=False, default=0)
    status = Column(String(16), nullable=False, default="active", index=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False)


class StrategyVersionRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_no = Column(Integer, nullable=False)
    code = Column(Text, nullable=False)
    code_hash = Column(String(64), nullable=False, index=True)
    parameter_schema_json = Column(Text, default="{}", nullable=False)
    parameters_json = Column(Text, default="{}", nullable=False)
    created_by = Column(Integer, ForeignKey("sp_users.id", ondelete="SET NULL"), index=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint("strategy_id", "version_no", name="uq_sp_strategy_version"),
    )


class StrategyRunRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_version_id = Column(
        Integer,
        ForeignKey("sp_strategy_versions.id", ondelete="SET NULL"),
        index=True,
    )
    status = Column(String(24), nullable=False, default="starting", index=True)
    runtime_epoch = Column(Integer, nullable=False, default=1)
    snapshot_json = Column(Text, default="{}", nullable=False)
    started_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    heartbeat_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    stopped_at = Column(DateTime)
    stop_reason = Column(Text, default="", nullable=False)

    __table_args__ = (
        Index("ix_sp_strategy_run_active", "strategy_id", "status"),
    )


class StrategyStateRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_runtime_state"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_run_id = Column(
        Integer,
        ForeignKey("sp_strategy_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    state_key = Column(String(128), nullable=False)
    state_json = Column(Text, default="{}", nullable=False)
    version = Column(Integer, nullable=False, default=1)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "strategy_run_id",
            "state_key",
            name="uq_sp_strategy_runtime_state",
        ),
    )


class StrategyCommandRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_commands"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    command_type = Column(String(24), nullable=False, index=True)
    status = Column(String(24), nullable=False, default="pending", index=True)
    idempotency_key = Column(String(180), nullable=False, unique=True)
    payload_json = Column(Text, default="{}", nullable=False)
    result_json = Column(Text, default="{}", nullable=False)
    error_message = Column(Text, default="", nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    claimed_by = Column(String(160), default="", nullable=False, index=True)
    claimed_at = Column(DateTime)
    lease_expires_at = Column(DateTime, index=True)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )

    __table_args__ = (
        Index(
            "ix_sp_strategy_command_claim",
            "status",
            "available_at",
            "id",
        ),
    )


class StrategyLeaseRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_runtime_leases"

    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    owner_id = Column(String(160), nullable=False)
    fencing_token = Column(Integer, nullable=False, default=1)
    lease_expires_at = Column(DateTime, nullable=False, index=True)
    heartbeat_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )


class StrategyEventRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_run_id = Column(Integer, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    severity = Column(String(16), nullable=False, default="info", index=True)
    message = Column(Text, default="", nullable=False)
    payload_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        Index("ix_sp_strategy_event_run", "strategy_run_id", "created_at"),
    )


class StrategyPositionRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_positions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, default="paper", index=True)
    side = Column(String(16), nullable=False, default="long", index=True)
    quantity = Column(Float, nullable=False, default=0.0)
    avg_entry_price = Column(Float, nullable=False, default=0.0)
    current_price = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "strategy_id",
            "instrument_id",
            "broker_id",
            "side",
            name="uq_sp_strategy_position",
        ),
    )


class StrategyTradeRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    order_intent_id = Column(Integer, index=True)
    side = Column(String(16), nullable=False, index=True)
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    notional = Column(Float, nullable=False)
    fee = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    broker_id = Column(String(32), nullable=False, default="paper", index=True)
    exchange_fill_id = Column(String(160), default="", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "broker_id",
            "exchange_fill_id",
            name="uq_sp_strategy_trade_fill",
        ),
    )


class StrategyEquitySnapshotRecord(StockPlatformBase):
    __tablename__ = "sp_strategy_equity_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    captured_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    equity = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    initial_capital = Column(Float, nullable=False, default=0.0)
    payload_json = Column(Text, default="{}", nullable=False)

    __table_args__ = (
        Index("ix_sp_equity_strategy_time", "strategy_id", "captured_at"),
    )


class StockBacktestRunRecord(StockPlatformBase):
    __tablename__ = "sp_backtest_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_version_id = Column(
        Integer,
        ForeignKey("sp_strategy_versions.id", ondelete="SET NULL"),
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    timeframe = Column(String(16), nullable=False, default="1D")
    start_time = Column(Integer)
    end_time = Column(Integer)
    initial_capital = Column(Float, nullable=False, default=100000.0)
    fee_rate = Column(Float, nullable=False, default=0.0005)
    slippage_rate = Column(Float, nullable=False, default=0.0005)
    status = Column(String(24), nullable=False, default="pending", index=True)
    metrics_json = Column(Text, default="{}", nullable=False)
    error_message = Column(Text, default="", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)


class StockBacktestTradeRecord(StockPlatformBase):
    __tablename__ = "sp_backtest_trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(
        Integer,
        ForeignKey("sp_backtest_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side = Column(String(16), nullable=False, index=True)
    quantity = Column(Float, nullable=False)
    price = Column(Float, nullable=False)
    notional = Column(Float, nullable=False)
    fee = Column(Float, nullable=False, default=0.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    timestamp_utc = Column(Integer, nullable=False, index=True)
    reason = Column(String(64), default="", nullable=False)


class StockBacktestEquityRecord(StockPlatformBase):
    __tablename__ = "sp_backtest_equity"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(
        Integer,
        ForeignKey("sp_backtest_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    timestamp_utc = Column(Integer, nullable=False, index=True)
    cash = Column(Float, nullable=False)
    position_quantity = Column(Float, nullable=False, default=0.0)
    close = Column(Float, nullable=False)
    equity = Column(Float, nullable=False)

    __table_args__ = (
        UniqueConstraint("run_id", "timestamp_utc", name="uq_sp_backtest_equity"),
    )


class BrokerCredentialRecord(StockPlatformBase, TimestampMixin):
    __tablename__ = "sp_broker_credentials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(128), nullable=False)
    broker_id = Column(String(32), nullable=False, index=True)
    environment = Column(String(16), nullable=False, default="paper", index=True)
    key_hint = Column(String(64), default="", nullable=False)
    encrypted_config = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    last_verified_at = Column(DateTime)
    last_error = Column(Text, default="", nullable=False)
    legacy_source = Column(String(64), default="", nullable=False)
    legacy_id = Column(String(64), default="", nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_sp_broker_credential_name"),
    )


class BrokerAccountSnapshotRecord(StockPlatformBase):
    __tablename__ = "sp_broker_account_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_id = Column(
        Integer,
        ForeignKey("sp_broker_credentials.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, index=True)
    account_id = Column(String(128), default="", nullable=False, index=True)
    currency = Column(String(16), default="USD", nullable=False)
    cash = Column(Float, nullable=False, default=0.0)
    equity = Column(Float, nullable=False, default=0.0)
    buying_power = Column(Float, nullable=False, default=0.0)
    raw_json = Column(Text, default="{}", nullable=False)
    captured_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)


class BrokerAccountPositionRecord(StockPlatformBase):
    __tablename__ = "sp_broker_account_positions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_id = Column(
        Integer,
        ForeignKey("sp_broker_credentials.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, index=True)
    account_id = Column(String(128), default="", nullable=False, index=True)
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side = Column(String(16), nullable=False, default="long", index=True)
    quantity = Column(Float, nullable=False, default=0.0)
    avg_entry_price = Column(Float, nullable=False, default=0.0)
    market_price = Column(Float, nullable=False, default=0.0)
    unrealized_pnl = Column(Float, nullable=False, default=0.0)
    raw_json = Column(Text, default="{}", nullable=False)
    synced_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "credential_id",
            "account_id",
            "instrument_id",
            "side",
            name="uq_sp_broker_account_position",
        ),
    )


class PositionReservationRecord(StockPlatformBase):
    __tablename__ = "sp_position_reservations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credential_id = Column(
        Integer,
        ForeignKey("sp_broker_credentials.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side = Column(String(16), nullable=False, default="long", index=True)
    manual_reserved_qty = Column(Float, nullable=False, default=0.0)
    allocated_qty = Column(Float, nullable=False, default=0.0)
    observed_account_qty = Column(Float, nullable=False, default=0.0)
    status = Column(String(32), nullable=False, default="ok", index=True)
    drift_reason = Column(String(160), default="", nullable=False)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "credential_id",
            "instrument_id",
            "side",
            name="uq_sp_position_reservation",
        ),
    )


class OrderIntentRecord(StockPlatformBase):
    __tablename__ = "sp_order_intents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="SET NULL"),
        index=True,
    )
    credential_id = Column(
        Integer,
        ForeignKey("sp_broker_credentials.id", ondelete="SET NULL"),
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, default="paper", index=True)
    # 订单来源：manual（人工下单）/ strategy（策略自动运行循环下单）
    source = Column(String(24), nullable=False, default="manual", index=True)
    side = Column(String(16), nullable=False, index=True)
    order_type = Column(String(24), nullable=False, default="market", index=True)
    quantity = Column(Float, nullable=False, default=0.0)
    limit_price = Column(Float, nullable=False, default=0.0)
    reference_price = Column(Float, nullable=False, default=0.0)
    quantity_filled = Column(Float, nullable=False, default=0.0)
    avg_fill_price = Column(Float, nullable=False, default=0.0)
    fee = Column(Float, nullable=False, default=0.0)
    status = Column(String(24), nullable=False, default="pending", index=True)
    idempotency_key = Column(String(180), nullable=False, unique=True)
    client_order_id = Column(String(100), default="", nullable=False, index=True)
    broker_order_id = Column(String(160), default="", nullable=False, index=True)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=10)
    error_message = Column(Text, default="", nullable=False)
    metadata_json = Column(Text, default="{}", nullable=False)
    available_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    claimed_by = Column(String(160), default="", nullable=False, index=True)
    claimed_at = Column(DateTime)
    lease_expires_at = Column(DateTime, index=True)
    submitted_at = Column(DateTime)
    filled_at = Column(DateTime)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )

    __table_args__ = (
        Index("ix_sp_order_claim", "status", "available_at", "id"),
        Index("ix_sp_order_user_status", "user_id", "status", "id"),
    )


class OrderReservationRecord(StockPlatformBase):
    """Quantity reserved by an open sell order before broker submission."""

    __tablename__ = "sp_order_reservations"

    order_intent_id = Column(
        Integer,
        ForeignKey("sp_order_intents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(
        Integer,
        ForeignKey("sp_strategies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    instrument_id = Column(
        Integer,
        ForeignKey("sp_instruments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, index=True)
    side = Column(String(16), nullable=False, default="long")
    quantity = Column(Float, nullable=False, default=0.0)
    status = Column(String(24), nullable=False, default="active", index=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )

    __table_args__ = (
        Index(
            "ix_sp_order_reservation_position",
            "strategy_id",
            "instrument_id",
            "broker_id",
            "status",
        ),
    )


class OrderFillRecord(StockPlatformBase):
    __tablename__ = "sp_order_fills"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_intent_id = Column(
        Integer,
        ForeignKey("sp_order_intents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    strategy_id = Column(Integer, index=True)
    broker_id = Column(String(32), nullable=False, default="paper", index=True)
    exchange_fill_id = Column(String(160), default="", nullable=False)
    price = Column(Float, nullable=False)
    quantity = Column(Float, nullable=False)
    notional = Column(Float, nullable=False)
    fee = Column(Float, nullable=False, default=0.0)
    filled_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    raw_json = Column(Text, default="{}", nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "broker_id",
            "exchange_fill_id",
            name="uq_sp_order_fill_venue",
        ),
        Index("ix_sp_order_fill_intent", "order_intent_id", "filled_at"),
    )


class BrokerOrderBindingRecord(StockPlatformBase):
    __tablename__ = "sp_broker_order_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    order_intent_id = Column(
        Integer,
        ForeignKey("sp_order_intents.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    broker_id = Column(String(32), nullable=False, index=True)
    client_order_id = Column(String(100), nullable=False, index=True)
    broker_order_id = Column(String(160), default="", nullable=False, index=True)
    raw_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )


class ExecutionEventRecord(StockPlatformBase):
    __tablename__ = "sp_execution_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, nullable=False, index=True)
    credential_id = Column(Integer, nullable=False, default=0, index=True)
    broker_id = Column(String(32), nullable=False, index=True)
    account_id = Column(String(128), default="", nullable=False, index=True)
    broker_order_id = Column(String(160), default="", nullable=False, index=True)
    broker_fill_id = Column(String(160), default="", nullable=False, index=True)
    event_type = Column(String(32), nullable=False, index=True)
    symbol = Column(String(64), default="", nullable=False)
    side = Column(String(16), default="", nullable=False)
    quantity = Column(Float, nullable=False, default=0.0)
    price = Column(Float, nullable=False, default=0.0)
    fee = Column(Float, nullable=False, default=0.0)
    event_key = Column(String(255), nullable=False, unique=True)
    payload_json = Column(Text, default="{}", nullable=False)
    occurred_at = Column(DateTime, nullable=False, index=True)
    received_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    processed_at = Column(DateTime, index=True)
    process_attempts = Column(Integer, nullable=False, default=0)
    process_error = Column(Text, default="", nullable=False)


class WorkerHeartbeatRecord(StockPlatformBase):
    __tablename__ = "sp_worker_heartbeats"

    worker_id = Column(String(160), primary_key=True)
    role = Column(String(32), nullable=False, index=True)
    status = Column(String(24), nullable=False, default="running", index=True)
    metadata_json = Column(Text, default="{}", nullable=False)
    started_at = Column(DateTime, default=utcnow_naive, nullable=False)
    heartbeat_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )
