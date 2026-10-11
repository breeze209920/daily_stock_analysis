# -*- coding: utf-8 -*-
"""模拟资金账户：初始资金入账、出入金、资金冻结/释放与成交结算。

口径
    - 金额一律 ``Decimal`` 精确到分，落库 ``Numeric(18, 2)``；
    - **流水即事实**：``sum(ledger.amount) == account.cash_available``，每条流水记录变动后的可用与冻结额；
    - 买入按下单估算成本冻结（名义金额 + 佣金（不足最低按最低）+ 滑点缓冲），
      成交时按实际成交额结算并退回多冻结部分；卖出只冻结数量（见 ``orders.py``），成交后资金入账；
    - 历史账户不存在时按账户 ``initial_capital`` 懒创建，避免老数据无法使用。
"""

from __future__ import annotations

import os
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

from sqlalchemy import func, select

from src.core.trading_costs import (
    COMMISSION_RATE,
    DEFAULT_SLIPPAGE,
    MIN_COMMISSION,
)
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import (
    SimAccount,
    SimCashLedger,
    SimOrder,
    SimPosition,
    SimStrategy,
    iso_utc,
    utcnow_naive,
)

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
FEE_BUFFER_RATE = Decimal(str(COMMISSION_RATE)) + Decimal(str(DEFAULT_SLIPPAGE))
ACCOUNT_MODES = frozenset({"manual", "auto", "hybrid"})
# 登录账号自动开通模拟账户时的默认名称与初始资金（可用环境变量覆盖）
DEFAULT_ACCOUNT_NAME = "模拟账户"
DEFAULT_INITIAL_CAPITAL = float(os.getenv("SIM_TRADING_INITIAL_CAPITAL", "100000"))


def to_money(value: Any) -> Decimal:
    """任意数值 → 精确到分的 Decimal（四舍五入，消除 float 尾差）。"""
    if isinstance(value, Decimal):
        return value.quantize(CENT, rounding=ROUND_HALF_UP)
    try:
        return Decimal(str(value if value is not None else 0)).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
    except Exception:  # noqa: BLE001 - 非法输入按 0 处理
        return ZERO


def to_float(value: Any) -> float:
    return float(to_money(value))


def estimate_fee(price: Any, quantity: Any) -> Decimal:
    """按 A 股费率估算佣金（买卖双向，不足最低佣金按最低）。"""
    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    if notional <= 0:
        return ZERO
    return to_money(max(notional * Decimal(str(COMMISSION_RATE)), Decimal(str(MIN_COMMISSION))))


def estimate_sell_tax(price: Any, quantity: Any) -> Decimal:
    """卖出印花税（仅卖出收，千分之一）。"""
    from src.core.trading_costs import STAMP_DUTY_RATE

    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    if notional <= 0:
        return ZERO
    return to_money(notional * Decimal(str(STAMP_DUTY_RATE)))


def estimate_buy_cost(price: Any, quantity: Any) -> Decimal:
    """买入所需资金上限（名义金额 + 佣金 + 滑点缓冲），用于冻结。"""
    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    if notional <= 0:
        return ZERO
    commission = estimate_fee(price, quantity)
    return to_money(notional + commission + to_money(notional * FEE_BUFFER_RATE))


def actual_buy_cost(price: Any, quantity: Any) -> tuple[Decimal, Decimal]:
    """买入实际支出 = (成交额, 佣金)；合计为真实扣款。"""
    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    fee = estimate_fee(price, quantity)
    return notional, fee


def actual_sell_proceeds(price: Any, quantity: Any) -> tuple[Decimal, Decimal, Decimal]:
    """卖出净收入 = 成交额 - 佣金 - 印花税（返回 (成交额, 费用合计, 净收入)）。"""
    notional = to_money(Decimal(str(price or 0)) * Decimal(str(quantity or 0)))
    fee = to_money(estimate_fee(price, quantity) + estimate_sell_tax(price, quantity))
    return notional, fee, to_money(notional - fee)


