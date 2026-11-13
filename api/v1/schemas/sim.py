# -*- coding: utf-8 -*-
"""Schemas for the quantitative simulation-trading module (``/api/v1/sim``)."""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

AccountMode = Literal["manual", "auto", "hybrid"]


class SimEquitySnapshot(BaseModel):
    cash_available: float = 0.0
    cash_frozen: float = 0.0
    cash_total: float = 0.0
    market_value: float = 0.0
    cost_value: float = 0.0
    equity: float = 0.0
    initial_capital: float = 0.0
    net_deposit: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_pnl: float = 0.0
    total_return_pct: float = 0.0


class SimAccountItem(BaseModel):
    id: int
    user_id: int
    name: str
    mode: str
    status: str
    note: str = ""
    initial_capital: float
    cash_available: float
    cash_frozen: float
    realized_pnl: float
    auto_enabled: bool = False
    auto_started_at: Optional[str] = None
    auto_last_tick_at: Optional[str] = None
    auto_last_summary: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    equity: Optional[SimEquitySnapshot] = None


class SimAccountCreateRequest(BaseModel):
    name: str = Field("模拟账户", max_length=128)
    initial_capital: float = Field(..., gt=0, description="初始模拟资金")
    mode: AccountMode = "hybrid"
    note: str = Field("", max_length=255)


class SimAccountUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=128)
    mode: Optional[AccountMode] = None
    status: Optional[Literal["active", "archived"]] = None
    note: Optional[str] = Field(None, max_length=255)


class SimCashAdjustRequest(BaseModel):
    amount: float = Field(..., gt=0)
    note: str = Field("", max_length=255)


class SimCashLedgerItem(BaseModel):
    id: int
    event_type: str
    amount: float
    cash_after: float
    frozen_after: float
    ref_type: str = ""
    ref_id: Optional[int] = None
    order_id: Optional[int] = None
    symbol: str = ""
    name: str = ""
    market: str = ""
    side: str = ""
    order_type: str = ""
    quantity: float = 0.0
    quantity_filled: float = 0.0
    reference_price: float = 0.0
    avg_fill_price: float = 0.0
    order_status: str = ""
    source: str = ""
    strategy_id: Optional[int] = None
    reason: str = ""
    note: str = ""
    created_at: Optional[str] = None


class SimPositionItem(BaseModel):
    id: int
    account_id: int
    symbol: str
    name: str = ""
    market: str = "cn"
    quantity: float
    available_quantity: float = 0.0
    frozen_quantity: float = 0.0
    avg_cost: float
    last_price: float
    market_value: float
    unrealized_pnl: float
    pnl_pct: float = 0.0
    realized_pnl: float = 0.0
    updated_at: Optional[str] = None


class SimOrderItem(BaseModel):
    id: int
    account_id: int
    symbol: str
    name: str = ""
    market: str = "cn"
    side: str
    order_type: str
    quantity: float
    limit_price: float = 0.0
    reference_price: float = 0.0
    effective_date: str = ""
    reference_source: str = ""
    quantity_filled: float = 0.0
    avg_fill_price: float = 0.0
    fee: float = 0.0
    realized_pnl: float = 0.0
    status: str
    source: str
    strategy_id: Optional[int] = None
    reason: str = ""
    error_message: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    filled_at: Optional[str] = None
    pending_hint: Optional[str] = None
    # 人工买入建仓单的「撤销窗口」只读字段（仅 manual+buy+filled 给出真实值）
    manual_undo_eligible: bool = False
    manual_undo_deadline: Optional[str] = None
    manual_undo_remaining_seconds: Optional[int] = None
    # 撤销建仓（cancel_order 走撤销分支时）的附加返回字段
    reverted_quantity: Optional[float] = None
    revert_partial: bool = False
    # 该单是否被「10 分钟内撤销建仓」回滚过；undo_detail 为可读的撤销原因
    undo_reverted: bool = False
    undo_detail: Optional[str] = None


class SimOrderCreateRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    side: Literal["buy", "sell"]
    quantity: float = Field(..., gt=0)
    order_type: Literal["market", "limit"] = "market"
    limit_price: float = Field(0.0, ge=0)
    name: str = Field("", max_length=64)
    reason: str = Field("", max_length=255)
    note: str = Field("", max_length=255)
    strategy_id: Optional[int] = Field(None, ge=1)


class SimTradeItem(BaseModel):
    id: int
    account_id: int
    order_id: Optional[int] = None
    symbol: str
    name: str = ""
    side: str
    price: float
    quantity: float
    notional: float
    fee: float
    realized_pnl: float
    source: str
    strategy_id: Optional[int] = None
    created_at: Optional[str] = None


class SimInterventionItem(BaseModel):
    id: int
    account_id: int
    strategy_id: Optional[int] = None
    order_id: Optional[int] = None
    actor: str
    action: str
    detail_json: str = ""
    note: str = ""
    created_at: Optional[str] = None


class SimEquityPoint(BaseModel):
    captured_at: Optional[str] = None
    cash: float = 0.0
    market_value: float = 0.0
    equity: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    initial_capital: float = 0.0


class SimEquityCurveResponse(BaseModel):
    items: list[SimEquityPoint] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    current: dict[str, Any] = Field(default_factory=dict)


class SimSourceSummary(BaseModel):
    source: str
    order_count: int = 0
    filled_count: int = 0
    filled_quantity: float = 0.0
    notional: float = 0.0
    realized_pnl: float = 0.0
    fee: float = 0.0


class SimInterventionReport(BaseModel):
    auto: SimSourceSummary
    manual: SimSourceSummary
    items: list[SimOrderItem] = Field(default_factory=list)


class SimStrategyCatalogItem(BaseModel):
    type: str
    label: str
    description: str
    defaults: dict[str, Any] = Field(default_factory=dict)


class SimStrategyItem(BaseModel):
    id: int
    account_id: int
    name: str
    strategy_type: str
    strategy_label: str = ""
    symbols: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    status: str
    auto_trade: bool = True
    max_position_pct: float = 0.0
    stop_loss_pct: float = 0.0
    take_profit_pct: float = 0.0
    last_run_at: Optional[str] = None
    last_signal: str = ""
    error_message: str = ""
    created_at: Optional[str] = None


class SimStrategyCreateRequest(BaseModel):
    name: str = Field("", max_length=128)
    strategy_type: str = Field(..., min_length=1, max_length=32)
    symbols: list[str] = Field(..., min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    auto_trade: bool = True
    max_position_pct: float = Field(0.2, gt=0, le=1.0)
    stop_loss_pct: float = Field(0.08, ge=0, le=1.0)
    take_profit_pct: float = Field(0.2, ge=0, le=5.0)


class SimStrategyUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=128)
    symbols: Optional[list[str]] = None
    params: Optional[dict[str, Any]] = None
    auto_trade: Optional[bool] = None
    max_position_pct: Optional[float] = Field(None, gt=0, le=1.0)
    stop_loss_pct: Optional[float] = Field(None, ge=0, le=1.0)
    take_profit_pct: Optional[float] = Field(None, ge=0, le=5.0)


class SimStrategyStatusRequest(BaseModel):
    status: Literal["running", "stopped"]


class SimStrategySignalItem(BaseModel):
    id: int
    strategy_id: int
    account_id: int
    symbol: str
    action: str
    quantity: float
    price: float
    reason: str = ""
    indicators: dict[str, Any] = Field(default_factory=dict)
    executed_order_id: Optional[int] = None
    created_at: Optional[str] = None


class SimAutoRunRequest(BaseModel):
    strategy_ids: Optional[list[int]] = None


class SimStrategyTuneRequest(BaseModel):
    """策略参数自动寻优（默认只试算，apply=True 才写回）。"""

    apply: bool = False
    symbols: Optional[list[str]] = None
    min_improvement_pct: Optional[float] = Field(None, ge=0, le=50)


