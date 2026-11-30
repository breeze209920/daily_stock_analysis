"""SQLAlchemy models for multi-user identity and per-user data isolation."""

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


class PlatformUserSessionLimit(StockPlatformBase):
    """Local override of the per-account concurrent session limit.

    Used by the admin bridge so stock deployments without a reachable license
    center can still manage session counts locally.
    """

    __tablename__ = "sp_user_session_limits"

    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    max_sessions = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False)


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


class PlatformContactBook(StockPlatformBase, TimestampMixin):
    """One user's personally uploaded contact from their device browser.

    Only holds what the user explicitly selected through the browser Contacts
    picker (never a full silent import). The pair (user_id, phone, email) is
    treated as the identity; phone/email are nullable because some contacts
    may only carry one of the two.
    """

    __tablename__ = "sp_contact_books"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("sp_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    display_name = Column(String(255), nullable=False, default="")
    phone = Column(String(64), nullable=False, default="", index=True)
    email = Column(String(255), nullable=False, default="")
    source = Column(String(24), nullable=False, default="web", index=True)

    __table_args__ = (
        Index("ix_sp_contact_user_phone", "user_id", "phone"),
    )
