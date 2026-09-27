"""Durable strategy lifecycle commands and cross-process leases."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select

from src.stock_platform.constants import STRATEGY_COMMAND_TYPES
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService
from src.stock_platform.models import (
    StrategyCommandRecord,
    StrategyEventRecord,
    StrategyLeaseRecord,
    StrategyRecord,
    StrategyRunRecord,
    StrategyVersionRecord,
    utcnow_naive,
)
from src.stock_platform.users import PlatformUser

DEFAULT_COMMAND_LEASE_SECONDS = 60
DEFAULT_STRATEGY_LEASE_SECONDS = 45


class StrategyPlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_strategy(row: StrategyRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "owner_id": int(row.owner_id),
        "name": row.name,
        "description": row.description,
        "market": row.market,
        "symbol": row.symbol,
        "instrument_id": int(row.instrument_id) if row.instrument_id else None,
        "strategy_type": row.strategy_type,
        "execution_mode": row.execution_mode,
        "broker_id": row.broker_id,
        "status": row.status,
        "initial_capital": float(row.initial_capital or 0.0),
        "current_version_id": int(row.current_version_id) if row.current_version_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def serialize_command(row: StrategyCommandRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "strategy_id": int(row.strategy_id),
        "user_id": int(row.user_id),
        "command_type": row.command_type,
        "status": row.status,
        "attempts": int(row.attempts or 0),
        "claimed_by": row.claimed_by,
        "lease_expires_at": row.lease_expires_at.isoformat() if row.lease_expires_at else None,
        "result": _json_object(row.result_json),
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }


class StrategyCommandService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()
        self.instruments = InstrumentService(self.db)

    def create_strategy(
        self,
        *,
        owner_id: int,
        name: str,
        market: str,
        symbol: str,
        description: str = "",
        execution_mode: str = "paper",
        broker_id: str = "paper",
        initial_capital: float = 100000.0,
        config: Optional[dict[str, Any]] = None,
    ) -> StrategyRecord:
        clean_name = (name or "").strip()
        if not clean_name or len(clean_name) > 255:
            raise StrategyPlatformError(
                "invalid_name",
                "Strategy name must contain 1 to 255 characters",
            )
        if execution_mode not in {"paper", "live"}:
            raise StrategyPlatformError("invalid_execution_mode", "Invalid execution mode")
        if broker_id not in {"paper", "alpaca", "ibkr"}:
            raise StrategyPlatformError("invalid_broker", "Unsupported broker")
        if float(initial_capital) <= 0:
            raise StrategyPlatformError("invalid_capital", "Initial capital must be positive")

        instrument = self.instruments.ensure_instrument(market=market, symbol=symbol)
        with self.db.transaction(immediate=True) as session:
            row = StrategyRecord(
                owner_id=int(owner_id),
                name=clean_name,
                description=(description or "").strip(),
                market=instrument.market,
                symbol=instrument.symbol,
                instrument_id=instrument.id,
                strategy_type="code",
                execution_mode=execution_mode,
                broker_id=broker_id,
                status="stopped",
                initial_capital=float(initial_capital),
                config_json=json.dumps(config or {}, ensure_ascii=False, sort_keys=True),
            )
            session.add(row)
            session.flush()
            self._event(
                session,
                strategy_id=row.id,
                event_type="strategy.created",
                message="Strategy created",
            )
            # 资金账户 + 初始资金流水：后续下单购买力校验与成交结算都以它为准
            from src.stock_platform.cash import ensure_account

            ensure_account(
                session,
                strategy_id=int(row.id),
                user_id=int(owner_id),
                initial_capital=initial_capital,
            )
            session.flush()
            return row

    def list_strategies(self, *, owner_id: int) -> list[StrategyRecord]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(StrategyRecord)
                    .where(StrategyRecord.owner_id == int(owner_id))
                    .order_by(StrategyRecord.id.desc())
                ).all()
            )

    def get_strategy(
        self,
        *,
        owner_id: int,
        strategy_id: int,
    ) -> Optional[StrategyRecord]:
        with self.db.session() as session:
            return session.scalar(
                select(StrategyRecord).where(
                    StrategyRecord.id == int(strategy_id),
                    StrategyRecord.owner_id == int(owner_id),
                )
            )

    def create_version(
        self,
        *,
        owner_id: int,
        strategy_id: int,
        code: str,
        parameters: Optional[dict[str, Any]] = None,
        parameter_schema: Optional[dict[str, Any]] = None,
    ) -> StrategyVersionRecord:
        source = (code or "").strip()
        if not source:
            raise StrategyPlatformError("empty_code", "Strategy code is required")
        code_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        with self.db.transaction(immediate=True) as session:
            strategy = session.scalar(
                select(StrategyRecord).where(
                    StrategyRecord.id == int(strategy_id),
                    StrategyRecord.owner_id == int(owner_id),
                )
            )
            if strategy is None:
                raise StrategyPlatformError(
                    "strategy_not_found",
                    "Strategy not found",
                    status_code=404,
                )
            current_max = session.scalar(
                select(StrategyVersionRecord.version_no)
                .where(StrategyVersionRecord.strategy_id == strategy.id)
                .order_by(StrategyVersionRecord.version_no.desc())
                .limit(1)
            )
            version = StrategyVersionRecord(
                strategy_id=strategy.id,
                version_no=int(current_max or 0) + 1,
                code=source,
                code_hash=code_hash,
                parameter_schema_json=json.dumps(
                    parameter_schema or {},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                parameters_json=json.dumps(
                    parameters or {},
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                created_by=int(owner_id),
            )
            session.add(version)
            session.flush()
            strategy.current_version_id = version.id
            self._event(
                session,
                strategy_id=strategy.id,
                event_type="strategy.version_created",
                message=f"Strategy version {version.version_no} created",
                payload={"version_id": version.id, "code_hash": code_hash},
            )
            session.flush()
            return version

    def get_version(
        self,
        *,
        owner_id: int,
        strategy_id: int,
        version_id: Optional[int] = None,
    ) -> Optional[StrategyVersionRecord]:
        with self.db.session() as session:
            strategy = session.scalar(
                select(StrategyRecord).where(
                    StrategyRecord.id == int(strategy_id),
                    StrategyRecord.owner_id == int(owner_id),
                )
            )
            if strategy is None:
                return None
            resolved_version_id = int(version_id or strategy.current_version_id or 0)
            if resolved_version_id <= 0:
                return None
            return session.scalar(
                select(StrategyVersionRecord).where(
                    StrategyVersionRecord.id == resolved_version_id,
                    StrategyVersionRecord.strategy_id == strategy.id,
                )
            )

    def enqueue_command(
        self,
        *,
        actor: PlatformUser,
        strategy_id: int,
        command_type: str,
        idempotency_key: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> StrategyCommandRecord:
        clean_type = (command_type or "").strip().lower()
        if clean_type not in STRATEGY_COMMAND_TYPES:
            raise StrategyPlatformError("invalid_command", "Unsupported strategy command")
        clean_key = (idempotency_key or "").strip()
        if len(clean_key) < 8 or len(clean_key) > 120:
            raise StrategyPlatformError(
                "invalid_idempotency_key",
                "Idempotency key must contain 8 to 120 characters",
            )
        scoped_key = f"strategy:{int(actor.id)}:{clean_key}"
        with self.db.transaction(immediate=True) as session:
            strategy = session.scalar(
                select(StrategyRecord).where(
                    StrategyRecord.id == int(strategy_id),
                    StrategyRecord.owner_id == int(actor.id),
                )
            )
            if strategy is None:
                raise StrategyPlatformError(
                    "strategy_not_found",
                    "Strategy not found",
                    status_code=404,
                )
            existing = session.scalar(
                select(StrategyCommandRecord).where(
                    StrategyCommandRecord.idempotency_key == scoped_key
                )
            )
            if existing is not None:
                return existing
            active = session.scalar(
                select(StrategyCommandRecord).where(
                    StrategyCommandRecord.strategy_id == strategy.id,
                    StrategyCommandRecord.command_type == clean_type,
                    StrategyCommandRecord.status.in_(("pending", "processing")),
                )
            )
            if active is not None:
                return active
            row = StrategyCommandRecord(
                strategy_id=strategy.id,
                user_id=int(actor.id),
                command_type=clean_type,
                status="pending",
                idempotency_key=scoped_key,
                payload_json=json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                available_at=utcnow_naive(),
            )
            session.add(row)
            session.flush()
            return row

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = DEFAULT_COMMAND_LEASE_SECONDS,
    ) -> Optional[StrategyCommandRecord]:
        now = utcnow_naive()
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        with self.db.transaction(immediate=True) as session:
            statement = (
                select(StrategyCommandRecord)
                .where(
                    StrategyCommandRecord.status == "pending",
                    StrategyCommandRecord.available_at <= now,
                )
                .order_by(
                    StrategyCommandRecord.available_at.asc(),
                    StrategyCommandRecord.id.asc(),
                )
                .limit(1)
            )
            if session.bind and session.bind.dialect.name != "sqlite":
                statement = statement.with_for_update(skip_locked=True)
            row = session.scalar(statement)
            if row is None:
                return None
            row.status = "processing"
            row.claimed_by = worker_id
            row.claimed_at = now
            row.lease_expires_at = lease_until
            row.attempts = int(row.attempts or 0) + 1
            session.flush()
            return row

    def complete_command(
        self,
        *,
        command_id: int,
        worker_id: str,
        result: Optional[dict[str, Any]] = None,
    ) -> bool:
        with self.db.transaction(immediate=True) as session:
            row = self._claimed_command(session, command_id, worker_id)
            if row is None:
                return False
            row.status = "succeeded"
            row.result_json = json.dumps(result or {}, ensure_ascii=False, sort_keys=True)
            row.error_message = ""
            row.completed_at = utcnow_naive()
            row.lease_expires_at = None
            row.claimed_by = ""
            return True

    def fail_command(
        self,
        *,
        command_id: int,
        worker_id: str,
        error: str,
        retry_delay_seconds: int = 10,
    ) -> bool:
        with self.db.transaction(immediate=True) as session:
            row = self._claimed_command(session, command_id, worker_id)
            if row is None:
                return False
            row.error_message = (error or "command failed")[:4000]
            row.claimed_by = ""
            row.claimed_at = None
            row.lease_expires_at = None
            if int(row.attempts or 0) >= 5:
                row.status = "failed"
                row.completed_at = utcnow_naive()
            else:
                row.status = "pending"
                row.available_at = utcnow_naive() + timedelta(
                    seconds=max(1, int(retry_delay_seconds))
                )
            return True

    def reap_expired_commands(self) -> int:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            rows = list(
                session.scalars(
                    select(StrategyCommandRecord).where(
                        StrategyCommandRecord.status == "processing",
                        StrategyCommandRecord.lease_expires_at.is_not(None),
                        StrategyCommandRecord.lease_expires_at < now,
                    )
                ).all()
            )
            for row in rows:
                row.status = "pending"
                row.claimed_by = ""
                row.claimed_at = None
                row.lease_expires_at = None
                row.available_at = now
            return len(rows)

    def acquire_strategy_lease(
        self,
        *,
        strategy_id: int,
        owner_id: str,
        lease_seconds: int = DEFAULT_STRATEGY_LEASE_SECONDS,
    ) -> bool:
        now = utcnow_naive()
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        with self.db.transaction(immediate=True) as session:
            lease = session.get(StrategyLeaseRecord, int(strategy_id))
            if lease is not None and lease.owner_id != owner_id and lease.lease_expires_at > now:
                return False
            if lease is None:
                lease = StrategyLeaseRecord(
                    strategy_id=int(strategy_id),
                    owner_id=owner_id,
                    fencing_token=1,
                    lease_expires_at=lease_until,
                    heartbeat_at=now,
                )
                session.add(lease)
            else:
                lease.owner_id = owner_id
                lease.fencing_token = int(lease.fencing_token or 1) + 1
                lease.lease_expires_at = lease_until
                lease.heartbeat_at = now
            return True

    def claim_strategy_lease(
        self,
        *,
        strategy_id: int,
        owner_id: str,
        lease_seconds: int = DEFAULT_STRATEGY_LEASE_SECONDS,
    ) -> bool:
        """心跳式续租：自己持有时只延长到期时间，无人持有或已过期则接管。

        与 ``acquire_strategy_lease`` 的区别：只有真正发生所有权移交时才递增
        ``fencing_token``，重复续租不会让该令牌无意义地增长。
        """
        now = utcnow_naive()
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        with self.db.transaction(immediate=True) as session:
            lease = session.get(StrategyLeaseRecord, int(strategy_id))
            if lease is None:
                session.add(
                    StrategyLeaseRecord(
                        strategy_id=int(strategy_id),
                        owner_id=owner_id,
                        fencing_token=1,
                        lease_expires_at=lease_until,
                        heartbeat_at=now,
                    )
                )
                return True
            if lease.owner_id != owner_id and lease.lease_expires_at > now:
                return False
            if lease.owner_id != owner_id:
                lease.fencing_token = int(lease.fencing_token or 1) + 1
            lease.owner_id = owner_id
            lease.lease_expires_at = lease_until
            lease.heartbeat_at = now
            return True

    def release_strategy_lease(self, *, strategy_id: int, owner_id: str) -> bool:
        with self.db.transaction(immediate=True) as session:
            lease = session.get(StrategyLeaseRecord, int(strategy_id))
            if lease is None or lease.owner_id != owner_id:
                return False
            session.delete(lease)
            return True

    def start_runtime(
        self,
        *,
        strategy_id: int,
        worker_id: str,
    ) -> dict[str, Any]:
        if not self.acquire_strategy_lease(
            strategy_id=strategy_id,
            owner_id=worker_id,
        ):
            raise StrategyPlatformError(
                "strategy_lease_conflict",
                "Strategy is owned by another worker",
                status_code=409,
            )
        try:
            with self.db.transaction(immediate=True) as session:
                strategy = session.get(StrategyRecord, int(strategy_id))
                if strategy is None:
                    raise StrategyPlatformError(
                        "strategy_not_found",
                        "Strategy not found",
                        status_code=404,
                    )
                if not strategy.current_version_id:
                    raise StrategyPlatformError(
                        "strategy_version_missing",
                        "Strategy has no runnable version",
                    )
                active_run = session.scalar(
                    select(StrategyRunRecord).where(
                        StrategyRunRecord.strategy_id == strategy.id,
                        StrategyRunRecord.status.in_(("starting", "running", "reconciling")),
                    )
                )
                if active_run is None:
                    active_run = StrategyRunRecord(
                        strategy_id=strategy.id,
                        strategy_version_id=strategy.current_version_id,
                        status="running",
                        runtime_epoch=1,
                        snapshot_json=strategy.config_json,
                    )
                    session.add(active_run)
                    session.flush()
                strategy.status = "running"
                self._event(
                    session,
                    strategy_id=strategy.id,
                    strategy_run_id=active_run.id,
                    event_type="strategy.started",
                    message="Strategy runtime started",
                )
                return {"strategy_id": strategy.id, "run_id": active_run.id}
        except Exception:
            self.release_strategy_lease(strategy_id=strategy_id, owner_id=worker_id)
            raise

    def stop_runtime(
        self,
        *,
        strategy_id: int,
        worker_id: str,
        reason: str = "operator_stop",
    ) -> dict[str, Any]:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            strategy = session.get(StrategyRecord, int(strategy_id))
            if strategy is None:
                raise StrategyPlatformError(
                    "strategy_not_found",
                    "Strategy not found",
                    status_code=404,
                )
            runs = list(
                session.scalars(
                    select(StrategyRunRecord).where(
                        StrategyRunRecord.strategy_id == strategy.id,
                        StrategyRunRecord.status.in_(("starting", "running", "reconciling")),
                    )
                ).all()
            )
            for run in runs:
                run.status = "stopped"
                run.stopped_at = now
                run.stop_reason = reason
                run.heartbeat_at = now
            strategy.status = "stopped"
            self._event(
                session,
                strategy_id=strategy.id,
                strategy_run_id=runs[-1].id if runs else 0,
                event_type="strategy.stopped",
                message=f"Strategy runtime stopped: {reason}",
            )
        self.release_strategy_lease(strategy_id=strategy_id, owner_id=worker_id)
        return {"strategy_id": int(strategy_id), "stopped_runs": len(runs)}

    @staticmethod
    def _claimed_command(session, command_id: int, worker_id: str):
        return session.scalar(
            select(StrategyCommandRecord).where(
                StrategyCommandRecord.id == int(command_id),
                StrategyCommandRecord.status == "processing",
                StrategyCommandRecord.claimed_by == worker_id,
            )
        )

    @staticmethod
    def _event(
        session,
        *,
        strategy_id: int,
        event_type: str,
        message: str,
        strategy_run_id: int = 0,
        severity: str = "info",
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        session.add(
            StrategyEventRecord(
                strategy_id=int(strategy_id),
                strategy_run_id=int(strategy_run_id or 0),
                event_type=event_type,
                severity=severity,
                message=message,
                payload_json=json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )


def _json_object(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