class SimAutoConfigRequest(BaseModel):
    """全自动操盘配置（省略即保持原值；symbols 为空 = 自动选股）。"""

    strategy_type: Optional[str] = Field(None, min_length=1, max_length=32)
    symbols: Optional[list[str]] = None
    params: Optional[dict[str, Any]] = None
    max_position_pct: Optional[float] = Field(None, gt=0, le=1.0)
    stop_loss_pct: Optional[float] = Field(None, ge=0, le=1.0)
    take_profit_pct: Optional[float] = Field(None, ge=0, le=5.0)
    universe_size: Optional[int] = Field(None, ge=1, le=50)
    max_amplitude_pct: Optional[float] = Field(None, gt=0, le=50)
    max_turnover_rate: Optional[float] = Field(None, gt=0, le=100)
    max_change_pct: Optional[float] = Field(None, gt=0, le=50)
    max_total_position_pct: Optional[float] = Field(None, gt=0, le=1.0)
    entry_timing_enabled: Optional[bool] = None
    entry_min_score: Optional[float] = Field(None, ge=0, le=100)
    entry_max_day_gain_pct: Optional[float] = Field(None, ge=0, le=20)
    entry_max_percentile: Optional[float] = Field(None, gt=0, le=1.0)
    trailing_take_profit_enabled: Optional[bool] = None
    trailing_take_profit_trigger_pct: Optional[float] = Field(None, ge=0, le=5.0)
    trailing_take_profit_drawdown_pct: Optional[float] = Field(None, gt=0, le=1.0)
    # 自动做 T（T+0 日内高抛低吸）
    t0_enabled: Optional[bool] = None
    t0_high_pct: Optional[float] = Field(None, gt=0.5, le=1.0)
    t0_low_pct: Optional[float] = Field(None, ge=0.0, lt=0.5)
    t0_ratio: Optional[float] = Field(None, gt=0, le=1.0)
    t0_min_spread_pct: Optional[float] = Field(None, gt=0, le=20)
    t0_settlement_hhmm: Optional[str] = Field(None, min_length=4, max_length=5)
    t0_max_rounds: Optional[int] = Field(None, ge=1, le=10)
    # 甲乙综合评分门禁（默认关闭；启用后按综合评分/预测置信度决定是否开新仓）
    composite_gate_enabled: Optional[bool] = None
    composite_min_score: Optional[float] = Field(None, ge=0, le=100)
    composite_min_prediction_confidence: Optional[float] = Field(None, ge=0, le=100)
    composite_require_prediction: Optional[bool] = None


class SimT0RecordItem(BaseModel):
    """一次做 T 闭环（或未闭环）记录；``result`` 只按真实成交价与费用结算。"""

    id: int
    symbol: str
    name: str = ""
    trade_date: str = ""
    direction: str = ""
    status: str = ""
    open_side: str = ""
    open_price: float = 0.0
    open_quantity: float = 0.0
    open_percentile: float = 0.0
    open_order_id: Optional[int] = None
    opened_at: Optional[str] = None
    close_side: str = ""
    close_price: float = 0.0
    close_quantity: float = 0.0
    close_percentile: float = 0.0
    close_order_id: Optional[int] = None
    closed_at: Optional[str] = None
    spread_pct: float = 0.0
    fee_total: float = 0.0
    pnl: float = 0.0
    result: str = ""
    note: str = ""