# --------------------------------------------------------------------------- #
# 内部账务原语
# --------------------------------------------------------------------------- #
def _apply_cash_delta(
    session,
    account: SimAccount,
    *,
    event_type: str,
    amount: Decimal,
    frozen_delta: Decimal = ZERO,
    ref_type: str = "",
    ref_id: Optional[int] = None,
    note: str = "",
) -> SimCashLedger:
    account.cash_available = to_money(account.cash_available + amount)
    account.cash_frozen = to_money(account.cash_frozen + frozen_delta)
    account.updated_at = utcnow_naive()
    row = SimCashLedger(
        account_id=account.id,
        event_type=event_type,
        amount=to_money(amount),
        cash_after=account.cash_available,
        frozen_after=account.cash_frozen,
        ref_type=ref_type,
        ref_id=ref_id,
        note=note,
    )
    session.add(row)
    return row


def freeze_cash(
    session,
    account: SimAccount,
    amount: Decimal,
    *,
    ref_id: Optional[int] = None,
    note: str = "下单冻结资金",
) -> None:
    _apply_cash_delta(
        session,
        account,
        event_type="freeze",
        amount=-to_money(amount),
        frozen_delta=to_money(amount),
        ref_type="order",
        ref_id=ref_id,
        note=note,
    )


def settle_buy(
    session,
    account: SimAccount,
    *,
    reserved: Decimal,
    price: Any,
    quantity: Any,
    ref_id: Optional[int] = None,
) -> Decimal:
    """买入成交结算：扣实际成本、释放全部冻结、退回多冻结部分。返回费用合计。"""
    notional, fee = actual_buy_cost(price, quantity)
    spent = to_money(notional + fee)
    refund = to_money(reserved - spent)
    _apply_cash_delta(
        session,
        account,
        event_type="buy",
        amount=refund,
        frozen_delta=-to_money(reserved),
        ref_type="order",
        ref_id=ref_id,
        note=f"买入成交 {quantity}@{to_float(price):.2f}",
    )
    return fee


def settle_sell(
    session,
    account: SimAccount,
    *,
    price: Any,
    quantity: Any,
    ref_id: Optional[int] = None,
) -> tuple[Decimal, Decimal]:
    """卖出成交结算：净收入入账。返回 (费用合计, 净收入)。"""
    _notional, fee, proceeds = actual_sell_proceeds(price, quantity)
    _apply_cash_delta(
        session,
        account,
        event_type="sell",
        amount=proceeds,
        ref_type="order",
        ref_id=ref_id,
        note=f"卖出成交 {quantity}@{to_float(price):.2f}",
    )
    return fee, proceeds


def compute_equity(session, account: SimAccount) -> dict[str, float]:
    """当前净值 = 可用资金 + 冻结资金 + 持仓市值。

    ``net_deposit`` 为累计净入金（入金 - 出金），是收益率与总盈亏的基准：
    只有它才能反映「用户实际投入了多少钱」，避免把后续追加资金算成收益。
    """
    positions = list(
        session.scalars(
            select(SimPosition).where(SimPosition.account_id == int(account.id))
        ).all()
    )
    market_value = ZERO
    cost_value = ZERO
    for position in positions:
        qty = float(position.quantity or 0.0)
        price = to_money(position.last_price or 0)
        market_value += to_money(price * Decimal(str(qty)))
        cost_value += to_money(to_money(position.avg_cost) * Decimal(str(qty)))
    cash = to_money(account.cash_available) + to_money(account.cash_frozen)
    equity = to_money(cash + market_value)
    invested = to_money(
        session.scalar(
            select(func.coalesce(func.sum(SimCashLedger.amount), 0)).where(
                SimCashLedger.account_id == int(account.id),
                SimCashLedger.event_type.in_(("deposit", "withdraw")),
            )
        )
    )
    baseline = invested if invested > 0 else to_money(account.initial_capital)
    return {
        "cash_available": to_float(account.cash_available),
        "cash_frozen": to_float(account.cash_frozen),
        "cash_total": to_float(cash),
        "market_value": to_float(market_value),
        "cost_value": to_float(cost_value),
        "equity": to_float(equity),
        "initial_capital": to_float(account.initial_capital),
        "net_deposit": to_float(baseline),
        "realized_pnl": to_float(account.realized_pnl),
        "unrealized_pnl": to_float(market_value - cost_value),
        "total_pnl": to_float(equity - baseline),
        "total_return_pct": to_float(
            to_money((equity / baseline - 1) * 100) if baseline > 0 else ZERO
        ),
    }


def get_account_row(session, account_id: int) -> Optional[SimAccount]:
    return session.scalar(select(SimAccount).where(SimAccount.id == int(account_id)))


