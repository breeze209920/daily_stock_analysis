"""Standalone stock trading worker for commands, leases, and paper orders."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import socket
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select

from src.stock_platform.broker_accounts import BrokerAccountService
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    BrokerCredentialRecord,
    StrategyRecord,
    WorkerHeartbeatRecord,
    utcnow_naive,
)
from src.stock_platform.orders import OrderService
from src.stock_platform.runtime import StrategyRuntimeService

logger = logging.getLogger(__name__)


def default_worker_id() -> str:
    return (
        f"{os.getenv('STOCK_PLATFORM_WORKER_NAME', 'stock-trading')}:"
        f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    )


class StockTradingWorker:
    """Claim durable work before performing any external side effect."""

    def __init__(
        self,
        *,
        worker_id: Optional[str] = None,
        database: Optional[StockPlatformDatabase] = None,
    ):
        self.worker_id = worker_id or default_worker_id()
        self.db = database or StockPlatformDatabase.get_instance()
        self.commands = StrategyCommandService(self.db)
        self.orders = OrderService(self.db)
        self.runtime = StrategyRuntimeService(
            database=self.db,
            worker_id=self.worker_id,
        )
        self._stop_event = threading.Event()

    def request_stop(self, signum=None, frame=None) -> None:
        del signum, frame
        self._stop_event.set()

    def heartbeat(self, *, status: str = "running") -> None:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            row = session.get(WorkerHeartbeatRecord, self.worker_id)
            if row is None:
                row = WorkerHeartbeatRecord(
                    worker_id=self.worker_id,
                    role="stock-trading",
                    status=status,
                    started_at=now,
                    heartbeat_at=now,
                    metadata_json="{}",
                )
                session.add(row)
            else:
                row.status = status
                row.heartbeat_at = now

    def run_once(self) -> dict[str, int]:
        self.heartbeat()
        expired_commands = self.commands.reap_expired_commands()
        expired_orders = self.orders.reap_expired_orders()
        synced_orders = self.orders.sync_open_orders()

        command = self.commands.claim_next(worker_id=self.worker_id)
        command_count = 0
        if command is not None:
            command_count = 1
            self._process_command(command)

        order = self.orders.claim_next(worker_id=self.worker_id)
        order_count = 0
        if order is not None:
            order_count = 1
            self.orders.process_claimed(order_id=int(order.id), worker_id=self.worker_id)

        return {
            "commands": command_count,
            "orders": order_count,
            "expired_commands": expired_commands,
            "expired_orders": expired_orders,
            "synced_orders": synced_orders,
        }

    def run_forever(self, *, poll_seconds: float = 1.0) -> None:
        try:
            self.heartbeat()
        except Exception:  # noqa: BLE001 - 初次心跳失败不应阻止 worker 启动
            logger.exception("Initial stock trading worker heartbeat failed")
        logger.info("Stock trading worker started: %s", self.worker_id)
        try:
            while not self._stop_event.is_set():
                try:
                    result = self.run_once()
                    ticks = self.run_strategy_ticks()
                except Exception:
                    # 单轮失败（如瞬时 database is locked）只跳过本轮，不让线程退出。
                    logger.exception("Stock trading worker cycle failed; retrying")
                    self._stop_event.wait(max(0.5, float(poll_seconds)))
                    continue
                if not any(result.values()) and not ticks:
                    self._stop_event.wait(max(0.1, float(poll_seconds)))
        finally:
            try:
                self.heartbeat(status="stopped")
            except Exception:  # noqa: BLE001 - 收尾心跳失败不应掩盖退出流程
                logger.warning("Failed to record stopped heartbeat", exc_info=True)
            logger.info("Stock trading worker stopped: %s", self.worker_id)

    def run_strategy_ticks(self, *, limit: int = 20) -> int:
        """推进所有运行中的策略：最新 bar → 策略信号 → 下单意图。

        返回本轮「真正推进了策略」的条数（评估出新信号或落单），供调用方决定是否
        立即进入下一轮；单只策略失败不会中断其它策略。
        """
        try:
            results = self.runtime.run_tick(limit=limit)
        except Exception:  # noqa: BLE001 - 运行循环不因单轮异常退出
            logger.exception("Strategy runtime tick failed")
            return 0
        return sum(
            1 for item in results if item.status in {"evaluated", "order_created"}
        )

    def _process_command(self, command) -> None:
        try:
            if command.command_type == "start":
                result = self.commands.start_runtime(
                    strategy_id=int(command.strategy_id),
                    worker_id=self.worker_id,
                )
            elif command.command_type == "stop":
                result = self.commands.stop_runtime(
                    strategy_id=int(command.strategy_id),
                    worker_id=self.worker_id,
                    reason="operator_stop",
                )
            elif command.command_type == "restart":
                self.commands.stop_runtime(
                    strategy_id=int(command.strategy_id),
                    worker_id=self.worker_id,
                    reason="operator_restart",
                )
                result = self.commands.start_runtime(
                    strategy_id=int(command.strategy_id),
                    worker_id=self.worker_id,
                )
            elif command.command_type == "reconcile":
                result = self._reconcile_strategy(int(command.strategy_id))
            else:
                raise ValueError(f"Unsupported command: {command.command_type}")
            self.commands.complete_command(
                command_id=int(command.id),
                worker_id=self.worker_id,
                result=result,
            )
        except Exception as exc:
            logger.exception("Strategy command failed: command_id=%s", command.id)
            self.commands.fail_command(
                command_id=int(command.id),
                worker_id=self.worker_id,
                error=str(exc),
            )

    def _reconcile_strategy(self, strategy_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            strategy = session.scalar(
                select(StrategyRecord).where(StrategyRecord.id == int(strategy_id))
            )
            if strategy is None:
                raise ValueError("Strategy not found")
            if strategy.broker_id == "paper":
                return {
                    "strategy_id": strategy.id,
                    "status": "not_applicable",
                    "broker_id": strategy.broker_id,
                    "message": "Paper strategies do not require broker reconciliation",
                    "reconciled_at": datetime.now(timezone.utc).isoformat(),
                }
            credentials = list(
                session.scalars(
                    select(BrokerCredentialRecord)
                    .where(
                        BrokerCredentialRecord.user_id == strategy.owner_id,
                        BrokerCredentialRecord.broker_id == strategy.broker_id,
                        BrokerCredentialRecord.is_active.is_(True),
                    )
                    .order_by(BrokerCredentialRecord.id.asc())
                ).all()
            )
        if not credentials:
            return {
                "strategy_id": int(strategy_id),
                "status": "missing_credential",
                "broker_id": strategy.broker_id,
                "message": "No active broker credential is available for this strategy",
                "reconciled_at": datetime.now(timezone.utc).isoformat(),
            }

        account_service = BrokerAccountService(database=self.db)
        reconciliations: list[dict[str, Any]] = []
        for credential in credentials:
            account_service.sync_account(
                user_id=int(strategy.owner_id),
                credential_id=int(credential.id),
            )
            reconciliations.append(
                account_service.reconcile_strategy_positions(
                    user_id=int(strategy.owner_id),
                    credential_id=int(credential.id),
                    strategy_id=int(strategy.id),
                )
            )
        status = (
            "ok"
            if reconciliations
            and all(item.get("status") == "ok" for item in reconciliations)
            else "drift"
        )
        return {
            "strategy_id": int(strategy.id),
            "broker_id": strategy.broker_id,
            "status": status,
            "reconciliations": reconciliations,
            "reconciled_at": datetime.now(timezone.utc).isoformat(),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the stock trading worker")
    parser.add_argument("--once", action="store_true", help="process one work cycle and exit")
    parser.add_argument("--poll-seconds", type=float, default=1.0)
    parser.add_argument("--worker-id", default="")
    args = parser.parse_args()

    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    worker = StockTradingWorker(worker_id=args.worker_id or None)
    if args.once:
        result = worker.run_once()
        result["strategies"] = worker.run_strategy_ticks()
        logger.info("Worker cycle complete: %s", result)
        return 0

    signal.signal(signal.SIGTERM, worker.request_stop)
    signal.signal(signal.SIGINT, worker.request_stop)
    worker.run_forever(poll_seconds=args.poll_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
