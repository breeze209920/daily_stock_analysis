# -*- coding: utf-8 -*-
"""策略回测：复用 ``evaluate_signal`` 与同一套费率，保证回测口径与模拟盘一致。

防未来函数
    第 i 根 bar 收盘后计算信号，**下一根 bar 的开盘价**成交；止损/止盈同理。
    手续费/印花税走 ``accounts`` 的同一组估算函数，不另写字面量。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import pandas as pd

from src.sim_trading.accounts import (
    SimAccountError,
    estimate_buy_cost,
    estimate_fee,
    estimate_sell_tax,
    get_account_row,
    to_float,
    to_money,
)
from src.sim_trading.database import get_sim_database
from src.sim_trading.entry_timing import evaluate_entry_timing
from src.sim_trading.exit_policy import evaluate_exit_decision
from src.sim_trading.models import SimBacktestRun, iso_utc
from src.sim_trading.pricing import fetch_daily_frame
from src.sim_trading.strategies import STRATEGY_CATALOG, evaluate_signal

logger = logging.getLogger(__name__)

LOT_SIZE = 100
FRAME_DAYS = 500


def _lot_quantity(budget: float, price: float) -> int:
    if price <= 0 or budget <= 0:
        return 0
    return int(budget // (price * LOT_SIZE)) * LOT_SIZE


def _max_drawdown(equity_curve: list[float]) -> float:
    peak = equity_curve[0] if equity_curve else 0.0
    drawdown = 0.0
    for value in equity_curve:
        peak = max(peak, value)
        if peak > 0:
            drawdown = max(drawdown, (peak - value) / peak)
    return drawdown


class SimBacktestService:
    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    def run(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_type: str,
        symbol: str,
        params: Optional[dict[str, Any]] = None,
        initial_capital: float = 100000.0,
        stop_loss_pct: float = 0.08,
        take_profit_pct: float = 0.2,
        name: str = "",
    ) -> dict[str, Any]:
        if strategy_type not in STRATEGY_CATALOG:
            raise SimAccountError("invalid_strategy_type", f"不支持的策略类型：{strategy_type}")
        code = str(symbol or "").strip()
        if not code:
            raise SimAccountError("invalid_symbol", "标的代码不能为空")
        capital = float(initial_capital or 0)
        if capital <= 0:
            raise SimAccountError("invalid_capital", "初始资金必须大于 0")

        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)

        frame = fetch_daily_frame(code, days=FRAME_DAYS)
        if frame.empty or len(frame) < 40:
            raise SimAccountError(
                "insufficient_data", f"{code} 可用日线不足（{len(frame)} 根），无法回测", status_code=422
            )

        result = self._simulate(
            frame=frame,
            strategy_type=strategy_type,
            params=params,
            initial_capital=capital,
            stop_loss_pct=float(stop_loss_pct or 0.0),
            take_profit_pct=float(take_profit_pct or 0.0),
        )

        with self._database.transaction(immediate=True) as session:
            row = SimBacktestRun(
                account_id=int(account_id),
                user_id=int(user_id),
                name=(name or f"{STRATEGY_CATALOG[strategy_type]['label']} · {code}")[:128],
                strategy_type=strategy_type,
                symbols_json=json.dumps([code], ensure_ascii=False),
                params_json=json.dumps(params or {}, ensure_ascii=False),
                start_date=str(frame["date"].iloc[0].date()),
                end_date=str(frame["date"].iloc[-1].date()),
                initial_capital=capital,
                final_equity=result["metrics"]["final_equity"],
                metrics_json=json.dumps(result["metrics"], ensure_ascii=False),
                equity_json=json.dumps(result["equity_curve"], ensure_ascii=False),
                trades_json=json.dumps(result["trades"], ensure_ascii=False),
                status="done",
            )
            session.add(row)
            session.flush()
            return self._serialize(row)

    def list_runs(self, *, account_id: int, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
            rows = list(
                session.scalars(
                    self._query(session, account_id).limit(max(1, min(int(limit), 200)))
                ).all()
            )
            return [self._serialize(row, include_detail=False) for row in rows]

    def get_run(self, *, account_id: int, user_id: int, run_id: int) -> dict[str, Any]:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
            row = session.scalar(
                self._query(session, account_id).where(SimBacktestRun.id == int(run_id))
            )
            if row is None:
                raise SimAccountError("backtest_not_found", "回测记录不存在", status_code=404)
            return self._serialize(row)

    def delete_run(self, *, account_id: int, user_id: int, run_id: int) -> None:
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
            row = session.scalar(
                self._query(session, account_id).where(SimBacktestRun.id == int(run_id))
            )
            if row is not None:
                session.delete(row)

    # ---- 内部 ----
    @staticmethod
    def _query(session, account_id: int):
        from sqlalchemy import select

        return (
            select(SimBacktestRun)
            .where(SimBacktestRun.account_id == int(account_id))
            .order_by(SimBacktestRun.id.desc())
        )

    @staticmethod
    def _simulate(
        *,
        frame: pd.DataFrame,
        strategy_type: str,
        params: Optional[dict[str, Any]],
        initial_capital: float,
        stop_loss_pct: float,
        take_profit_pct: float,
    ) -> dict[str, Any]:
        cash = to_money(initial_capital)
        quantity = 0
        avg_cost = 0.0
        pending: Optional[str] = None  # 上一根 bar 产生的信号，下一根开盘执行
        equity_curve: list[dict[str, Any]] = []
        trades: list[dict[str, Any]] = []
        equities: list[float] = []
        closed_pnls: list[float] = []

        for index in range(len(frame)):
            bar = frame.iloc[index]
            open_price = float(bar["open"] or 0) or float(bar["close"])
            close_price = float(bar["close"])
            date_str = str(bar["date"].date())

            if pending is not None and open_price > 0:
                if pending == "buy" and quantity == 0:
                    max_position_pct = max(
                        0.01,
                        min(1.0, to_float((params or {}).get("max_position_pct") or 1.0)),
                    )
                    budget = float(cash) * max_position_pct
                    # 预留费用后再算手数，避免因佣金导致资金不足
                    lots = _lot_quantity(budget / 1.002, open_price)
                    if lots > 0:
                        cost = estimate_buy_cost(open_price, lots)
                        if to_money(cost) <= cash:
                            cash = to_money(cash - cost)
                            quantity = lots
                            avg_cost = open_price
                            trades.append(
                                {"date": date_str, "side": "buy", "price": round(open_price, 3),
                                 "quantity": lots, "fee": to_float(estimate_fee(open_price, lots))}
                            )
                elif pending == "sell" and quantity > 0:
                    notional = to_money(open_price * quantity)
                    fee = to_money(estimate_fee(open_price, quantity) + estimate_sell_tax(open_price, quantity))
                    cash = to_money(cash + notional - fee)
                    pnl = to_float(notional - fee) - round(avg_cost * quantity, 2)
                    closed_pnls.append(pnl)
                    trades.append(
                        {"date": date_str, "side": "sell", "price": round(open_price, 3),
                         "quantity": quantity, "fee": to_float(fee), "realized_pnl": round(pnl, 2)}
                    )
                    quantity = 0
                    avg_cost = 0.0
                pending = None

            # 收盘后：先风控，再策略信号
            if quantity > 0 and avg_cost > 0:
                exit_decision = evaluate_exit_decision(
                    frame=frame.iloc[: index + 1],
                    avg_cost=avg_cost,
                    current_price=close_price,
                    stop_loss_pct=stop_loss_pct,
                    take_profit_pct=take_profit_pct,
                    params=params,
                )
                if exit_decision.get("triggered"):
                    pending = "sell"
            if pending is None and index >= 30:
                window = frame.iloc[: index + 1]
                signal = evaluate_signal(
                    strategy_type=strategy_type,
                    params=params,
                    frame=window,
                    avg_cost=avg_cost,
                    has_position=quantity > 0,
                )
                if signal["action"] == "buy" and quantity == 0:
                    entry_decision = evaluate_entry_timing(
                        frame=window,
                        params=params,
                    )
                    if entry_decision["passed"]:
                        pending = "buy"
                elif signal["action"] == "sell" and quantity > 0:
                    pending = "sell"

            equity = to_float(to_money(cash + to_money(close_price * quantity)))
            equities.append(equity)
            equity_curve.append({"date": date_str, "equity": round(equity, 2), "close": round(close_price, 3)})

        final_equity = equities[-1] if equities else float(initial_capital)
        wins = [pnl for pnl in closed_pnls if pnl > 0]
        metrics = {
            "initial_capital": round(float(initial_capital), 2),
            "final_equity": round(final_equity, 2),
            "total_return_pct": round((final_equity / float(initial_capital) - 1) * 100, 2),
            "max_drawdown_pct": round(_max_drawdown(equities) * 100, 2),
            "trade_count": len(trades),
            "closed_count": len(closed_pnls),
            "win_rate_pct": round(len(wins) / len(closed_pnls) * 100, 2) if closed_pnls else 0.0,
            "bars": len(frame),
        }
        return {"metrics": metrics, "equity_curve": equity_curve, "trades": trades}

    @staticmethod
    def _serialize(row: SimBacktestRun, *, include_detail: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": int(row.id),
            "account_id": int(row.account_id),
            "name": row.name,
            "strategy_type": row.strategy_type,
            "strategy_label": STRATEGY_CATALOG.get(row.strategy_type, {}).get("label", row.strategy_type),
            "symbols": json.loads(row.symbols_json or "[]"),
            "params": json.loads(row.params_json or "{}"),
            "start_date": row.start_date,
            "end_date": row.end_date,
            "initial_capital": to_float(row.initial_capital),
            "final_equity": to_float(row.final_equity),
            "metrics": json.loads(row.metrics_json or "{}"),
            "status": row.status,
            "error_message": row.error_message,
            "created_at": iso_utc(row.created_at),
        }
        if include_detail:
            payload["equity_curve"] = json.loads(row.equity_json or "[]")
            payload["trades"] = json.loads(row.trades_json or "[]")
        return payload
