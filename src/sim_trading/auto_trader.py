# -*- coding: utf-8 -*-
"""模式一：完全程序自动量化操盘。

一次 tick 的流程
    1. 取账户下所有 ``running`` 策略（可按 ``strategy_ids`` 过滤）；
    2. 逐个标的取日线 → 先做风控（止损/止盈），再做策略信号评估；
    3. 按 ``max_position_pct`` 计算目标仓位（A 股按 100 股整手），走同一套
       ``SimOrderService`` 下单（``source='auto'``），因此撮合口径与人工下单完全一致；
    4. 记录策略信号（含指标快照）、更新策略运行时间、落一条净值快照。

设计取舍
    - 下单与记录都复用人工链路，保证「自动 / 人工」可比，避免两套撮合产生口径分歧；
    - 行情取数在事务外完成（网络较慢），只有落库动作在事务内。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Optional

import pandas as pd
from sqlalchemy import select

from src.sim_trading.accounts import compute_equity, get_account_row
from src.sim_trading.auto_logs import SimAutoLogService
from src.sim_trading.database import get_sim_database
from src.sim_trading.entry_timing import evaluate_entry_timing
from src.sim_trading.exit_policy import evaluate_exit_decision
from src.sim_trading.models import SimPosition, SimStrategy, utcnow_naive
from src.sim_trading.orders import SimOrderError, SimOrderService
from src.sim_trading.performance import record_equity_snapshot
from src.sim_trading.pricing import fetch_daily_frame, fetch_quote
from src.sim_trading.strategies import (
    evaluate_signal,
    mark_strategy_run,
    record_signal,
)
from src.sim_trading.t0_auto import intraday_percentile
from src.sim_trading.universe import (
    DEFAULT_UNIVERSE_SIZE,
    risk_limits,
    select_candidates,
    snapshot_meta,
)

logger = logging.getLogger(__name__)

LOT_SIZE = 100
FRAME_DAYS = 180


def _loads(value: str, default: Any) -> Any:
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed if parsed is not None else default


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _lot_quantity(budget: float, price: float) -> int:
    """按 A 股 100 股整手向下取整。"""
    if price <= 0 or budget <= 0:
        return 0
    return int(budget // (price * LOT_SIZE)) * LOT_SIZE


class SimAutoTrader:
    def __init__(self, database=None, order_service: Optional[SimOrderService] = None) -> None:
        self._database = database or get_sim_database()
        self._orders = order_service or SimOrderService(self._database)
        self._logs = SimAutoLogService(self._database)

    def run_tick(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_ids: Optional[list[int]] = None,
        trigger: str = "manual",
    ) -> dict[str, Any]:
        started_at = utcnow_naive()
        started = time.perf_counter()
        try:
            result = self._run_tick_impl(
                account_id=account_id,
                user_id=user_id,
                strategy_ids=strategy_ids,
            )
        except Exception as exc:
            self._logs.record_failure(
                account_id=int(account_id),
                user_id=int(user_id),
                trigger=trigger,
                started_at=started_at,
                duration_ms=int((time.perf_counter() - started) * 1000),
                error=str(exc),
            )
            raise
        log_context = result.pop("_log_context", {})
        self._logs.record_success(
            account_id=int(account_id),
            user_id=int(user_id),
            trigger=trigger,
            started_at=started_at,
            duration_ms=int((time.perf_counter() - started) * 1000),
            result=result,
            log_context=log_context,
        )
        return result

    def _run_tick_impl(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_ids: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        context = self._load_context(account_id=account_id, user_id=user_id, strategy_ids=strategy_ids)
        if context is None:
            raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)

        frames_cache: dict[str, pd.DataFrame] = {}
        quotes_cache: dict[str, Any] = {}
        executed: list[dict[str, Any]] = []
        signals: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        order_map: dict[tuple[int, str], int] = {}
        auto_selected: list[dict[str, Any]] = []
        held_codes = sorted(context["positions"].keys())
        allocation_state = {
            "used": sum(
                float(item.get("quantity") or 0.0)
                * float(item.get("last_price") or item.get("avg_cost") or 0.0)
                for item in context["positions"].values()
            )
        }

        for strategy in context["strategies"]:
            symbols, picked = self._resolve_symbols(strategy, held_codes)
            if picked:
                auto_selected.extend(picked)
            symbol_meta = {str(item.get("code")): item for item in picked}
            placements = self._plan_strategy(
                strategy=strategy,
                symbols=symbols,
                equity=context["equity"],
                positions=context["positions"],
                frames_cache=frames_cache,
                quotes_cache=quotes_cache,
                symbol_meta=symbol_meta,
                allocation_state=allocation_state,
            )
            for placement in placements:
                if placement.get("action") == "hold":
                    signals.append(placement["signal"])
                    continue
                try:
                    order = self._orders.place_order(
                        account_id=account_id,
                        user_id=user_id,
                        symbol=placement["symbol"],
                        side=placement["side"],
                        quantity=placement["quantity"],
                        order_type="market",
                        source="auto",
                        strategy_id=strategy["id"],
                        reason=placement["reason"],
                    )
                except SimOrderError as exc:
                    errors.append(
                        {"strategy_id": strategy["id"], "symbol": placement["symbol"],
                         "side": placement["side"], "error": exc.message}
                    )
                    continue
                signals.append(placement["signal"])
                executed.append(order)
                if order.get("status") == "filled":
                    order_map[(strategy["id"], placement["symbol"])] = int(order["id"])
            self._commit_strategy_run(
                strategy_id=strategy["id"],
                last_signal="; ".join(
                    s["action"] for s in signals if s["strategy_id"] == strategy["id"]
                )[:64],
                signals=[s for s in signals if s["strategy_id"] == strategy["id"]],
                order_map=order_map,
            )

        summary = (
            f"盯盘 {len(context['strategies'])} 策略 / {len(held_codes)} 持仓；"
            f"信号 {len(signals)} 条，成交 {len(executed)} 笔"
            + (f"，自动选股 {len(auto_selected)} 只" if auto_selected else "")
            + (f"，失败 {len(errors)} 条" if errors else "")
        )
        snapshot = self._settle(account_id=account_id, user_id=user_id, summary=summary)
        return {
            "account_id": int(account_id),
            "executed": executed,
            "signals": signals,
            "errors": errors,
            "auto_selected": auto_selected,
            "summary": summary,
            "equity": snapshot,
            "_log_context": {
                "strategies": context["strategies"],
                "held_codes": held_codes,
                "snapshot": snapshot_meta(),
            },
        }

    def run_account_tick(self, *, account_id: int, trigger: str = "scheduler") -> dict[str, Any]:
        """后台调度专用：按账户自身归属执行一次自动操盘（无用户会话）。"""
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None:
                raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
            user_id = int(account.user_id or 0)
        return self.run_tick(
            account_id=int(account_id),
            user_id=user_id,
            trigger=trigger,
        )

    # ---- 自动选股 ----
    def _resolve_symbols(
        self, strategy: dict[str, Any], held_codes: list[str]
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """确定本次评估的标的：手工指定则用之；留空则按量化快照自动选股。

        无论哪种模式都会把当前持仓并入，确保持仓能被信号/风控正常卖出（T+1 由撮合层把关）。
        """
        configured = [str(code) for code in (strategy.get("symbols") or []) if str(code)]
        picked: list[dict[str, Any]] = []
        if configured:
            codes = list(dict.fromkeys(configured + held_codes))
            return codes, picked

        limit = int(_num(strategy.get("params", {}).get("universe_size"), DEFAULT_UNIVERSE_SIZE))
        picked = select_candidates(limit=max(1, limit), **risk_limits(strategy.get("params")))
        codes = [item["code"] for item in picked]
        codes = list(dict.fromkeys(codes + held_codes))
        return codes, picked

    # ---- 上下文 ----
    def _load_context(
        self, *, account_id: int, user_id: int, strategy_ids: Optional[list[int]]
    ) -> Optional[dict[str, Any]]:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                return None
            query = select(SimStrategy).where(
                SimStrategy.account_id == int(account_id),
                SimStrategy.status == "running",
                SimStrategy.auto_trade.is_(True),
            )
            if strategy_ids:
                query = query.where(SimStrategy.id.in_([int(i) for i in strategy_ids]))
            rows = list(session.scalars(query.order_by(SimStrategy.id)).all())
            strategies = [
                {
                    "id": int(row.id),
                    "name": row.name,
                    "strategy_type": row.strategy_type,
                    "symbols": _loads(row.symbols_json, []),
                    "params": _loads(row.params_json, {}),
                    "max_position_pct": float(row.max_position_pct or 0.0),
                    "stop_loss_pct": float(row.stop_loss_pct or 0.0),
                    "take_profit_pct": float(row.take_profit_pct or 0.0),
                }
                for row in rows
            ]
            positions = {
                row.symbol: {
                    "quantity": float(row.quantity or 0.0),
                    "available_quantity": float(row.available_quantity or 0.0),
                    "avg_cost": float(row.avg_cost or 0.0),
                    "last_price": float(row.last_price or 0.0),
                }
                for row in session.scalars(
                    select(SimPosition).where(SimPosition.account_id == int(account_id))
                ).all()
            }
            equity = compute_equity(session, account)
        return {"strategies": strategies, "positions": positions, "equity": equity}

    # ---- 信号 + 风控 + 下单计划 ----
    def _plan_strategy(
        self,
        *,
        strategy: dict[str, Any],
        symbols: list[str],
        equity: dict[str, float],
        positions: dict[str, dict[str, float]],
        frames_cache: dict[str, pd.DataFrame],
        quotes_cache: dict[str, Any],
        symbol_meta: Optional[dict[str, dict[str, Any]]] = None,
        allocation_state: Optional[dict[str, float]] = None,
    ) -> list[dict[str, Any]]:
        symbol_meta = symbol_meta or {}
        allocation_state = allocation_state if allocation_state is not None else {"used": 0.0}
        plan: list[dict[str, Any]] = []
        for symbol in symbols:
            frame = frames_cache.get(symbol)
            if frame is None:
                frame = fetch_daily_frame(symbol, days=FRAME_DAYS)
                frames_cache[symbol] = frame
            # 当日涨幅与日内分位取实时口径：日线末根可能是与上一交易日等值重复的占位 bar，
            # 会让涨幅/分位失真；同一 tick 内按标的缓存，避免重复取数。
            if symbol not in quotes_cache:
                quotes_cache[symbol] = fetch_quote(symbol)
            quote = quotes_cache[symbol]
            day_gain_pct = None
            percentile = None
            prev_close = None
            if quote is not None and quote.is_valid:
                if float(quote.prev_close) > 0:
                    price_from_quote = float(quote.price)
                    day_gain_pct = (price_from_quote / float(quote.prev_close) - 1) * 100
                    prev_close = float(quote.prev_close)
                percentile = intraday_percentile(quote.price, quote.high, quote.low)
            meta = symbol_meta.get(symbol) or {}
            extreme_context = {
                "percentile": percentile,
                "prev_close": prev_close,
                "expected_upside_pct": meta.get("expected_upside_pct"),
                "expected_downside_pct": meta.get("expected_downside_pct"),
            }
            position = positions.get(symbol)
            signal = evaluate_signal(
                strategy_type=strategy["strategy_type"],
                params=strategy["params"],
                frame=frame,
                avg_cost=position["avg_cost"] if position else 0.0,
                has_position=bool(position and position["quantity"] > 0),
                day_gain_pct=day_gain_pct,
                extreme_context=extreme_context,
            )
            price = (
                float(quote.price)
                if quote is not None and quote.is_valid and float(quote.price) > 0
                else float(frame["close"].iloc[-1]) if not frame.empty else 0.0
            )

            entry_decision = evaluate_entry_timing(
                frame=frame,
                params=strategy["params"],
                candidate=meta,
                day_gain_pct=day_gain_pct,
                percentile=percentile,
            )

            side = signal["action"]
            reason = signal["reason"]
            quantity = 0.0

            # 风控优先：固定止损、固定止盈、盈利回撤止盈。
            if position and position["quantity"] > 0 and position["avg_cost"] > 0 and price > 0:
                exit_decision = evaluate_exit_decision(
                    frame=frame,
                    avg_cost=position["avg_cost"],
                    current_price=price,
                    stop_loss_pct=strategy["stop_loss_pct"],
                    take_profit_pct=strategy["take_profit_pct"],
                    params=strategy["params"],
                )
                if exit_decision.get("triggered"):
                    side, quantity = "sell", position["available_quantity"]
                    reason = str(exit_decision.get("reason") or "触发风控卖出")
            else:
                exit_decision = {"triggered": False}

            if side == "buy" and not entry_decision["passed"]:
                side = "hold"
                detail = "；".join(entry_decision.get("blockers") or entry_decision.get("reasons") or [])
                reason = (
                    f"等待低位买点（时机分 {entry_decision['entry_score']:.1f}）"
                    + (f"：{detail}" if detail else "")
                )

            if side == "buy" and quantity == 0.0:
                # max_position_pct 是「单标的仓位上限」，不按候选数量摊薄：
                # 总仓位由可用资金自然约束，自动选股时不会因标的变多而买不起一手。
                budget = equity["equity"] * strategy["max_position_pct"]
                held_value = (position["quantity"] * price) if position else 0.0
                total_limit = max(
                    strategy["max_position_pct"],
                    min(1.0, _num(strategy["params"].get("max_total_position_pct"), 0.8)),
                )
                portfolio_remaining = max(
                    0.0,
                    equity["equity"] * total_limit - float(allocation_state.get("used") or 0.0),
                )
                target = max(0.0, min(budget - held_value, portfolio_remaining))
                quantity = float(_lot_quantity(target, price))
                if quantity <= 0:
                    side = "hold"
                    reason = f"{reason}；单票或总仓位上限已满足，跳过"
                else:
                    allocation_state["used"] = float(allocation_state.get("used") or 0.0) + quantity * price
            elif side == "sell" and quantity == 0.0:
                if position and position["available_quantity"] > 0:
                    quantity = position["available_quantity"]
                else:
                    side = "hold"
                    reason = f"{reason}；无可卖持仓（T+1 限制或空仓）"

            plan.append(
                {
                    "symbol": symbol,
                    "side": side,
                    "quantity": quantity,
                    "reason": reason,
                    "action": "hold" if side == "hold" else side,
                    "signal": {
                        "strategy_id": strategy["id"],
                        "symbol": symbol,
                        "action": side,
                        "quantity": quantity,
                        "price": price,
                        "reason": reason,
                        "indicators": {
                            **(signal.get("indicators") or {}),
                            "entry_timing": entry_decision,
                            "exit_decision": exit_decision,
                            "decision_price": round(price, 4),
                        },
                    },
                }
            )
        return plan

    # ---- 落库 ----
    def _commit_strategy_run(
        self,
        *,
        strategy_id: int,
        last_signal: str,
        signals: list[dict[str, Any]],
        order_map: dict[tuple[int, str], int],
    ) -> None:
        with self._database.transaction(immediate=True) as session:
            strategy = session.scalar(
                select(SimStrategy).where(SimStrategy.id == int(strategy_id))
            )
            if strategy is None:
                return
            for signal in signals:
                record_signal(
                    session,
                    strategy_id=strategy_id,
                    account_id=int(strategy.account_id),
                    symbol=signal["symbol"],
                    action=signal["action"],
                    quantity=float(signal.get("quantity") or 0.0),
                    price=float(signal.get("price") or 0.0),
                    reason=signal["reason"],
                    indicators=signal.get("indicators") or {},
                    executed_order_id=order_map.get((int(strategy_id), signal["symbol"])),
                )
            mark_strategy_run(session, strategy, signal=last_signal)

    def _settle(self, *, account_id: int, user_id: int, summary: str = "") -> dict[str, Any]:
        self._orders.settle_pending_orders(account_id=account_id, user_id=user_id)
        self._orders.refresh_position_prices(account_id=account_id, user_id=user_id)
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, account_id)
            if account is None:
                return {}
            account.auto_last_tick_at = utcnow_naive()
            if summary:
                account.auto_last_summary = summary[:255]
            record_equity_snapshot(session, account)
            return compute_equity(session, account)
