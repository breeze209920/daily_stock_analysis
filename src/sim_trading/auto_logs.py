# -*- coding: utf-8 -*-
"""全自动量化操盘日志：持久化每轮选股、信号、委托和权益快照。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import select

from src.sim_trading.accounts import get_account_row
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import SimAutoLog, iso_utc, utcnow_naive


def _loads(value: str, default: Any) -> Any:
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError, json.JSONDecodeError):
        return default
    return parsed if parsed is not None else default


def _dumps(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def serialize_auto_log(row: SimAutoLog) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "user_id": int(row.user_id),
        "strategy_id": int(row.strategy_id) if row.strategy_id else None,
        "trigger": row.trigger,
        "status": row.status,
        "started_at": iso_utc(row.started_at),
        "finished_at": iso_utc(row.finished_at),
        "duration_ms": int(row.duration_ms or 0),
        "trade_date": row.trade_date,
        "universe_size": int(row.universe_size or 0),
        "candidate_count": int(row.candidate_count or 0),
        "signal_count": int(row.signal_count or 0),
        "executed_count": int(row.executed_count or 0),
        "filled_count": int(row.filled_count or 0),
        "error_count": int(row.error_count or 0),
        "t0_opened": int(row.t0_opened or 0),
        "t0_closed": int(row.t0_closed or 0),
        "summary": row.summary,
        "t0_summary": row.t0_summary,
        "config": _loads(row.config_json, {}),
        "candidates": _loads(row.candidates_json, []),
        "signals": _loads(row.signals_json, []),
        "executed": _loads(row.executed_json, []),
        "errors": _loads(row.errors_json, []),
        "equity": _loads(row.equity_json, {}),
        "error_message": row.error_message,
        "created_at": iso_utc(row.created_at),
    }


class SimAutoLogService:
    """Read/write service for automatic-trading run journals."""

    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    def record_success(
        self,
        *,
        account_id: int,
        user_id: int,
        trigger: str,
        started_at: datetime,
        duration_ms: int,
        result: dict[str, Any],
        log_context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        context = log_context or {}
        strategies = context.get("strategies") or []
        candidates = result.get("auto_selected") or []
        signals = result.get("signals") or []
        executed = result.get("executed") or []
        errors = result.get("errors") or []
        filled_count = sum(1 for item in executed if item.get("status") == "filled")
        error_count = len(errors)
        status = "partial" if error_count else "completed"
        snapshot = context.get("snapshot") or {}
        config = {
            "strategies": strategies,
            "held_codes": context.get("held_codes") or [],
            "snapshot": snapshot,
        }
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, int(account_id))
            if account is None:
                raise ValueError("模拟账户不存在")
            row = SimAutoLog(
                account_id=int(account_id),
                user_id=int(user_id),
                strategy_id=(
                    int(strategies[0]["id"])
                    if len(strategies) == 1 and strategies[0].get("id") is not None
                    else None
                ),
                trigger=(trigger or "scheduler")[:16],
                status=status,
                started_at=started_at,
                finished_at=utcnow_naive(),
                duration_ms=max(0, int(duration_ms)),
                trade_date=str(snapshot.get("trade_date") or "")[:16],
                universe_size=_as_int(snapshot.get("universe_size")),
                candidate_count=len(candidates),
                signal_count=len(signals),
                executed_count=len(executed),
                filled_count=filled_count,
                error_count=error_count,
                summary=str(result.get("summary") or "")[:4000],
                config_json=_dumps(config),
                candidates_json=_dumps(candidates),
                signals_json=_dumps(signals),
                executed_json=_dumps(executed),
                errors_json=_dumps(errors),
                equity_json=_dumps(result.get("equity") or {}),
            )
            session.add(row)
            session.flush()
            return serialize_auto_log(row)

    def record_failure(
        self,
        *,
        account_id: int,
        user_id: int,
        trigger: str,
        started_at: datetime,
        duration_ms: int,
        error: str,
    ) -> Optional[dict[str, Any]]:
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, int(account_id))
            if account is None:
                return None
            row = SimAutoLog(
                account_id=int(account_id),
                user_id=int(user_id),
                trigger=(trigger or "scheduler")[:16],
                status="failed",
                started_at=started_at,
                finished_at=utcnow_naive(),
                duration_ms=max(0, int(duration_ms)),
                error_count=1,
                summary="自动操盘轮次执行失败",
                errors_json=_dumps([{"error": str(error)[:1000]}]),
                error_message=str(error)[:500],
            )
            session.add(row)
            session.flush()
            return serialize_auto_log(row)

    def append_t0(self, *, account_id: int, t0: dict[str, Any]) -> None:
        with self._database.transaction(immediate=True) as session:
            row = session.scalar(
                select(SimAutoLog)
                .where(SimAutoLog.account_id == int(account_id))
                .order_by(SimAutoLog.id.desc())
                .limit(1)
            )
            if row is None:
                return
            row.t0_opened = _as_int(t0.get("opened"))
            row.t0_closed = _as_int(t0.get("closed"))
            row.t0_summary = str(t0.get("summary") or "")[:4000]

    def list_logs(
        self,
        *,
        account_id: int,
        user_id: int,
        limit: int = 100,
        status: str = "",
        trigger: str = "",
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            account = get_account_row(session, int(account_id))
            if account is None or int(account.user_id or 0) != int(user_id):
                raise ValueError("模拟账户不存在")
            statement = select(SimAutoLog).where(
                SimAutoLog.account_id == int(account_id)
            )
            if status:
                statement = statement.where(SimAutoLog.status == status)
            if trigger:
                statement = statement.where(SimAutoLog.trigger == trigger)
            rows = list(
                session.scalars(
                    statement
                    .order_by(SimAutoLog.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
            return [serialize_auto_log(row) for row in rows]
