# -*- coding: utf-8 -*-
"""量化模拟交易 API（``/api/v1/sim``）。

覆盖：资金账户与出入金、人工下单/撤单、持仓与成交、绩效与净值、
策略配置与自动操盘（模式一）、人工干预与对比报告（模式二）、量化分析与回测。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from api.deps import get_platform_actor_optional, require_admin
from api.v1.schemas.sim import (
    SimAccountCreateRequest,
    SimAccountItem,
    SimAccountUpdateRequest,
    SimAnalysisResponse,
    SimAutoConfigRequest,
    SimAutoLogItem,
    SimAutoRunRequest,
    SimAutoRunResponse,
    SimAutoStatusResponse,
    SimBacktestItem,
    SimBacktestRunRequest,
    SimCashAdjustRequest,
    SimCashLedgerItem,
    SimEquityCurveResponse,
    SimInterventionItem,
    SimInterventionReport,
    SimOrderCreateRequest,
    SimOrderItem,
    SimPositionItem,
    SimStrategyCatalogItem,
    SimStrategyCreateRequest,
    SimStrategyItem,
    SimStrategySignalItem,
    SimStrategyStatusRequest,
    SimStrategyTuneRequest,
    SimStrategyUpdateRequest,
    SimT0Overview,
    SimTradeItem,
)
from src.sim_trading.accounts import SimAccountError, SimAccountService
from src.sim_trading.analysis import analyze_symbol
from src.sim_trading.auto_logs import SimAutoLogService
from src.sim_trading.auto_trader import SimAutoTrader
from src.sim_trading.backtest import SimBacktestService
from src.sim_trading.entry_timing import entry_timing_policy
from src.sim_trading.exit_policy import (
    DEFAULT_TRAILING_DRAWDOWN_PCT,
    DEFAULT_TRAILING_TRIGGER_PCT,
)
from src.sim_trading.orders import SimOrderService
from src.sim_trading.param_tuning import MIN_IMPROVEMENT_PCT, SimParamTuner
from src.sim_trading.performance import SimPerformanceService
from src.sim_trading.scheduler import get_sim_scheduler
from src.sim_trading.t0_auto import SimT0Trader, t0_params
from src.sim_trading.strategies import (
    STRATEGY_CATALOG,
    SimStrategyService,
    catalog_payload,
)
from src.sim_trading.universe import (
    DEFAULT_UNIVERSE_SIZE,
    risk_limits,
    select_candidates,
    snapshot_meta,
)

DEFAULT_AUTO_STRATEGY_TYPE = "momentum_follow"

router = APIRouter()


class _SimActor:
    """最小 actor 接口（仅暴露 ``id``），与既有 ``actor.id`` 调用保持一致。"""

    __slots__ = ("id",)

    def __init__(self, user_id: int) -> None:
        self.id = user_id


def sim_actor(request: Request) -> _SimActor:
    """认证并解析归属用户。

    兼容两种登录方式：平台多用户会话（按 ``actor.id`` 隔离）与遗留管理员登录
    （``ADMIN_AUTH_ENABLED``，此时归属 user_id 记为 0）。仅用 ``require_platform_user``
    会在只开管理员登录的部署上把用户挡在 401 外。
    """
    require_admin(request)
    actor = get_platform_actor_optional(request)
    return _SimActor(int(actor.id) if actor is not None else 0)


# 兼容既有 Depends(require_platform_user) 调用签名。
require_platform_user = sim_actor


def _raise(exc: Exception) -> None:
    raise HTTPException(
        status_code=getattr(exc, "status_code", 400),
        detail={"error": getattr(exc, "code", "error"), "message": str(exc)},
    ) from exc


# --------------------------------------------------------------------------- #
# 策略目录
# --------------------------------------------------------------------------- #
@router.get("/strategies/catalog", response_model=list[SimStrategyCatalogItem])
async def strategy_catalog(actor=Depends(require_platform_user)) -> list[SimStrategyCatalogItem]:
    return [SimStrategyCatalogItem(**item) for item in catalog_payload()]


# --------------------------------------------------------------------------- #
# 资金账户
# --------------------------------------------------------------------------- #
@router.get("/accounts", response_model=list[SimAccountItem])
async def list_accounts(actor=Depends(require_platform_user)) -> list[SimAccountItem]:
    rows = SimAccountService().list_accounts(user_id=int(actor.id))
    return [SimAccountItem(**row) for row in rows]


@router.get("/account", response_model=SimAccountItem)
async def get_current_account(actor=Depends(require_platform_user)) -> SimAccountItem:
    """当前登录账号的模拟账户：不存在则自动开通（不再要求手动新建）。"""
    try:
        row = SimAccountService().ensure_account(user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


# --------------------------------------------------------------------------- #
# 全自动操盘（账户级开关：启动后由后台调度按交易时段盯盘、自动选股下单）
# --------------------------------------------------------------------------- #
def _auto_strategy(account_id: int, user_id: int) -> Optional[dict]:
    rows = SimStrategyService().list_strategies(account_id=account_id, user_id=user_id)
    return rows[0] if rows else None


# 由专用请求字段承载的保留键：不允许经由 params 透传（避免两套键名并存）
_AUTO_PARAM_RESERVED = (
    "universe_size",
    "max_amplitude_pct",
    "max_turnover_rate",
    "max_change_pct",
    "max_total_position_pct",
    "entry_timing_enabled",
    "entry_min_score",
    "entry_max_day_gain_pct",
    "entry_max_percentile",
    "trailing_take_profit_enabled",
    "trailing_take_profit_trigger_pct",
    "trailing_take_profit_drawdown_pct",
    "t0_enabled",
    "t0_high_pct",
    "t0_low_pct",
    "t0_ratio",
    "t0_min_spread_pct",
    "t0_settlement_hhmm",
    "t0_max_rounds",
)


def _clean_auto_params(raw: Optional[dict]) -> dict:
    """只保留真正的策略自定义参数（接口约定为 snake_case）。

    响应里的 ``strategy.params`` 会被前端 ``toCamelCase`` 转成驼峰键，若原样回写就会与
    snake_case 键并存（``universe_size`` / ``universeSize``、``t0_enabled`` / ``t0Enabled``），
    既污染配置又多渲染出重复表单项。这里统一丢弃驼峰键与保留键。
    """
    cleaned: dict = {}
    for key, value in (raw or {}).items():
        if not isinstance(key, str) or not key.strip():
            continue
        name = key.strip()
        if name != name.lower():  # 驼峰键：响应侧转换产物，非接口约定
            continue
        if name in _AUTO_PARAM_RESERVED:
            continue
        cleaned[name] = value
    return cleaned


def _existing_snake_params(existing: Optional[dict]) -> dict:
    """读取既有配置里的 snake_case 参数（含保留键），过滤历史遗留的驼峰冗余键。"""
    raw = (existing or {}).get("params") or {}
    return {
        key: value
        for key, value in raw.items()
        if isinstance(key, str) and key and key == key.strip().lower()
    }


def _prune_params_for_type(params: dict, strategy_type: str, incoming: dict) -> dict:
    """切换策略类型时剔除**只属于旧类型**的参数（保留保留键与本次显式传入的键）。

    否则旧类型参数（如 momentum_follow 的 ma_period）会残留到新策略里，
    既污染配置又会在「操盘配置」里多渲染出无用表单项。
    """
    allowed = set((STRATEGY_CATALOG.get(strategy_type, {}).get("defaults") or {}).keys())
    allowed |= set(incoming.keys())
    return {
        key: value
        for key, value in params.items()
        if key in _AUTO_PARAM_RESERVED or key in allowed
    }


def _upsert_auto_config(
    account_id: int, user_id: int, body: SimAutoConfigRequest
) -> Optional[dict]:
    """建立/更新该账户的全自动操盘配置（一个账户一份配置）。

    参数以**既有配置为基底**再叠加本次传入项：未传的保留键保持原值，避免因请求省略字段
    而被重置为默认（历史 bug）；同时借基底清洗掉驼峰冗余键。
    """
    existing = _auto_strategy(account_id, user_id)
    service = SimStrategyService()
    params = _existing_snake_params(existing)
    params.update(_clean_auto_params(body.params))
    if body.universe_size is not None:
        params["universe_size"] = int(body.universe_size)
    if body.max_amplitude_pct is not None:
        params["max_amplitude_pct"] = float(body.max_amplitude_pct)
    if body.max_turnover_rate is not None:
        params["max_turnover_rate"] = float(body.max_turnover_rate)
    if body.max_change_pct is not None:
        params["max_change_pct"] = float(body.max_change_pct)
    for key, value in (
        ("max_total_position_pct", body.max_total_position_pct),
        ("entry_timing_enabled", body.entry_timing_enabled),
        ("entry_min_score", body.entry_min_score),
        ("entry_max_day_gain_pct", body.entry_max_day_gain_pct),
        ("entry_max_percentile", body.entry_max_percentile),
        ("trailing_take_profit_enabled", body.trailing_take_profit_enabled),
        ("trailing_take_profit_trigger_pct", body.trailing_take_profit_trigger_pct),
        ("trailing_take_profit_drawdown_pct", body.trailing_take_profit_drawdown_pct),
    ):
        if value is not None:
            params[key] = value
    for key, value in (
        ("t0_enabled", body.t0_enabled),
        ("t0_high_pct", body.t0_high_pct),
        ("t0_low_pct", body.t0_low_pct),
        ("t0_ratio", body.t0_ratio),
        ("t0_min_spread_pct", body.t0_min_spread_pct),
        ("t0_settlement_hhmm", body.t0_settlement_hhmm),
        ("t0_max_rounds", body.t0_max_rounds),
    ):
        if value is not None:
            params[key] = value

    if existing is None:
        strategy_type = body.strategy_type or DEFAULT_AUTO_STRATEGY_TYPE
        if strategy_type not in STRATEGY_CATALOG:
            raise SimAccountError("invalid_strategy_type", f"不支持的策略类型：{strategy_type}")
        return service.create_strategy(
            account_id=account_id,
            user_id=user_id,
            name="全自动操盘",
            strategy_type=strategy_type,
            symbols=body.symbols or [],
            params=params,
            auto_trade=True,
            max_position_pct=0.15 if body.max_position_pct is None else body.max_position_pct,
            stop_loss_pct=0.08 if body.stop_loss_pct is None else body.stop_loss_pct,
            take_profit_pct=0.2 if body.take_profit_pct is None else body.take_profit_pct,
        )

    strategy_type = body.strategy_type or existing["strategy_type"]
    if strategy_type not in STRATEGY_CATALOG:
        raise SimAccountError("invalid_strategy_type", f"不支持的策略类型：{strategy_type}")
    if strategy_type != existing["strategy_type"]:
        # 策略类型不可原地修改：重建配置（历史信号按账户保留，不影响追溯）
        params = _prune_params_for_type(params, strategy_type, _clean_auto_params(body.params))
        was_running = existing.get("status") == "running"
        service.delete_strategy(
            account_id=account_id, user_id=user_id, strategy_id=existing["id"]
        )
        created = service.create_strategy(
            account_id=account_id,
            user_id=user_id,
            name=existing["name"] or "全自动操盘",
            strategy_type=strategy_type,
            symbols=existing["symbols"] if body.symbols is None else body.symbols,
            params=params,
            auto_trade=True,
            max_position_pct=existing["max_position_pct"] if body.max_position_pct is None else body.max_position_pct,
            stop_loss_pct=existing["stop_loss_pct"] if body.stop_loss_pct is None else body.stop_loss_pct,
            take_profit_pct=existing["take_profit_pct"] if body.take_profit_pct is None else body.take_profit_pct,
        )
        # create_strategy 落库默认 status="stopped"，而调度只挑 running 的策略；
        # 切换类型时必须继承原运行状态，否则「自动操盘」会静默失效（界面仍显示运行中）。
        if was_running:
            return service.set_status(
                account_id=account_id,
                user_id=user_id,
                strategy_id=int(created["id"]),
                status="running",
            )
        return created

    return service.update_strategy(
        account_id=account_id,
        user_id=user_id,
        strategy_id=existing["id"],
        symbols=body.symbols,
        params=params or None,
        max_position_pct=body.max_position_pct,
        stop_loss_pct=body.stop_loss_pct,
        take_profit_pct=body.take_profit_pct,
    )


def _auto_status(account_id: int, user_id: int) -> dict:
    account = SimAccountService().get_account(account_id=account_id, user_id=user_id)
    strategy = _auto_strategy(account_id, user_id)
    params = (strategy or {}).get("params") or {}
    configured = [str(code) for code in ((strategy or {}).get("symbols") or []) if str(code)]
    universe_size = int(params.get("universe_size") or DEFAULT_UNIVERSE_SIZE)
    limits = risk_limits(params)
    entry_policy = entry_timing_policy(params)
    exit_policy = {
        "trailing_enabled": bool(params.get("trailing_take_profit_enabled", True)),
        "trailing_trigger_pct": float(
            params.get("trailing_take_profit_trigger_pct", DEFAULT_TRAILING_TRIGGER_PCT)
        ),
        "trailing_drawdown_pct": float(
            params.get("trailing_take_profit_drawdown_pct", DEFAULT_TRAILING_DRAWDOWN_PCT)
        ),
    }
    scheduler = get_sim_scheduler()
    return {
        "enabled": bool(account.get("auto_enabled")),
        "started_at": account.get("auto_started_at"),
        "last_tick_at": account.get("auto_last_tick_at"),
        "last_summary": account.get("auto_last_summary") or "",
        "tick_seconds": scheduler.interval_seconds if scheduler else 0.0,
        "running": bool(scheduler and scheduler.is_alive()),
        "strategy": strategy,
        "universe_mode": "manual" if configured else "auto",
        "universe_size": universe_size,
        "risk_limits": limits,
        "entry_policy": entry_policy,
        "exit_policy": exit_policy,
        "t0": _t0_overview(account_id, user_id),
        "candidates": [] if configured else select_candidates(limit=universe_size, **limits),
        "snapshot": snapshot_meta(),
    }


def _t0_overview(account_id: int, user_id: int) -> dict:
    """自动做 T 的配置与战绩概览（配置与风控阈值同存于策略 params）。"""
    trader = SimT0Trader()
    params = trader.params_for_account(account_id)
    stats = trader.stats(account_id=account_id, user_id=user_id)
    return {"config": t0_params(params), "stats": stats}


@router.get("/account/auto", response_model=SimAutoStatusResponse)
async def get_auto_status(actor=Depends(require_platform_user)) -> SimAutoStatusResponse:
    try:
        account = SimAccountService().ensure_account(user_id=int(actor.id))
        return SimAutoStatusResponse(**_auto_status(int(account["id"]), int(actor.id)))
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.patch("/account/auto/config", response_model=SimAutoStatusResponse)
async def update_auto_config(
    body: SimAutoConfigRequest, actor=Depends(require_platform_user)
) -> SimAutoStatusResponse:
    try:
        account = SimAccountService().ensure_account(user_id=int(actor.id))
        _upsert_auto_config(int(account["id"]), int(actor.id), body)
        return SimAutoStatusResponse(**_auto_status(int(account["id"]), int(actor.id)))
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.post("/account/auto/start", response_model=SimAutoStatusResponse)
async def start_auto(
    body: Optional[SimAutoConfigRequest] = None,
    actor=Depends(require_platform_user),
) -> SimAutoStatusResponse:
    """一键启动全自动操盘：建立配置 → 允许自动下单 → 由后台调度持续盯盘。

    首轮盯盘在后台异步执行（自动选股 + 拉取日线较慢），接口立即返回状态。
    """
    try:
        user_id = int(actor.id)
        account = SimAccountService().ensure_account(user_id=user_id)
        account_id = int(account["id"])
        strategy = _upsert_auto_config(account_id, user_id, body or SimAutoConfigRequest())
        if strategy is not None:
            SimStrategyService().set_status(
                account_id=account_id,
                user_id=user_id,
                strategy_id=int(strategy["id"]),
                status="running",
            )
        SimAccountService().set_auto_enabled(
            account_id=account_id, user_id=user_id, enabled=True
        )
        scheduler = get_sim_scheduler()
        if scheduler is not None:
            scheduler.trigger_now(account_id)
        return SimAutoStatusResponse(**_auto_status(account_id, user_id))
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.post("/account/auto/stop", response_model=SimAutoStatusResponse)
async def stop_auto(actor=Depends(require_platform_user)) -> SimAutoStatusResponse:
    try:
        user_id = int(actor.id)
        account = SimAccountService().ensure_account(user_id=user_id)
        account_id = int(account["id"])
        strategy = _auto_strategy(account_id, user_id)
        if strategy is not None:
            SimStrategyService().set_status(
                account_id=account_id,
                user_id=user_id,
                strategy_id=int(strategy["id"]),
                status="stopped",
            )
        SimAccountService().set_auto_enabled(
            account_id=account_id, user_id=user_id, enabled=False
        )
        return SimAutoStatusResponse(**_auto_status(account_id, user_id))
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.post("/accounts", response_model=SimAccountItem)
async def create_account(
    body: SimAccountCreateRequest, actor=Depends(require_platform_user)
) -> SimAccountItem:
    try:
        row = SimAccountService().create_account(
            user_id=int(actor.id),
            name=body.name,
            initial_capital=body.initial_capital,
            mode=body.mode,
            note=body.note,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


@router.get("/accounts/{account_id}", response_model=SimAccountItem)
async def get_account(
    account_id: int, actor=Depends(require_platform_user)
) -> SimAccountItem:
    try:
        row = SimAccountService().get_account(account_id=account_id, user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


@router.patch("/accounts/{account_id}", response_model=SimAccountItem)
async def update_account(
    account_id: int,
    body: SimAccountUpdateRequest,
    actor=Depends(require_platform_user),
) -> SimAccountItem:
    try:
        row = SimAccountService().update_account(
            account_id=account_id,
            user_id=int(actor.id),
            name=body.name,
            mode=body.mode,
            status=body.status,
            note=body.note,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


@router.delete("/accounts/{account_id}", status_code=204)
async def delete_account(account_id: int, actor=Depends(require_platform_user)) -> None:
    try:
        SimAccountService().delete_account(account_id=account_id, user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)


@router.post("/accounts/{account_id}/deposit", response_model=SimAccountItem)
async def deposit(
    account_id: int, body: SimCashAdjustRequest, actor=Depends(require_platform_user)
) -> SimAccountItem:
    try:
        row = SimAccountService().deposit(
            account_id=account_id, user_id=int(actor.id), amount=body.amount, note=body.note
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


@router.post("/accounts/{account_id}/withdraw", response_model=SimAccountItem)
async def withdraw(
    account_id: int, body: SimCashAdjustRequest, actor=Depends(require_platform_user)
) -> SimAccountItem:
    try:
        row = SimAccountService().withdraw(
            account_id=account_id, user_id=int(actor.id), amount=body.amount, note=body.note
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimAccountItem(**row)


@router.get("/accounts/{account_id}/ledger", response_model=list[SimCashLedgerItem])
async def list_ledger(
    account_id: int,
    limit: int = Query(200, ge=1, le=1000),
    actor=Depends(require_platform_user),
) -> list[SimCashLedgerItem]:
    try:
        rows = SimAccountService().list_ledger(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimCashLedgerItem(**row) for row in rows]


@router.get("/accounts/{account_id}/reconcile")
async def reconcile(account_id: int, actor=Depends(require_platform_user)) -> dict:
    try:
        return SimAccountService().verify_invariant(
            account_id=account_id, user_id=int(actor.id)
        )
    except SimAccountError as exc:
        _raise(exc)
        raise


# --------------------------------------------------------------------------- #
# 自动做 T（T+0 日内高抛低吸）
# --------------------------------------------------------------------------- #
def _t0_payload(trader: SimT0Trader, account_id: int, user_id: int, limit: int = 200,
                trade_date: Optional[str] = None, symbol: Optional[str] = None,
                status: Optional[str] = None) -> SimT0Overview:
    params = trader.params_for_account(account_id)
    return SimT0Overview(
        config=t0_params(params),
        stats=trader.stats(account_id=account_id, user_id=user_id),
        records=trader.list_records(
            account_id=account_id, user_id=user_id, limit=limit,
            trade_date=trade_date, symbol=symbol, status=status,
        ),
    )


@router.get("/accounts/{account_id}/t0/records", response_model=SimT0Overview)
async def list_t0_records(
    account_id: int,
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    symbol: Optional[str] = Query(None, description="标的代码"),
    status: Optional[str] = Query(None, description="open/closed/expired"),
    limit: int = Query(200, ge=1, le=1000),
    actor=Depends(require_platform_user),
) -> SimT0Overview:
    try:
        return _t0_payload(
            SimT0Trader(), account_id, int(actor.id), limit=limit,
            trade_date=trade_date, symbol=symbol, status=status,
        )
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.post("/accounts/{account_id}/t0/run", response_model=SimT0Overview)
async def run_t0_now(account_id: int, actor=Depends(require_platform_user)) -> SimT0Overview:
    """立即执行一次自动做 T（人工验证或补跑用；需已开启做 T）。"""
    try:
        trader = SimT0Trader()
        trader.run_for_account(account_id=account_id, user_id=int(actor.id))
        return _t0_payload(trader, account_id, int(actor.id), limit=100)
    except SimAccountError as exc:
        _raise(exc)
        raise


# --------------------------------------------------------------------------- #
# 持仓 / 订单 / 成交
# --------------------------------------------------------------------------- #
@router.get("/accounts/{account_id}/positions", response_model=list[SimPositionItem])
async def list_positions(
    account_id: int, actor=Depends(require_platform_user)
) -> list[SimPositionItem]:
    try:
        rows = SimOrderService().list_positions(account_id=account_id, user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)
    return [SimPositionItem(**row) for row in rows]


@router.post("/accounts/{account_id}/positions/refresh", response_model=list[SimPositionItem])
async def refresh_positions(
    account_id: int, actor=Depends(require_platform_user)
) -> list[SimPositionItem]:
    try:
        rows = SimOrderService().refresh_position_prices(
            account_id=account_id, user_id=int(actor.id)
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimPositionItem(**row) for row in rows]


@router.get("/accounts/{account_id}/orders", response_model=list[SimOrderItem])
async def list_orders(
    account_id: int,
    status: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    actor=Depends(require_platform_user),
) -> list[SimOrderItem]:
    try:
        rows = SimOrderService().list_orders(
            account_id=account_id, user_id=int(actor.id), status=status, source=source, limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimOrderItem(**row) for row in rows]


@router.post("/accounts/{account_id}/orders", response_model=SimOrderItem)
async def create_order(
    account_id: int,
    body: SimOrderCreateRequest,
    actor=Depends(require_platform_user),
) -> SimOrderItem:
    try:
        row = SimOrderService().place_order(
            account_id=account_id,
            user_id=int(actor.id),
            symbol=body.symbol,
            side=body.side,
            quantity=body.quantity,
            order_type=body.order_type,
            limit_price=body.limit_price,
            source="manual",
            strategy_id=body.strategy_id,
            reason=body.reason,
            note=body.note,
            name=body.name,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimOrderItem(**row)


@router.post("/accounts/{account_id}/orders/{order_id}/cancel", response_model=SimOrderItem)
async def cancel_order(
    account_id: int,
    order_id: int,
    actor=Depends(require_platform_user),
) -> SimOrderItem:
    try:
        row = SimOrderService().cancel_order(
            account_id=account_id, user_id=int(actor.id), order_id=order_id
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimOrderItem(**row)


@router.post("/accounts/{account_id}/orders/settle")
async def settle_orders(account_id: int, actor=Depends(require_platform_user)) -> dict:
    try:
        return SimOrderService().settle_pending_orders(
            account_id=account_id, user_id=int(actor.id)
        )
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.get("/accounts/{account_id}/trades", response_model=list[SimTradeItem])
async def list_trades(
    account_id: int,
    limit: int = Query(200, ge=1, le=2000),
    actor=Depends(require_platform_user),
) -> list[SimTradeItem]:
    try:
        rows = SimOrderService().list_trades(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimTradeItem(**row) for row in rows]


# --------------------------------------------------------------------------- #
# 绩效 / 干预对比
# --------------------------------------------------------------------------- #
@router.get("/accounts/{account_id}/equity", response_model=SimEquityCurveResponse)
async def equity_curve(
    account_id: int,
    limit: int = Query(500, ge=1, le=2000),
    actor=Depends(require_platform_user),
) -> SimEquityCurveResponse:
    try:
        row = SimPerformanceService().equity_curve(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimEquityCurveResponse(**row)


@router.get("/accounts/{account_id}/performance")
async def performance(account_id: int, actor=Depends(require_platform_user)) -> dict:
    try:
        return SimPerformanceService().summary(account_id=account_id, user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.get("/accounts/{account_id}/interventions", response_model=list[SimInterventionItem])
async def list_interventions(
    account_id: int,
    limit: int = Query(200, ge=1, le=1000),
    actor=Depends(require_platform_user),
) -> list[SimInterventionItem]:
    try:
        rows = SimOrderService().list_interventions(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimInterventionItem(**row) for row in rows]


@router.get("/accounts/{account_id}/intervention-report", response_model=SimInterventionReport)
async def intervention_report(
    account_id: int,
    limit: int = Query(100, ge=1, le=500),
    actor=Depends(require_platform_user),
) -> SimInterventionReport:
    try:
        row = SimPerformanceService().intervention_report(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimInterventionReport(**row)


# --------------------------------------------------------------------------- #
# 策略与自动操盘
# --------------------------------------------------------------------------- #
@router.get("/accounts/{account_id}/strategies", response_model=list[SimStrategyItem])
async def list_strategies(
    account_id: int, actor=Depends(require_platform_user)
) -> list[SimStrategyItem]:
    try:
        rows = SimStrategyService().list_strategies(account_id=account_id, user_id=int(actor.id))
    except SimAccountError as exc:
        _raise(exc)
    return [SimStrategyItem(**row) for row in rows]


@router.post("/accounts/{account_id}/strategies", response_model=SimStrategyItem)
async def create_strategy(
    account_id: int,
    body: SimStrategyCreateRequest,
    actor=Depends(require_platform_user),
) -> SimStrategyItem:
    try:
        row = SimStrategyService().create_strategy(
            account_id=account_id,
            user_id=int(actor.id),
            name=body.name,
            strategy_type=body.strategy_type,
            symbols=body.symbols,
            params=body.params,
            auto_trade=body.auto_trade,
            max_position_pct=body.max_position_pct,
            stop_loss_pct=body.stop_loss_pct,
            take_profit_pct=body.take_profit_pct,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimStrategyItem(**row)


@router.post("/accounts/{account_id}/strategies/{strategy_id}/tune")
async def tune_strategy_params(
    account_id: int,
    strategy_id: int,
    body: SimStrategyTuneRequest,
    actor=Depends(require_platform_user),
) -> dict:
    """策略参数自动寻优：有界网格搜索 + 样本外确认；默认只试算，``apply=True`` 才写回。"""
    try:
        import asyncio

        return await asyncio.to_thread(
            SimParamTuner().tune,
            account_id=account_id,
            user_id=int(actor.id),
            strategy_id=strategy_id,
            apply=bool(body.apply),
            symbols=body.symbols,
            min_improvement_pct=(
                body.min_improvement_pct
                if body.min_improvement_pct is not None
                else MIN_IMPROVEMENT_PCT
            ),
        )
    except SimAccountError as exc:
        _raise(exc)
        raise


@router.patch("/accounts/{account_id}/strategies/{strategy_id}", response_model=SimStrategyItem)
async def update_strategy(
    account_id: int,
    strategy_id: int,
    body: SimStrategyUpdateRequest,
    actor=Depends(require_platform_user),
) -> SimStrategyItem:
    try:
        row = SimStrategyService().update_strategy(
            account_id=account_id,
            user_id=int(actor.id),
            strategy_id=strategy_id,
            name=body.name,
            symbols=body.symbols,
            params=body.params,
            auto_trade=body.auto_trade,
            max_position_pct=body.max_position_pct,
            stop_loss_pct=body.stop_loss_pct,
            take_profit_pct=body.take_profit_pct,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimStrategyItem(**row)


@router.delete("/accounts/{account_id}/strategies/{strategy_id}", status_code=204)
async def delete_strategy(
    account_id: int, strategy_id: int, actor=Depends(require_platform_user)
) -> None:
    try:
        SimStrategyService().delete_strategy(
            account_id=account_id, user_id=int(actor.id), strategy_id=strategy_id
        )
    except SimAccountError as exc:
        _raise(exc)


@router.post("/accounts/{account_id}/strategies/{strategy_id}/status", response_model=SimStrategyItem)
async def set_strategy_status(
    account_id: int,
    strategy_id: int,
    body: SimStrategyStatusRequest,
    actor=Depends(require_platform_user),
) -> SimStrategyItem:
    try:
        row = SimStrategyService().set_status(
            account_id=account_id,
            user_id=int(actor.id),
            strategy_id=strategy_id,
            status=body.status,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimStrategyItem(**row)


@router.get("/accounts/{account_id}/signals", response_model=list[SimStrategySignalItem])
async def list_signals(
    account_id: int,
    strategy_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(100, ge=1, le=500),
    actor=Depends(require_platform_user),
) -> list[SimStrategySignalItem]:
    try:
        rows = SimStrategyService().list_signals(
            account_id=account_id, user_id=int(actor.id), strategy_id=strategy_id, limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimStrategySignalItem(**row) for row in rows]


@router.post("/accounts/{account_id}/auto/run", response_model=SimAutoRunResponse)
async def run_auto(
    account_id: int,
    body: SimAutoRunRequest,
    actor=Depends(require_platform_user),
) -> SimAutoRunResponse:
    try:
        row = SimAutoTrader().run_tick(
            account_id=account_id,
            user_id=int(actor.id),
            strategy_ids=body.strategy_ids,
            trigger="manual",
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimAutoRunResponse(**row)


@router.get(
    "/accounts/{account_id}/auto/logs",
    response_model=list[SimAutoLogItem],
)
async def list_auto_logs(
    account_id: int,
    limit: int = Query(100, ge=1, le=500),
    status: str = Query("", max_length=16),
    trigger: str = Query("", max_length=16),
    actor=Depends(require_platform_user),
) -> list[SimAutoLogItem]:
    """读取自动量化操盘逐轮决策日志，用于回放、评估和后续策略迭代。"""
    try:
        rows = SimAutoLogService().list_logs(
            account_id=account_id,
            user_id=int(actor.id),
            limit=limit,
            status=status,
            trigger=trigger,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail={"error": "account_not_found", "message": str(exc)},
        ) from exc
    return [SimAutoLogItem(**row) for row in rows]


# --------------------------------------------------------------------------- #
# 量化分析
# --------------------------------------------------------------------------- #
@router.get("/analysis/{symbol}", response_model=SimAnalysisResponse)
async def analysis(symbol: str, actor=Depends(require_platform_user)) -> SimAnalysisResponse:
    try:
        row = analyze_symbol(symbol)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail={"error": "invalid_symbol", "message": str(exc)}
        ) from exc
    return SimAnalysisResponse(**row)


# --------------------------------------------------------------------------- #
# 回测
# --------------------------------------------------------------------------- #
@router.get("/accounts/{account_id}/backtests", response_model=list[SimBacktestItem])
async def list_backtests(
    account_id: int,
    limit: int = Query(50, ge=1, le=200),
    actor=Depends(require_platform_user),
) -> list[SimBacktestItem]:
    try:
        rows = SimBacktestService().list_runs(
            account_id=account_id, user_id=int(actor.id), limit=limit
        )
    except SimAccountError as exc:
        _raise(exc)
    return [SimBacktestItem(**row) for row in rows]


@router.post("/accounts/{account_id}/backtests", response_model=SimBacktestItem)
async def run_backtest(
    account_id: int,
    body: SimBacktestRunRequest,
    actor=Depends(require_platform_user),
) -> SimBacktestItem:
    try:
        row = SimBacktestService().run(
            account_id=account_id,
            user_id=int(actor.id),
            strategy_type=body.strategy_type,
            symbol=body.symbol,
            params=body.params,
            initial_capital=body.initial_capital,
            stop_loss_pct=body.stop_loss_pct,
            take_profit_pct=body.take_profit_pct,
            name=body.name,
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimBacktestItem(**row)


@router.get("/accounts/{account_id}/backtests/{run_id}", response_model=SimBacktestItem)
async def get_backtest(
    account_id: int, run_id: int, actor=Depends(require_platform_user)
) -> SimBacktestItem:
    try:
        row = SimBacktestService().get_run(
            account_id=account_id, user_id=int(actor.id), run_id=run_id
        )
    except SimAccountError as exc:
        _raise(exc)
    return SimBacktestItem(**row)


@router.delete("/accounts/{account_id}/backtests/{run_id}", status_code=204)
async def delete_backtest(
    account_id: int, run_id: int, actor=Depends(require_platform_user)
) -> None:
    try:
        SimBacktestService().delete_run(
            account_id=account_id, user_id=int(actor.id), run_id=run_id
        )
    except SimAccountError as exc:
        _raise(exc)
