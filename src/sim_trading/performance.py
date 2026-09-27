# -*- coding: utf-8 -*-
"""绩效分析：净值曲线、回撤/收益指标、成交统计，以及「自动 vs 人工」对比报告。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from src.sim_trading.accounts import (
    SimAccountError,
    compute_equity,
    get_account_row,
    to_float,
)
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import (
    SimAccount,
    SimEquitySnapshot,
    SimOrder,
    SimTrade,
    iso_utc,
    utcnow_naive,
)
from src.sim_trading.orders import serialize_order


def record_equity_snapshot(session, account: SimAccount) -> SimEquitySnapshot:
    """在当前事务内落一条净值快照（``initial_capital`` 存的是净入金基准）。"""
    equity = compute_equity(session, account)
    row = SimEquitySnapshot(
        account_id=int(account.id),
        captured_at=utcnow_naive(),
        cash=equity["cash_total"],
        market_value=equity["market_value"],
        equity=equity["equity"],
        realized_pnl=equity["realized_pnl"],
        unrealized_pnl=equity["unrealized_pnl"],
        initial_capital=equity["net_deposit"],
    )
    session.add(row)
    return row


def serialize_equity_point(row: SimEquitySnapshot) -> dict[str, Any]:
    return {
        "captured_at": iso_utc(row.captured_at),
        "cash": to_float(row.cash),
        "market_value": to_float(row.market_value),
        "equity": to_float(row.equity),
        "realized_pnl": to_float(row.realized_pnl),
        "unrealized_pnl": to_float(row.unrealized_pnl),
        "initial_capital": to_float(row.initial_capital),
    }


def equity_metrics(points: list[dict[str, Any]], *, initial_capital: float) -> dict[str, Any]:
    if not points:
        return {
            "initial_capital": round(initial_capital, 2),
            "current_equity": round(initial_capital, 2),
            "total_return_pct": 0.0,
            "total_pnl": 0.0,
            "max_drawdown_pct": 0.0,
            "point_count": 0,
            "started_at": None,
            "updated_at": None,
        }
    equities = [float(p["equity"]) for p in points]
    peak = equities[0]
    max_drawdown = 0.0
    for value in equities:
        peak = max(peak, value)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak)
    current = equities[-1]
    base = initial_capital if initial_capital > 0 else equities[0]
    return {
        "initial_capital": round(base, 2),
        "current_equity": round(current, 2),
        "total_return_pct": round((current / base - 1) * 100, 2) if base > 0 else 0.0,
        "total_pnl": round(current - base, 2),
        "max_drawdown_pct": round(max_drawdown * 100, 2),
        "point_count": len(points),
        "started_at": points[0]["captured_at"],
        "updated_at": points[-1]["captured_at"],
    }


class SimPerformanceService:
    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    def equity_curve(
        self, *, account_id: int, user_id: int, limit: int = 500
    ) -> dict[str, Any]:
        with self._database.transaction() as session:
            account = self._require_account(session, account_id, user_id)
            rows = list(
                session.scalars(
                    select(SimEquitySnapshot)
                    .where(SimEquitySnapshot.account_id == int(account_id))
                    .order_by(SimEquitySnapshot.id.desc())
                    .limit(max(1, min(int(limit), 2000)))
                ).all()
            )
            points = [serialize_equity_point(row) for row in reversed(rows)]
            current = compute_equity(session, account)
            return {
                "items": points,
                "metrics": equity_metrics(points, initial_capital=current["net_deposit"]),
                "current": current,
            }

    def trade_stats(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        with self._database.transaction() as session:
            self._require_account(session, account_id, user_id)
            rows = list(
                session.scalars(
                    select(SimTrade).where(SimTrade.account_id == int(account_id))
                ).all()
            )
        closed = [row for row in rows if row.side == "sell"]
        wins = [row for row in closed if float(row.realized_pnl or 0) > 0]
        losses = [row for row in closed if float(row.realized_pnl or 0) < 0]
        gross_win = sum(float(row.realized_pnl or 0) for row in wins)
        gross_loss = abs(sum(float(row.realized_pnl or 0) for row in losses))
        return {
            "trade_count": len(rows),
            "closed_count": len(closed),
            "win_count": len(wins),
            "loss_count": len(losses),
            "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else 0.0,
            "gross_profit": round(gross_win, 2),
            "gross_loss": round(gross_loss, 2),
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            "total_fee": round(sum(float(row.fee or 0) for row in rows), 2),
            "realized_pnl": round(sum(float(row.realized_pnl or 0) for row in rows), 2),
        }

    def intervention_report(self, *, account_id: int, user_id: int, limit: int = 100) -> dict[str, Any]:
        """自动决策与人工干预的对比报告：按订单来源汇总成交与盈亏。"""
        with self._database.transaction() as session:
            self._require_account(session, account_id, user_id)
            orders = list(
                session.scalars(
                    select(SimOrder)
                    .where(SimOrder.account_id == int(account_id))
                    .order_by(SimOrder.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
            summaries: dict[str, dict[str, Any]] = {
                "auto": self._empty_summary("auto"),
                "manual": self._empty_summary("manual"),
            }
            for order in orders:
                bucket = summaries.get(order.source) or summaries["manual"]
                bucket["order_count"] += 1
                if order.status == "filled":
                    bucket["filled_count"] += 1
                    bucket["filled_quantity"] = round(
                        bucket["filled_quantity"] + float(order.quantity_filled or 0.0), 4
                    )
                    bucket["notional"] = round(
                        bucket["notional"]
                        + float(order.avg_fill_price or 0.0) * float(order.quantity_filled or 0.0),
                        2,
                    )
                    bucket["realized_pnl"] = round(
                        bucket["realized_pnl"] + float(order.realized_pnl or 0.0), 2
                    )
                    bucket["fee"] = round(bucket["fee"] + float(order.fee or 0.0), 2)
            return {
                "auto": summaries["auto"],
                "manual": summaries["manual"],
                "items": [serialize_order(order) for order in orders if order.source == "manual"],
            }

    @staticmethod
    def _empty_summary(source: str) -> dict[str, Any]:
        return {
            "source": source,
            "order_count": 0,
            "filled_count": 0,
            "filled_quantity": 0.0,
            "notional": 0.0,
            "realized_pnl": 0.0,
            "fee": 0.0,
        }

    def summary(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        curve = self.equity_curve(account_id=account_id, user_id=user_id, limit=1)
        return {
            "metrics": curve["metrics"],
            "current": curve["current"],
            "trades": self.trade_stats(account_id=account_id, user_id=user_id),
        }

    @staticmethod
    def _require_account(session, account_id: int, user_id: int) -> SimAccount:
        account = get_account_row(session, account_id)
        if account is None or int(account.user_id or 0) != int(user_id):
            raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
        return account
