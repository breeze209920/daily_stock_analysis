# -*- coding: utf-8 -*-
"""策略自动运行循环（模式一：完全程序自动量化操盘）。

每个 worker tick 对「运行中」的策略各评估一次，把策略代码的 buy/sell/hold 信号
转成真实的模拟下单意图，从而让策略真正驱动资金账本与持仓：

1. 取最新日线（``EquityMarketDataService``，1D 自带 60s 缓存）作为输入 bar；
2. 用资金账户可用余额 + 策略持仓构造 portfolio 视图注入策略上下文；
3. 在隔离子进程中执行策略代码（``StrategyEvaluationSession``，超时即杀）；
4. 信号落成 ``OrderService.create_intent``，随后按原有链路撮合、结算资金与持仓。

设计取舍：

- **同一根 bar 只下一次单**：下单幂等键固定为 ``strategy-{id}-{bar_time}``，
  重复评估会被 ``create_intent`` 识别为同一笔而不再新建；同时把已评估的 bar 时间
  记入 ``sp_strategy_runtime_state``，避免每个 tick 都白跑一次策略进程。
  因此 worker 重启、多 worker 竞争、进程崩溃都不会造成重复下单。
- **单写者租约**：只有持有该策略运行租约（``claim_strategy_lease``）的 worker 才会
  评估；租约每次 tick 续期，他人持有的活租约会被跳过，过期租约可被接管。
- **数量口径与回测一致**：允许小数股，与 ``StockBacktestService`` 相同，不另立
  A 股 1 手 = 100 股 之类的规则，避免回测与模拟盘口径分叉。
- **不复制撮合逻辑**：成交仍由 paper broker + 资金账本完成，模拟盘的资金、持仓、
  成交与手动下单完全同源。
- **涨跌停与停牌已按板块拦截**：本循环取最新两根日线，把前收、当日高低、成交量与标的
  名称随下单 ``metadata`` 传入，paper 撮合与 ``StockBacktestService`` 统一走
  ``trading_rules``（涨跌停口径同 ``src/core/price_limit.py``：主板 ±10% /
  创业板·科创板 ±20% / 北交所 ±30% / 主板 ST ±5%；停牌按「当日无成交量」判定）——
  一字板买不进、跌停封死卖不出、成交价不得越过当日涨跌停价、停牌当日不成交。
- **T+1 在下单链路强制**：A 股当日买入的股票当日不可卖出（``t_plus_1_locked``），
  港美股 T+0 不受限；判定用成交记录的 UTC 自然日（A 股连续竞价时段 01:30–07:00 UTC
  完全落在同一自然日内，与交易日等价）。回测按日 bar 逐根推进、每根 bar 只执行一个
  动作，天然满足 T+1。
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select

from data_provider.equity.service import EquityMarketDataService
from src.core.trading_costs import MIN_COMMISSION
from src.stock_platform.cash import FEE_BUFFER_RATE, ensure_account, to_money
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    InstrumentRecord,
    StrategyEventRecord,
    StrategyPositionRecord,
    StrategyRecord,
    StrategyRunRecord,
    StrategyStateRecord,
    StrategyVersionRecord,
    utcnow_naive,
)
from src.stock_platform.orders import OrderPlatformError, OrderService
from src.stock_platform.performance import record_equity_snapshot
from src.stock_platform.strategy_engine import (
    StrategyEvaluationSession,
    StrategyExecutionError,
    StrategySignal,
)
from src.stock_platform.users import PlatformUserService

logger = logging.getLogger(__name__)

DEFAULT_LOOKBACK_BARS = 250
DEFAULT_EVALUATION_TIMEOUT_SECONDS = 5.0
DEFAULT_STRATEGY_LEASE_SECONDS = 45
LAST_BAR_STATE_KEY = "last_bar_time"
ACTIVE_RUN_STATUSES = ("starting", "running", "reconciling")


@dataclass(frozen=True)
class StrategyTickResult:
    """单只策略一次 tick 的结果（供 worker 汇总与测试断言）。"""

    strategy_id: int
    status: str  # evaluated / order_created / rejected / skipped / failed
    reason: str = ""
    action: str = ""
    order_id: Optional[int] = None
    bar_time: Optional[int] = None


class StrategyRuntimeService:
    """把运行中的策略推进到「最新一根 bar」并据此下单。"""

    def __init__(
        self,
        *,
        database: Optional[StockPlatformDatabase] = None,
        market_data: Optional[EquityMarketDataService] = None,
        worker_id: str = "",
        lookback_bars: int = DEFAULT_LOOKBACK_BARS,
        evaluation_timeout_seconds: float = DEFAULT_EVALUATION_TIMEOUT_SECONDS,
    ):
        self.db = database or StockPlatformDatabase.get_instance()
        self.market_data = market_data or EquityMarketDataService(database=self.db)
        self.worker_id = (worker_id or "").strip()
        self.lookback_bars = max(2, int(lookback_bars))
        self.evaluation_timeout_seconds = max(0.1, float(evaluation_timeout_seconds))
        self.commands = StrategyCommandService(self.db)
        self.orders = OrderService(self.db)
        self.users = PlatformUserService(self.db)

    # ------------------------------------------------------------------ 入口
    def run_tick(self, *, limit: int = 20) -> list[StrategyTickResult]:
        """评估本轮所有运行中的策略（单只失败不影响其余）。"""
        results: list[StrategyTickResult] = []
        for strategy_id in self._running_strategy_ids(limit=limit):
            try:
                results.append(self.tick_strategy(strategy_id=strategy_id))
            except Exception as exc:  # noqa: BLE001 - 单只策略失败不阻断其它策略
                logger.exception("Strategy tick failed: strategy_id=%s", strategy_id)
                results.append(
                    StrategyTickResult(
                        strategy_id=int(strategy_id),
                        status="failed",
                        reason=f"{type(exc).__name__}: {exc}",
                    )
                )
        return results

    def tick_strategy(self, *, strategy_id: int) -> StrategyTickResult:
        context = self._load_runtime_context(int(strategy_id))
        if context is None:
            return StrategyTickResult(int(strategy_id), "skipped", reason="strategy_not_running")
        if not self._claim_lease(int(strategy_id)):
            return StrategyTickResult(int(strategy_id), "skipped", reason="lease_not_owned")

        try:
            bars = self.market_data.get_klines(
                market=context["market"],
                symbol=context["symbol"],
                timeframe="1D",
                limit=self.lookback_bars,
            )
        except Exception as exc:  # noqa: BLE001 - 数据源异常按失败上报并留待下一轮
            logger.warning("Strategy market data failed: strategy_id=%s %s", strategy_id, exc)
            return StrategyTickResult(
                int(strategy_id), "failed", reason=f"market_data_error: {exc}"
            )

        if len(bars) < 2:
            return StrategyTickResult(int(strategy_id), "skipped", reason="insufficient_bars")

        bar_time = int(bars[-1].timestamp_utc)
        if self._last_bar_time(int(context["run_id"])) == bar_time:
            return StrategyTickResult(
                int(strategy_id), "skipped", reason="bar_already_evaluated", bar_time=bar_time
            )

        reference_price = float(bars[-1].close or 0.0)
        if reference_price <= 0:
            return StrategyTickResult(
                int(strategy_id), "skipped", reason="missing_close_price", bar_time=bar_time
            )

        portfolio = self._load_portfolio(context, reference_price)
        try:
            signal = self._evaluate(context=context, bars=bars, portfolio=portfolio)
        except StrategyExecutionError as exc:
            self._mark_bar_evaluated(run_id=int(context["run_id"]), bar_time=bar_time)
            self._record_event(
                strategy_id=int(strategy_id),
                run_id=int(context["run_id"]),
                event_type="strategy.evaluation_failed",
                message=str(exc),
                severity="warning",
                payload={"bar_time": bar_time},
            )
            return StrategyTickResult(
                int(strategy_id), "failed", reason=str(exc), bar_time=bar_time
            )

        self._mark_bar_evaluated(run_id=int(context["run_id"]), bar_time=bar_time)
        # 每根 bar 落一个净值点：策略停止后曲线不会再增长，正好对应「最后交易日」的净值
        self._capture_equity(context=context, price=reference_price)
        if signal.action == "hold":
            self._record_event(
                strategy_id=int(strategy_id),
                run_id=int(context["run_id"]),
                event_type="strategy.signal",
                message=f"hold: {signal.reason or 'no signal'}",
                payload={"action": "hold", "bar_time": bar_time},
            )
            return StrategyTickResult(
                int(strategy_id), "evaluated", action="hold", bar_time=bar_time
            )

        try:
            order_id = self._submit_signal_order(
                context=context,
                signal=signal,
                reference_price=reference_price,
                prev_close=float(bars[-2].close or 0.0),
                last_bar=bars[-1],
                bar_time=bar_time,
                portfolio=portfolio,
            )
        except OrderPlatformError as exc:
            self._record_event(
                strategy_id=int(strategy_id),
                run_id=int(context["run_id"]),
                event_type="strategy.order_rejected",
                message=f"{exc.code}: {exc}",
                severity="warning",
                payload={"action": signal.action, "bar_time": bar_time, "code": exc.code},
            )
            return StrategyTickResult(
                int(strategy_id),
                "rejected",
                reason=exc.code,
                action=signal.action,
                bar_time=bar_time,
            )

        self._record_event(
            strategy_id=int(strategy_id),
            run_id=int(context["run_id"]),
            event_type="strategy.order_created",
            message=f"{signal.action} submitted: {signal.reason or 'signal'}",
            payload={
                "action": signal.action,
                "bar_time": bar_time,
                "order_id": order_id,
                "reference_price": reference_price,
                "reason": signal.reason,
            },
        )
        return StrategyTickResult(
            int(strategy_id),
            "order_created",
            action=signal.action,
            order_id=order_id,
            bar_time=bar_time,
        )

    # -------------------------------------------------------------- 内部实现
    def _running_strategy_ids(self, *, limit: int) -> list[int]:
        with self.db.session() as session:
            rows = session.scalars(
                select(StrategyRecord.id)
                .where(StrategyRecord.status == "running")
                .order_by(StrategyRecord.id.asc())
                .limit(max(1, min(int(limit), 200)))
            ).all()
        return [int(row) for row in rows]

    def _claim_lease(self, strategy_id: int) -> bool:
        if not self.worker_id:
            return False
        return bool(
            self.commands.claim_strategy_lease(
                strategy_id=int(strategy_id),
                owner_id=self.worker_id,
                lease_seconds=DEFAULT_STRATEGY_LEASE_SECONDS,
            )
        )

    def _load_runtime_context(self, strategy_id: int) -> Optional[dict[str, Any]]:
        with self.db.session() as session:
            strategy = session.get(StrategyRecord, int(strategy_id))
            if strategy is None or strategy.status != "running":
                return None
            run = session.scalar(
                select(StrategyRunRecord)
                .where(
                    StrategyRunRecord.strategy_id == strategy.id,
                    StrategyRunRecord.status.in_(ACTIVE_RUN_STATUSES),
                )
                .order_by(StrategyRunRecord.id.desc())
            )
            if run is None:
                return None
            version_id = int(run.strategy_version_id or strategy.current_version_id or 0)
            version = session.get(StrategyVersionRecord, version_id) if version_id else None
            if version is None or not (version.code or "").strip():
                return None
            instrument = (
                session.get(InstrumentRecord, int(strategy.instrument_id))
                if strategy.instrument_id
                else None
            )
            return {
                "strategy_id": int(strategy.id),
                "user_id": int(strategy.owner_id),
                "market": strategy.market,
                "symbol": strategy.symbol,
                "broker_id": strategy.broker_id,
                "run_id": int(run.id),
                "code": version.code,
                "params": _json_object(version.parameters_json),
                # 涨跌停拦截需要标的名称（ST 收窄 ±5%）
                "instrument_name": (instrument.name if instrument is not None else ""),
            }

    def _load_portfolio(self, context: dict[str, Any], reference_price: float) -> dict[str, float]:
        with self.db.transaction(immediate=True) as session:
            account = ensure_account(
                session,
                strategy_id=int(context["strategy_id"]),
                user_id=int(context["user_id"]),
            )
            position = session.scalar(
                select(StrategyPositionRecord).where(
                    StrategyPositionRecord.strategy_id == int(context["strategy_id"]),
                    StrategyPositionRecord.broker_id == context["broker_id"],
                    StrategyPositionRecord.side == "long",
                )
            )
            cash_available = float(to_money(account.cash_available)) if account else 0.0
            initial_capital = float(to_money(account.initial_capital)) if account else 0.0
            quantity = float(position.quantity or 0.0) if position is not None else 0.0
            average_entry_price = (
                float(position.avg_entry_price or 0.0) if position is not None else 0.0
            )
        return {
            "cash_available": cash_available,
            "initial_capital": initial_capital,
            "position_quantity": quantity,
            "average_entry_price": average_entry_price,
            "equity": cash_available + quantity * float(reference_price),
        }

    def _evaluate(
        self,
        *,
        context: dict[str, Any],
        bars,
        portfolio: dict[str, float],
    ) -> StrategySignal:
        with StrategyEvaluationSession(
            code=context["code"],
            timeout_seconds=self.evaluation_timeout_seconds,
        ) as process:
            return process.evaluate(
                {
                    "bars": [bar.to_dict() for bar in bars],
                    "index": len(bars) - 1,
                    "position": {
                        "quantity": portfolio["position_quantity"],
                        "average_entry_price": portfolio["average_entry_price"],
                    },
                    "portfolio": {
                        "cash": portfolio["cash_available"],
                        "equity": portfolio["equity"],
                        "initial_capital": portfolio["initial_capital"],
                    },
                    "params": context["params"],
                }
            )

    def _submit_signal_order(
        self,
        *,
        context: dict[str, Any],
        signal: StrategySignal,
        reference_price: float,
        prev_close: float,
        last_bar: Any,
        bar_time: int,
        portfolio: dict[str, float],
    ) -> Optional[int]:
        actor = self.users.get_user(int(context["user_id"]))
        if actor is None:
            raise StrategyExecutionError("Strategy owner is unavailable")
        quantity = _resolve_quantity(
            signal=signal,
            portfolio=portfolio,
            reference_price=reference_price,
        )
        if quantity <= 0:
            raise OrderPlatformError(
                "empty_order_quantity",
                "Resolved order quantity is not positive",
            )
        order = self.orders.create_intent(
            actor=actor,
            market=context["market"],
            symbol=context["symbol"],
            side=signal.action,
            quantity=quantity,
            idempotency_key=f"strategy-{context['strategy_id']}-{bar_time}",
            strategy_id=int(context["strategy_id"]),
            broker_id=context["broker_id"],
            order_type="market",
            reference_price=reference_price,
            source="strategy",
            metadata={
                "reason": signal.reason,
                "bar_time": int(bar_time),
                "target_percent": signal.target_percent,
                # 涨跌停拦截入参：前收 + 当日高低（一字板判定）+ 名称（ST 收窄 ±5%）
                "prev_close": float(prev_close),
                "bar_high": float(getattr(last_bar, "high", 0.0) or 0.0),
                "bar_low": float(getattr(last_bar, "low", 0.0) or 0.0),
                "bar_volume": float(getattr(last_bar, "volume", 0.0) or 0.0),
                "stock_name": str(context.get("instrument_name") or ""),
            },
        )
        return int(order.id)

    def _last_bar_time(self, run_id: int) -> Optional[int]:
        with self.db.session() as session:
            state = session.scalar(
                select(StrategyStateRecord).where(
                    StrategyStateRecord.strategy_run_id == int(run_id),
                    StrategyStateRecord.state_key == LAST_BAR_STATE_KEY,
                )
            )
            if state is None:
                return None
            value = _json_object(state.state_json).get("bar_time")
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _mark_bar_evaluated(self, *, run_id: int, bar_time: int) -> None:
        payload = json.dumps({"bar_time": int(bar_time)}, ensure_ascii=False, sort_keys=True)
        with self.db.transaction(immediate=True) as session:
            state = session.scalar(
                select(StrategyStateRecord).where(
                    StrategyStateRecord.strategy_run_id == int(run_id),
                    StrategyStateRecord.state_key == LAST_BAR_STATE_KEY,
                )
            )
            if state is None:
                session.add(
                    StrategyStateRecord(
                        strategy_run_id=int(run_id),
                        state_key=LAST_BAR_STATE_KEY,
                        state_json=payload,
                        version=1,
                    )
                )
                return
            state.state_json = payload
            state.version = int(state.version or 1) + 1

    def _capture_equity(self, *, context: dict[str, Any], price: float) -> None:
        with self.db.transaction(immediate=True) as session:
            record_equity_snapshot(
                session,
                strategy_id=int(context["strategy_id"]),
                user_id=int(context["user_id"]),
                price=price,
            )

    def _record_event(
        self,
        *,
        strategy_id: int,
        run_id: int,
        event_type: str,
        message: str,
        severity: str = "info",
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        with self.db.transaction(immediate=True) as session:
            session.add(
                StrategyEventRecord(
                    strategy_id=int(strategy_id),
                    strategy_run_id=int(run_id),
                    event_type=event_type,
                    severity=severity,
                    message=(message or "")[:4000],
                    payload_json=json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                    created_at=utcnow_naive(),
                )
            )


def _resolve_quantity(
    *,
    signal: StrategySignal,
    portfolio: dict[str, float],
    reference_price: float,
) -> float:
    """把信号换算成下单数量；无法换算时返回 0（不产生订单）。"""
    price = float(reference_price or 0.0)
    if price <= 0:
        return 0.0
    if signal.action == "buy":
        if signal.quantity is not None:
            requested = float(signal.quantity)
        elif signal.target_percent is not None and float(signal.target_percent) > 0:
            requested = _quantity_for_budget(
                budget=float(portfolio["cash_available"]) * float(signal.target_percent),
                price=price,
            )
        else:
            return 0.0
    else:
        requested = (
            float(signal.quantity)
            if signal.quantity is not None
            else float(portfolio["position_quantity"])
        )
    if requested <= 0:
        return 0.0
    # 与回测口径一致：允许小数股，仅截掉浮点尾差
    return math.floor(requested * 1e6) / 1e6


def _quantity_for_budget(*, budget: float, price: float) -> float:
    """按购买力上限反解可买数量。

    先预留最低佣金，再按「佣金 + 滑点缓冲」折价——费率常量与
    ``cash.estimate_buy_cost`` 同源，保证算出的数量一定能通过下单时的购买力校验。
    否则默认策略模板里的 ``order_target_percent(1.0)`` 会因为差几分钱手续费被 409 拒绝。
    末尾再留 1 分安全余量，吸收金额分位四舍五入带来的偏差。
    """
    if budget <= 0 or price <= 0:
        return 0.0
    money = to_money(budget) - Decimal(str(MIN_COMMISSION)) - Decimal("0.01")
    if money <= 0:
        return 0.0
    divisor = Decimal(str(price)) * (Decimal("1") + FEE_BUFFER_RATE)
    if divisor <= 0:
        return 0.0
    return float(money / divisor)


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