class SimT0Overview(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    records: list[SimT0RecordItem] = Field(default_factory=list)


class SimAutoCandidateItem(BaseModel):
    code: str
    name: str = ""
    close: float = 0.0
    probability_pct: float = 0.0
    risk_reward_ratio: float = 0.0
    trend_score: float = 0.0
    amount_yi: float = 0.0
    amplitude_pct: float = 0.0
    turnover_rate: float = 0.0
    change_pct: float = 0.0
    risk_level: str = ""
    grade: str = ""
    score: float = 0.0
    entry_score: float = 0.0
    entry_label: str = ""
    entry_reasons: list[str] = Field(default_factory=list)
    reason: str = ""
    # ── 甲乙综合评分（后台批量预计算；快照不可用时字段为空）──
    prediction: Optional[dict[str, Any]] = None   # 预测四价 开/高/低/收 + 口径 + 置信度
    composite_score: Optional[float] = None
    rating: Optional[str] = None
    rating_label: Optional[str] = None
    score_dimensions: dict[str, Any] = Field(default_factory=dict)
    score_reasons: list[str] = Field(default_factory=list)
    missing_dimensions: list[str] = Field(default_factory=list)
    fundamentals: Optional[dict[str, Any]] = None   # PE/PB/ROE/股息率/市值等结构化基本面
    # ── 选股基准溯源（2026-10-16：模拟盘以「四价强弱榜」为基准）──
    source: str = ""                                 # four_price=榜内标的 / 空=量化精排补齐
    four_price: Optional[dict[str, Any]] = None       # 榜位、预期涨幅、概率、档位、目标日、写入时间


class SimAutoStatusResponse(BaseModel):
    enabled: bool = False
    started_at: Optional[str] = None
    last_tick_at: Optional[str] = None
    last_summary: str = ""
    tick_seconds: float = 0.0
    running: bool = False
    strategy: Optional[SimStrategyItem] = None
    universe_mode: str = "auto"
    universe_size: int = 10
    risk_limits: dict[str, float] = Field(default_factory=dict)
    entry_policy: dict[str, Any] = Field(default_factory=dict)
    exit_policy: dict[str, Any] = Field(default_factory=dict)
    t0: dict[str, Any] = Field(default_factory=dict)
    candidates: list[SimAutoCandidateItem] = Field(default_factory=list)
    snapshot: dict[str, Any] = Field(default_factory=dict)
    # 选股基准：four_price=四价强弱榜为基准（榜内标的优先），quant=退回纯量化精排
    selection_basis: str = "quant"
    four_price_rank: dict[str, Any] = Field(default_factory=dict)


class SimAutoRunResponse(BaseModel):
    account_id: int
    executed: list[SimOrderItem] = Field(default_factory=list)
    signals: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    equity: dict[str, Any] = Field(default_factory=dict)


class SimFollowPreset(BaseModel):
    """跟随清单里一只标的的完整预设参数（全部由服务端算好，前端只展示/确认）。"""

    symbol: str
    name: str = ""
    close: float = 0.0
    buy_price: float = 0.0
    buy_quantity: float = 0.0
    buy_amount: float = 0.0
    sell_price: float = 0.0
    sell_amount: float = 0.0
    expected_profit_amount: float = 0.0
    expected_profit_pct: float = 0.0
    stop_price: float = 0.0
    pred_low: float = 0.0
    pred_high: float = 0.0
    pred_target_date: str = ""
    pred_source: str = ""
    pred_source_label: str = ""
    score: float = 0.0
    entry_score: float = 0.0
    entry_label: str = ""
    entry_reasons: list[str] = Field(default_factory=list)
    probability_pct: float = 0.0
    risk_reward_ratio: float = 0.0
    trend_score: float = 0.0
    amplitude_pct: float = 0.0
    turnover_rate: float = 0.0
    change_pct: float = 0.0
    grade: str = ""
    logic: str = ""
    risk: str = ""
    lot_size: int = 100
    budget: float = 0.0
    budget_pct: float = 0.0
    generated_at: str = ""
    # 该标的是否已经被本账户跟随（含状态），供清单禁用按钮
    followed: Optional[dict[str, Any]] = None
    followed_status: Optional[str] = None
    followed_status_label: Optional[str] = None


class SimFollowPlanItem(BaseModel):
    """已跟随的计划记录（含跟随那一刻冻结的预设参数）。"""

    id: int
    account_id: int
    symbol: str
    name: str = ""
    status: str
    status_label: str = ""
    buy_price: float = 0.0
    buy_quantity: float = 0.0
    sell_price: float = 0.0
    stop_price: float = 0.0
    buy_target_date: str = ""
    sell_target_date: str = ""
    source: str = ""
    source_label: str = ""
    buy_order_id: Optional[int] = None
    sell_order_id: Optional[int] = None
    filled_buy_price: float = 0.0
    filled_sell_price: float = 0.0
    realized_pnl: float = 0.0
    closed_at: Optional[str] = None
    note: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    preset: dict[str, Any] = Field(default_factory=dict)


class SimFollowPlanListResponse(BaseModel):
    account_id: int
    generated_at: str = ""
    trade_date: str = ""
    data_source: str = ""
    budget_per_plan: float = 0.0
    budget_pct: float = 0.0
    lot_size: int = 100
    stop_loss_pct: float = 0.0
    tolerance_pct: float = 0.0
    equity: dict[str, Any] = Field(default_factory=dict)
    plans: list[SimFollowPreset] = Field(default_factory=list)
    followed: list[SimFollowPlanItem] = Field(default_factory=list)


class SimFollowRequest(BaseModel):
    """一键跟随：只允许微调数量（手数取整），价格一律用服务端预设值。"""

    symbol: str = Field(..., min_length=1, max_length=32)
    quantity: Optional[float] = Field(None, gt=0)


class SimFollowExecuteResponse(BaseModel):
    """跟随执行结果：冻结后的计划 + 刚下出的买入委托。"""

    plan: SimFollowPlanItem
    order: SimOrderItem


class SimFollowDeleteResponse(BaseModel):
    """删除/清除跟随记录的结果（只影响展示记录，不动委托与成交）。"""

    deleted: int = 0
    plan_id: Optional[int] = None


class SimAutoLogItem(BaseModel):
    """一轮自动操盘的完整决策日志，可回放选股、信号、下单与权益结果。"""

    id: int
    account_id: int
    user_id: int
    strategy_id: Optional[int] = None
    trigger: str = "scheduler"
    status: str = "completed"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    duration_ms: int = 0
    trade_date: str = ""
    universe_size: int = 0
    candidate_count: int = 0
    signal_count: int = 0
    executed_count: int = 0
    filled_count: int = 0
    error_count: int = 0
    t0_opened: int = 0
    t0_closed: int = 0
    summary: str = ""
    t0_summary: str = ""
    config: dict[str, Any] = Field(default_factory=dict)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    signals: list[dict[str, Any]] = Field(default_factory=list)
    executed: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    equity: dict[str, Any] = Field(default_factory=dict)
    error_message: str = ""
    created_at: Optional[str] = None


class SimAnalysisResponse(BaseModel):
    symbol: str
    name: str = ""
    available: bool = True
    error: Optional[str] = None
    price: Optional[float] = None
    last_close: Optional[float] = None
    change_pct: Optional[float] = None
    bias: str = "中性"
    score: int = 0
    reasons: list[str] = Field(default_factory=list)
    indicators: dict[str, Any] = Field(default_factory=dict)
    prediction: dict[str, Any] = Field(default_factory=dict)
    bars: int = 0
    updated_at: str = ""


class SimBacktestRunRequest(BaseModel):
    strategy_type: str = Field(..., min_length=1, max_length=32)
    symbol: str = Field(..., min_length=1, max_length=32)
    params: dict[str, Any] = Field(default_factory=dict)
    initial_capital: float = Field(100000.0, gt=0)
    stop_loss_pct: float = Field(0.08, ge=0, le=1.0)
    take_profit_pct: float = Field(0.2, ge=0, le=5.0)
    name: str = Field("", max_length=128)


class SimBacktestItem(BaseModel):
    id: int
    account_id: int
    name: str
    strategy_type: str
    strategy_label: str = ""
    symbols: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    start_date: str = ""
    end_date: str = ""
    initial_capital: float = 0.0
    final_equity: float = 0.0
    metrics: dict[str, Any] = Field(default_factory=dict)
    status: str = "done"
    error_message: str = ""
    created_at: Optional[str] = None
    equity_curve: Optional[list[dict[str, Any]]] = None
    trades: Optional[list[dict[str, Any]]] = None