# --------------------------------------------------------------------------- #
# 对外服务
# --------------------------------------------------------------------------- #
class SimAccountError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def serialize_account(account: SimAccount, equity: Optional[dict[str, float]] = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": int(account.id),
        "user_id": int(account.user_id or 0),
        "name": account.name,
        "mode": account.mode,
        "status": account.status,
        "note": account.note,
        "initial_capital": to_float(account.initial_capital),
        "cash_available": to_float(account.cash_available),
        "cash_frozen": to_float(account.cash_frozen),
        "realized_pnl": to_float(account.realized_pnl),
        "auto_enabled": bool(account.auto_enabled),
        "auto_started_at": iso_utc(account.auto_started_at),
        "auto_last_tick_at": iso_utc(account.auto_last_tick_at),
        "auto_last_summary": account.auto_last_summary,
        "created_at": iso_utc(account.created_at),
        "updated_at": iso_utc(account.updated_at),
    }
    if equity is not None:
        payload["equity"] = equity
    return payload


def serialize_ledger(
    row: SimCashLedger,
    order: Optional[SimOrder] = None,
) -> dict[str, Any]:
    event_type = row.event_type
    # 兼容旧数据：早期冻结/解冻都写成了 buy，只能通过备注识别。
    if event_type == "buy" and "下单冻结" in (row.note or ""):
        event_type = "freeze"
    elif event_type == "buy" and "解冻" in (row.note or ""):
        event_type = "unfreeze"
    payload = {
        "id": int(row.id),
        "event_type": event_type,
        "amount": to_float(row.amount),
        "cash_after": to_float(row.cash_after),
        "frozen_after": to_float(row.frozen_after),
        "ref_type": row.ref_type,
        "ref_id": row.ref_id,
        "note": row.note,
        "created_at": iso_utc(row.created_at),
    }
    if order is not None:
        payload.update(
            {
                "order_id": int(order.id),
                "symbol": order.symbol,
                "name": order.name,
                "market": order.market,
                "side": order.side,
                "order_type": order.order_type,
                "quantity": float(order.quantity or 0.0),
                "quantity_filled": float(order.quantity_filled or 0.0),
                "reference_price": to_float(order.reference_price),
                "avg_fill_price": to_float(order.avg_fill_price),
                "order_status": order.status,
                "source": order.source,
                "strategy_id": order.strategy_id,
                "reason": order.reason,
            }
        )
    return payload


