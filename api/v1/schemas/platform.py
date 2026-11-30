"""Schemas for the multi-user stock trading platform."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

PlatformRole = Literal["admin", "manager", "trader", "viewer"]
PlatformMarket = Literal["cn", "hk", "us"]


class PlatformUserItem(BaseModel):
    id: int
    username: str
    display_name: str = ""
    email: str = ""
    role: str
    status: str
    must_change_password: bool = False
    last_login_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class PlatformAccessInfo(BaseModel):
    access_type: str = "none"
    label: str = "未授权"
    expires_at: Optional[str] = None
    remaining_seconds: Optional[int] = None
    is_permanent: bool = False
    plan: str = ""


class PlatformDeviceInfo(BaseModel):
    hostname: str = ""
    os_name: str = ""
    os_version: str = ""
    architecture: str = ""
    processor: str = ""
    logical_cores: Optional[int] = None
    python_version: str = ""


class PlatformAuthorizationRecord(BaseModel):
    status: str = "unknown"
    status_label: str = "待核验"
    max_sessions: int = 1
    registration_code_status: str = "unknown"
    registration_code_label: str = "未记录"
    registered: Optional[bool] = None
    revoked: Optional[bool] = None
    is_permanent: bool = False
    license_id: str = ""
    license_type: str = ""
    license_user_name: str = ""
    company_name: str = ""
    contact_phone: str = ""
    email: str = ""
    remark: str = ""
    created_at: Optional[str] = None
    expires_at: Optional[str] = None
    days_remaining: Optional[int] = None
    remaining_seconds: Optional[int] = None
    last_checked_at: Optional[str] = None
    remote_error: str = ""


class PlatformVendorInfo(BaseModel):
    name: str = "JiaYi"
    product_name: str = "JiaYi Daily Stock"
    app_code: str = "STOCK"
    license_service: str = "授权中心"
    support_channel: str = "注册机管理端"
    license_service_configured: bool = False


class PlatformAuthorizationDetailResponse(BaseModel):
    machine_code: str
    entitlement_machine_code: str = ""
    machine_matches_entitlement: bool = True
    device: PlatformDeviceInfo
    user: PlatformUserItem
    access: PlatformAccessInfo
    registration: PlatformAuthorizationRecord
    vendor: PlatformVendorInfo


class PlatformMembershipNoticeItem(BaseModel):
    title: str = ""
    content: str = ""
    date: str = ""


class PlatformMembershipNoticeResponse(BaseModel):
    enabled: bool = True
    available: bool = False
    title: str = ""
    content: str = ""
    badge: str = ""
    updated_at: Optional[str] = None
    link_text: str = ""
    link_url: str = ""
    items: list[PlatformMembershipNoticeItem] = Field(default_factory=list)


class PlatformAuthStatusResponse(BaseModel):
    enabled: bool = True
    bootstrap_required: bool
    authenticated: bool
    machine_code: str = ""
    account_machine_code: str = ""
    user: Optional[PlatformUserItem] = None
    access: Optional[PlatformAccessInfo] = None


class PlatformActivationRequest(BaseModel):
    machine_code: str = Field(..., min_length=8, max_length=256)
    registration_code: str = Field(..., min_length=8, max_length=200000)
    username: Optional[str] = Field(None, min_length=3, max_length=64)
    password: Optional[str] = Field(None, min_length=8, max_length=1024)


class PlatformTrialRequest(BaseModel):
    machine_code: str = Field(..., min_length=8, max_length=256)


class PlatformBootstrapRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=1024)
    display_name: str = Field("", max_length=128)
    email: str = Field("", max_length=255)


class PlatformRegisterRequest(BaseModel):
    """Public self-registration request. No machine code required; role is
    always 'viewer' for unauthenticated callers.
    """

    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=1024)
    display_name: str = Field("", max_length=128)
    email: str = Field("", max_length=255)


class PlatformLoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=1, max_length=1024)


class PlatformChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=1024)
    new_password: str = Field(..., min_length=8, max_length=1024)


class PlatformUserCreateRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=1024)
    role: PlatformRole = "viewer"
    display_name: str = Field("", max_length=128)
    email: str = Field("", max_length=255)


class PlatformUserUpdateRequest(BaseModel):
    role: Optional[PlatformRole] = None
    status: Optional[Literal["active", "disabled", "locked"]] = None
    display_name: Optional[str] = Field(None, max_length=128)
    email: Optional[str] = Field(None, max_length=255)


class PlatformUserResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=1024)


class PlatformUserSettingItem(BaseModel):
    key: str
    value: str = ""
    raw_value_exists: bool = False
    is_masked: bool = False
    is_sensitive: bool = False
    category: str = "uncategorized"


class PlatformUserSettingsResponse(BaseModel):
    config_version: str
    mask_token: str = "******"
    items: list[PlatformUserSettingItem] = Field(default_factory=list)


class PlatformUserSettingUpdateItem(BaseModel):
    key: str = Field(..., min_length=1, max_length=128)
    value: str = Field(default="", max_length=200000)


class PlatformUserSettingsUpdateRequest(BaseModel):
    config_version: Optional[str] = None
    items: list[PlatformUserSettingUpdateItem] = Field(default_factory=list)


class InstrumentItem(BaseModel):
    id: int
    market: str
    exchange: str
    symbol: str
    name: str = ""
    asset_class: str = "stock"
    currency: str = ""
    timezone: str = ""
    is_active: bool = True
    is_hot: bool = False


class InstrumentSearchResponse(BaseModel):
    items: list[InstrumentItem] = Field(default_factory=list)
    total: int = 0


class InstrumentEnsureRequest(BaseModel):
    market: PlatformMarket
    symbol: str = Field(..., min_length=1, max_length=64)
    name: str = Field("", max_length=160)
    asset_class: Literal["stock", "etf", "index"] = "stock"
    metadata: dict[str, Any] = Field(default_factory=dict)


class StrategyItem(BaseModel):
    id: int
    owner_id: int
    name: str
    description: str = ""
    market: str
    symbol: str
    instrument_id: Optional[int] = None
    strategy_type: str
    execution_mode: str
    broker_id: str
    status: str
    initial_capital: float
    current_version_id: Optional[int] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class StrategyCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    market: PlatformMarket
    symbol: str = Field(..., min_length=1, max_length=64)
    description: str = Field("", max_length=4000)
    execution_mode: Literal["paper", "live"] = "paper"
    broker_id: Literal["paper", "alpaca", "ibkr"] = "paper"
    initial_capital: float = Field(100000.0, gt=0)
    config: dict[str, Any] = Field(default_factory=dict)


class StrategyAccountItem(BaseModel):
    """策略资金账户快照（金额精确到分）。"""

    strategy_id: int
    initial_capital: float
    cash_available: float
    cash_frozen: float
    total_cash: float
    updated_at: Optional[str] = None


class StrategyCashLedgerItem(BaseModel):
    """资金流水条目。"""

    id: int
    event_type: str
    amount: float
    cash_after: float
    frozen_after: float
    order_intent_id: Optional[int] = None
    note: str = ""
    created_at: Optional[str] = None


class StrategyPositionItem(BaseModel):
    """策略持仓条目（按当前价折算市值与浮盈）。"""

    id: int
    strategy_id: int
    instrument_id: int
    market: str = ""
    symbol: str = ""
    name: str = ""
    broker_id: str = "paper"
    side: str = "long"
    quantity: float
    avg_entry_price: float
    current_price: float
    market_value: float
    unrealized_pnl: float
    realized_pnl: float
    updated_at: Optional[str] = None


class StrategyTradeItem(BaseModel):
    """策略成交明细。"""

    id: int
    strategy_id: int
    instrument_id: int
    market: str = ""
    symbol: str = ""
    name: str = ""
    order_intent_id: Optional[int] = None
    side: str
    quantity: float
    price: float
    notional: float
    fee: float
    realized_pnl: float
    broker_id: str = "paper"
    created_at: Optional[str] = None


class StrategyInterventionItem(BaseModel):
    """人工干预条目：人工订单与其已实现盈亏。"""

    order_id: int
    strategy_id: Optional[int] = None
    market: str = ""
    symbol: str = ""
    name: str = ""
    side: str
    order_type: str = "market"
    quantity: float
    quantity_filled: float
    reference_price: float
    avg_fill_price: float
    status: str
    realized_pnl: float
    created_at: Optional[str] = None
    filled_at: Optional[str] = None


class StrategySourceSummary(BaseModel):
    """单一订单来源（自动 / 人工）的汇总。"""

    source: str
    order_count: int
    filled_count: int
    filled_quantity: float
    notional: float
    realized_pnl: float
    fee: float


class StrategyInterventionReport(BaseModel):
    """自动决策与人工干预的对比报告。"""

    auto: StrategySourceSummary
    manual: StrategySourceSummary
    items: list[StrategyInterventionItem]


class StrategyEquityPoint(BaseModel):
    """净值快照点。"""

    captured_at: Optional[str] = None
    equity: float
    realized_pnl: float
    unrealized_pnl: float
    initial_capital: float


class StrategyEquityMetrics(BaseModel):
    """净值曲线绩效指标。"""

    initial_capital: float
    current_equity: float
    total_return: float
    max_drawdown: float
    total_pnl: float
    point_count: int
    started_at: Optional[str] = None
    updated_at: Optional[str] = None


class StrategyEquityCurve(BaseModel):
    """净值曲线与绩效指标。"""

    items: list[StrategyEquityPoint]
    metrics: StrategyEquityMetrics


class StrategyVersionCreateRequest(BaseModel):
    code: str = Field(..., min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)
    parameter_schema: dict[str, Any] = Field(default_factory=dict)


class StrategyCommandRequest(BaseModel):
    command_type: Literal["start", "stop", "restart", "reconcile"]
    idempotency_key: str = Field(..., min_length=8, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)


class StrategyCommandItem(BaseModel):
    id: int
    strategy_id: int
    user_id: int
    command_type: str
    status: str
    attempts: int
    claimed_by: str = ""
    lease_expires_at: Optional[str] = None
    result: dict[str, Any] = Field(default_factory=dict)
    error_message: str = ""
    created_at: Optional[str] = None
    completed_at: Optional[str] = None


class OrderCreateRequest(BaseModel):
    market: PlatformMarket
    symbol: str = Field(..., min_length=1, max_length=64)
    side: Literal["buy", "sell"]
    quantity: float = Field(..., gt=0)
    idempotency_key: str = Field(..., min_length=8, max_length=120)
    strategy_id: Optional[int] = Field(None, ge=1)
    credential_id: Optional[int] = Field(None, ge=1)
    broker_id: Literal["paper", "alpaca", "ibkr"] = "paper"
    order_type: Literal["market", "limit"] = "market"
    limit_price: float = Field(0.0, ge=0)
    reference_price: float = Field(0.0, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrderItem(BaseModel):
    id: int
    user_id: int
    strategy_id: Optional[int] = None
    credential_id: Optional[int] = None
    instrument_id: int
    market: str = ""
    symbol: str = ""
    name: str = ""
    broker_id: str
    source: str = "manual"
    metadata: dict[str, Any] = Field(default_factory=dict)
    side: str
    order_type: str
    quantity: float
    limit_price: float
    reference_price: float
    quantity_filled: float
    avg_fill_price: float
    fee: float
    status: str
    client_order_id: str
    broker_order_id: str
    attempts: int
    error_message: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    submitted_at: Optional[str] = None
    filled_at: Optional[str] = None


class OrderListResponse(BaseModel):
    items: list[OrderItem] = Field(default_factory=list)
    total: int = 0


class BrokerCredentialCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    broker_id: Literal["paper", "alpaca", "ibkr"]
    environment: Literal["paper", "live"] = "paper"
    config: dict[str, Any] = Field(default_factory=dict)


class BrokerCredentialItem(BaseModel):
    id: int
    name: str
    broker_id: str
    environment: str
    key_hint: str = ""
    is_active: bool
    last_verified_at: Optional[str] = None
    last_error: str = ""
    created_at: Optional[str] = None


class BrokerCredentialListResponse(BaseModel):
    items: list[BrokerCredentialItem] = Field(default_factory=list)
    total: int = 0


class WorkerHealthItem(BaseModel):
    worker_id: str
    role: str
    status: str
    heartbeat_at: Optional[str] = None
    started_at: Optional[str] = None


class PlatformRuntimeHealthResponse(BaseModel):
    status: str
    process_role: str
    database_backend: str
    workers: list[WorkerHealthItem] = Field(default_factory=list)