class SimAccountService:
    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    # ---- 账户 ----
    def list_accounts(self, *, user_id: int) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            rows = list(
                session.scalars(
                    select(SimAccount)
                    .where(SimAccount.user_id == int(user_id))
                    .order_by(SimAccount.id.desc())
                ).all()
            )
            return [serialize_account(row, compute_equity(session, row)) for row in rows]

    def create_account(
        self,
        *,
        user_id: int,
        name: str,
        initial_capital: Any,
        mode: str = "hybrid",
        note: str = "",
    ) -> dict[str, Any]:
        capital = to_money(initial_capital)
        if capital <= 0:
            raise SimAccountError("invalid_capital", "初始资金必须大于 0")
        if mode not in ACCOUNT_MODES:
            raise SimAccountError("invalid_mode", f"不支持的账户模式：{mode}")
        with self._database.transaction(immediate=True) as session:
            account = self._create_in_session(
                session,
                user_id=int(user_id),
                name=name,
                capital=capital,
                mode=mode,
                note=note,
            )
            return serialize_account(account, compute_equity(session, account))

    def ensure_account(
        self, *, user_id: int, initial_capital: Any = None
    ) -> dict[str, Any]:
        """取当前登录用户的模拟账户；没有则按其账号自动开通（不再要求手动新建）。"""
        capital = to_money(
            DEFAULT_INITIAL_CAPITAL if initial_capital is None else initial_capital
        )
        if capital <= 0:
            capital = to_money(DEFAULT_INITIAL_CAPITAL)
        with self._database.transaction(immediate=True) as session:
            account = session.scalar(
                select(SimAccount)
                .where(SimAccount.user_id == int(user_id))
                .order_by(SimAccount.id)
            )
            if account is None:
                account = self._create_in_session(
                    session,
                    user_id=int(user_id),
                    name=DEFAULT_ACCOUNT_NAME,
                    capital=capital,
                    mode="hybrid",
                    note="登录账号自动开通",
                )
            session.flush()
            return serialize_account(account, compute_equity(session, account))

    def _create_in_session(
        self,
        session,
        *,
        user_id: int,
        name: str,
        capital: Decimal,
        mode: str,
        note: str,
    ) -> SimAccount:
        account = SimAccount(
            user_id=int(user_id),
            name=(name or DEFAULT_ACCOUNT_NAME).strip()[:128],
            initial_capital=capital,
            cash_available=ZERO,
            cash_frozen=ZERO,
            realized_pnl=ZERO,
            mode=mode,
            status="active",
            note=(note or "")[:255],
        )
        session.add(account)
        session.flush()
        _apply_cash_delta(
            session,
            account,
            event_type="deposit",
            amount=capital,
            ref_type="account",
            ref_id=account.id,
            note="初始模拟资金入账",
        )
        session.flush()
        return account

    def get_account(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        with self._database.transaction() as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            return serialize_account(account, compute_equity(session, account))

    def update_account(
        self,
        *,
        account_id: int,
        user_id: int,
        name: Optional[str] = None,
        mode: Optional[str] = None,
        status: Optional[str] = None,
        note: Optional[str] = None,
        initial_capital: Any = None,
    ) -> dict[str, Any]:
        with self._database.transaction() as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            if name is not None:
                account.name = (name or "").strip()[:128] or account.name
            if initial_capital is not None:
                capital = to_money(initial_capital)
                if capital <= 0:
                    raise SimAccountError("invalid_capital", "初始资金必须大于 0")
                # 只改「初始资金」口径，不动可用资金；可用资金调整请走出入金/初始化
                account.initial_capital = capital
            if mode is not None:
                if mode not in ACCOUNT_MODES:
                    raise SimAccountError("invalid_mode", f"不支持的账户模式：{mode}")
                account.mode = mode
            if status is not None:
                if status not in {"active", "archived"}:
                    raise SimAccountError("invalid_status", f"不支持的账户状态：{status}")
                account.status = status
            if note is not None:
                account.note = (note or "")[:255]
            session.flush()
            return serialize_account(account, compute_equity(session, account))

    def delete_account(self, *, account_id: int, user_id: int) -> None:
        from sqlalchemy import delete as sa_delete

        from src.sim_trading.models import (
            SimAutoLog,
            SimBacktestRun,
            SimEquitySnapshot,
            SimIntervention,
            SimOrder,
            SimStrategySignal,
            SimTrade,
        )

        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            # 逐表批量删除：sim_strategy_signals / sim_interventions / sim_backtest_runs
            # 没有外键，不能依赖 DB 级联；其余表一起显式删，避免 flush 顺序产生告警。
            for model in (
                SimAutoLog,
                SimPosition,
                SimCashLedger,
                SimStrategy,
                SimOrder,
                SimTrade,
                SimStrategySignal,
                SimIntervention,
                SimEquitySnapshot,
                SimBacktestRun,
            ):
                session.execute(
                    sa_delete(model).where(model.account_id == int(account.id))
                )
            session.delete(account)

    # ---- 初始化（重置资金 + 清交易数据）----
    def reset_account(
        self,
        *,
        account_id: int,
        user_id: int,
        initial_capital: Any = None,
        stop_auto: bool = True,
    ) -> dict[str, Any]:
        """初始化账户：资金回到初始资金、清空全部交易数据；**策略与自动操盘配置保留**。

        口径（不可逆，调用方需二次确认）：
            - 可用资金 = 初始资金，冻结资金 / 已实现盈亏 / 强平日期清零；
            - 清空持仓、委托、成交、做T记录、资金流水、自动操盘日志、净值快照、信号、干预记录；
            - 策略及其参数（含自动操盘、做T 配置）保留，便于直接重新开跑；回测记录保留；
            - ``stop_auto=True`` 同时关闭自动操盘并把策略置为 stopped，
              否则清空后下一轮盯盘会立刻按策略重新买入。
        ``initial_capital`` 传入时一并改写账户初始资金（这是修改初始资金的唯一入口）。
        """
        from sqlalchemy import delete as sa_delete

        from src.sim_trading.models import (
            SimAutoLog,
            SimBacktestRun,  # noqa: F401 - 显式保留回测记录，仅作可读性说明
            SimEquitySnapshot,
            SimIntervention,
            SimOrder,
            SimStrategySignal,
            SimT0Record,
            SimTrade,
        )

        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)

            capital = to_money(account.initial_capital)
            if initial_capital is not None:
                capital = to_money(initial_capital)
                if capital <= 0:
                    raise SimAccountError("invalid_capital", "初始资金必须大于 0")
                account.initial_capital = capital

            # 清交易数据；策略 / 回测记录不动
            for model in (
                SimAutoLog,
                SimPosition,
                SimCashLedger,
                SimOrder,
                SimTrade,
                SimT0Record,
                SimStrategySignal,
                SimIntervention,
                SimEquitySnapshot,
            ):
                session.execute(sa_delete(model).where(model.account_id == int(account.id)))

            account.cash_available = ZERO
            account.cash_frozen = to_money(0)
            account.realized_pnl = to_money(0)
            _apply_cash_delta(
                session,
                account,
                event_type="deposit",
                amount=capital,
                ref_type="account",
                ref_id=account.id,
                note="初始化模拟资金入账",
            )
            # last_roll_date 为 NOT NULL，保持原值不动：持仓已清空，T+1 结算不受影响
            account.auto_last_summary = "已初始化（资金重置、交易数据清空）"
            if stop_auto:
                account.auto_enabled = False
                for strategy in session.scalars(
                    select(SimStrategy).where(SimStrategy.account_id == int(account.id))
                ).all():
                    strategy.status = "stopped"
            session.flush()
            return serialize_account(account, compute_equity(session, account))

    def reset_all_accounts(
        self,
        *,
        initial_capital: Any = None,
        stop_auto: bool = True,
        actor_role: Optional[str] = None,
    ) -> dict[str, Any]:
        """批量初始化**全部**账户（跨用户），返回处理清单。

        **仅管理员可调用**：这是跨用户的破坏性操作，``actor_role`` 必须显式传
        ``"admin"``。接口层已按平台角色校验，这里再拦一道，避免将来别处误调。
        """
        if str(actor_role or "").strip().lower() != "admin":
            raise SimAccountError(
                "forbidden", "仅管理员可初始化全部账户", status_code=403
            )
        with self._database.transaction() as session:
            rows = list(
                session.execute(select(SimAccount.id, SimAccount.user_id)).all()
            )
        done: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for account_id, user_id in rows:
            try:
                done.append(
                    self.reset_account(
                        account_id=int(account_id),
                        user_id=int(user_id),
                        initial_capital=initial_capital,
                        stop_auto=stop_auto,
                    )
                )
            except Exception as exc:  # noqa: BLE001 - 单账户失败不影响其余账户
                failed.append({"account_id": int(account_id), "error": str(exc)[:160]})
        return {"total": len(rows), "reset": done, "failed": failed}

    def set_auto_enabled_all(
        self, *, enabled: bool, actor_role: Optional[str] = None
    ) -> dict[str, Any]:
        """全局启停自动操盘：对所有账户统一置位（不清任何数据）。

        **仅管理员可调用**（跨用户操作），``actor_role`` 必须显式传 ``"admin"``。
        """
        if str(actor_role or "").strip().lower() != "admin":
            raise SimAccountError(
                "forbidden", "仅管理员可操作全部账户", status_code=403
            )
        with self._database.transaction(immediate=True) as session:
            accounts = list(
                session.scalars(
                    select(SimAccount).where(SimAccount.status == "active")
                ).all()
            )
            changed = 0
            strategies_updated = 0
            target_status = "running" if enabled else "stopped"
            for account in accounts:
                if bool(account.auto_enabled) != bool(enabled):
                    account.auto_enabled = bool(enabled)
                    if enabled:
                        account.auto_started_at = utcnow_naive()
                        account.auto_last_summary = account.auto_last_summary or "已启动，等待首个盯盘周期"
                    else:
                        account.auto_last_summary = "已停止自动操盘"
                    changed += 1
                # 账户标志必须与策略状态一致：``SimAutoTrader._load_context`` 只加载
                # ``status == "running"`` 且 ``auto_trade`` 的策略，只翻账户标志而不置策略，
                # 会导致「全局启动」看着已开启、实际一轮都不交易（策略数为 0）。
                for strategy in session.scalars(
                    select(SimStrategy).where(
                        SimStrategy.account_id == int(account.id),
                        SimStrategy.auto_trade.is_(True),
                    )
                ).all():
                    if strategy.status != target_status:
                        strategy.status = target_status
                        strategy.error_message = ""
                        strategies_updated += 1
            session.flush()
            return {
                "total": len(accounts),
                "changed": changed,
                "enabled": bool(enabled),
                "strategies_updated": strategies_updated,
            }

    # ---- 出入金 ----
    def deposit(self, *, account_id: int, user_id: int, amount: Any, note: str = "") -> dict[str, Any]:
        return self._adjust_cash(
            account_id=account_id,
            user_id=user_id,
            amount=amount,
            direction=1,
            note=note or "模拟资金入金",
        )

    def withdraw(self, *, account_id: int, user_id: int, amount: Any, note: str = "") -> dict[str, Any]:
        return self._adjust_cash(
            account_id=account_id,
            user_id=user_id,
            amount=amount,
            direction=-1,
            note=note or "模拟资金出金",
        )

    def _adjust_cash(
        self, *, account_id: int, user_id: int, amount: Any, direction: int, note: str
    ) -> dict[str, Any]:
        value = to_money(amount)
        if value <= 0:
            raise SimAccountError("invalid_amount", "金额必须大于 0")
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            if direction < 0:
                if account.cash_available < value:
                    raise SimAccountError(
                        "insufficient_cash",
                        f"可用资金不足：需要 {value}，可用 {account.cash_available}",
                    )
                _apply_cash_delta(
                    session, account, event_type="withdraw", amount=-value,
                    ref_type="account", ref_id=account.id, note=note,
                )
            else:
                _apply_cash_delta(
                    session, account, event_type="deposit", amount=value,
                    ref_type="account", ref_id=account.id, note=note,
                )
            session.flush()
            return serialize_account(account, compute_equity(session, account))

    # ---- 流水 ----
    def list_ledger(
        self, *, account_id: int, user_id: int, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id=account_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(SimCashLedger)
                    .where(SimCashLedger.account_id == int(account_id))
                    .order_by(SimCashLedger.id.desc())
                    .limit(max(1, min(int(limit), 1000)))
                ).all()
            )
            order_ids = {
                int(row.ref_id)
                for row in rows
                if row.ref_type == "order" and row.ref_id is not None
            }
            orders = {
                int(order.id): order
                for order in session.scalars(
                    select(SimOrder).where(SimOrder.id.in_(order_ids))
                ).all()
            } if order_ids else {}
            return [
                serialize_ledger(
                    row,
                    orders.get(int(row.ref_id))
                    if row.ref_type == "order" and row.ref_id is not None
                    else None,
                )
                for row in rows
            ]

    def verify_invariant(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        """对账：流水合计应等于可用余额。"""
        with self._database.transaction() as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            total = session.scalar(
                select(func.coalesce(func.sum(SimCashLedger.amount), 0)).where(
                    SimCashLedger.account_id == int(account_id)
                )
            )
            ledger_sum = to_money(total)
            available = to_money(account.cash_available)
            return {
                "account_id": int(account_id),
                "ledger_sum": to_float(ledger_sum),
                "cash_available": to_float(available),
                "consistent": ledger_sum == available,
            }

    # ---- 内部 ----
    def set_auto_enabled(
        self, *, account_id: int, user_id: int, enabled: bool
    ) -> dict[str, Any]:
        """开关全自动操盘（后台调度按此标记循环盯盘）。"""
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            account.auto_enabled = bool(enabled)
            if enabled:
                account.auto_started_at = utcnow_naive()
                account.auto_last_summary = account.auto_last_summary or "已启动，等待首个盯盘周期"
            else:
                account.auto_last_summary = "已停止自动操盘"
            session.flush()
            return serialize_account(account, compute_equity(session, account))

    def list_auto_accounts(self) -> list[int]:
        """返回所有开启全自动操盘的账户 id（供后台调度使用）。"""
        with self._database.transaction() as session:
            rows = session.scalars(
                select(SimAccount.id).where(SimAccount.auto_enabled.is_(True))
            ).all()
            return [int(row) for row in rows]

    def _require_account(self, session, *, account_id: int, user_id: int) -> SimAccount:
        account = get_account_row(session, account_id)
        if account is None or int(account.user_id or 0) != int(user_id):
            raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
        return account
