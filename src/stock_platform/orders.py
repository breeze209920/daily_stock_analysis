"""Idempotent order intents, fills, and paper position accounting."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import timedelta
from typing import Any, Optional

from sqlalchemy import func, select

from src.stock_platform.brokers import (
    BrokerOrderRequest,
    get_broker_adapter,
)
from src.stock_platform.brokers.base import BrokerAdapterError
from src.stock_platform.cash import (
    release_order_cash,
    reserve_order_cash,
    settle_order_fill,
)
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService
from src.stock_platform.models import (
    BrokerCredentialRecord,
    InstrumentRecord,
    OrderFillRecord,
    OrderIntentRecord,
    OrderReservationRecord,
    StrategyPositionRecord,
    StrategyRecord,
    StrategyTradeRecord,
    utcnow_naive,
)
from src.stock_platform.performance import record_equity_snapshot
from src.stock_platform.users import PlatformUser

DEFAULT_ORDER_LEASE_SECONDS = 120
logger = logging.getLogger(__name__)


class OrderPlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def _parse_metadata(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def serialize_order(
    row: OrderIntentRecord,
    instrument: Optional[InstrumentRecord] = None,
) -> dict[str, Any]:
    payload = {
        "id": int(row.id),
        "user_id": int(row.user_id),
        "strategy_id": int(row.strategy_id) if row.strategy_id else None,
        "credential_id": int(row.credential_id) if row.credential_id else None,
        "instrument_id": int(row.instrument_id),
        "market": "",
        "symbol": "",
        "name": "",
        "broker_id": row.broker_id,
        "source": row.source or "manual",
        "metadata": _parse_metadata(row.metadata_json),
        "side": row.side,
        "order_type": row.order_type,
        "quantity": float(row.quantity or 0.0),
        "limit_price": float(row.limit_price or 0.0),
        "reference_price": float(row.reference_price or 0.0),
        "quantity_filled": float(row.quantity_filled or 0.0),
        "avg_fill_price": float(row.avg_fill_price or 0.0),
        "fee": float(row.fee or 0.0),
        "status": row.status,
        "client_order_id": row.client_order_id,
        "broker_order_id": row.broker_order_id,
        "attempts": int(row.attempts or 0),
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "filled_at": row.filled_at.isoformat() if row.filled_at else None,
    }
    if instrument is not None:
        payload.update(
            {
                "market": instrument.market,
                "symbol": instrument.symbol,
                "name": instrument.name,
            }
        )
    return payload


class OrderService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()
        self.instruments = InstrumentService(self.db)

    def create_intent(
        self,
        *,
        actor: PlatformUser,
        market: str,
        symbol: str,
        side: str,
        quantity: float,
        idempotency_key: str,
        strategy_id: Optional[int] = None,
        credential_id: Optional[int] = None,
        broker_id: str = "paper",
        order_type: str = "market",
        limit_price: float = 0.0,
        reference_price: float = 0.0,
        metadata: Optional[dict[str, Any]] = None,
        source: str = "manual",
    ) -> OrderIntentRecord:
        clean_side = (side or "").strip().lower()
        clean_source = (source or "manual").strip().lower()
        if clean_source not in {"manual", "strategy"}:
            raise OrderPlatformError(
                "invalid_source",
                "Order source must be manual or strategy",
            )
        clean_order_type = (order_type or "market").strip().lower()
        clean_key = (idempotency_key or "").strip()
        if clean_side not in {"buy", "sell"}:
            raise OrderPlatformError("invalid_side", "Order side must be buy or sell")
        if clean_order_type not in {"market", "limit"}:
            raise OrderPlatformError("invalid_order_type", "Unsupported order type")
        if len(clean_key) < 8 or len(clean_key) > 120:
            raise OrderPlatformError(
                "invalid_idempotency_key",
                "Idempotency key must contain 8 to 120 characters",
            )
        if float(quantity) <= 0:
            raise OrderPlatformError("invalid_quantity", "Order quantity must be positive")
        if float(limit_price) < 0 or float(reference_price) < 0:
            raise OrderPlatformError("invalid_price", "Order prices cannot be negative")
        if clean_order_type == "limit" and float(limit_price) <= 0:
            raise OrderPlatformError("limit_price_required", "Limit order requires a price")
        if clean_order_type == "market" and float(reference_price) <= 0:
            raise OrderPlatformError(
                "reference_price_required",
                "Market order requires a reference price for risk checks",
            )

        instrument = self.instruments.ensure_instrument(market=market, symbol=symbol)
        scoped_key = f"order:{int(actor.id)}:{clean_key}"
        client_order_id = f"sp-{int(actor.id)}-{uuid.uuid4().hex}"

        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.idempotency_key == scoped_key
                )
            )
            if existing is not None:
                return existing

            strategy = None
            resolved_broker = (broker_id or "paper").strip().lower()
            if strategy_id is not None:
                strategy = session.scalar(
                    select(StrategyRecord).where(
                        StrategyRecord.id == int(strategy_id),
                        StrategyRecord.owner_id == int(actor.id),
                    )
                )
                if strategy is None:
                    raise OrderPlatformError(
                        "strategy_not_found",
                        "Strategy not found",
                        status_code=404,
                    )
                resolved_broker = strategy.broker_id
            if resolved_broker != "paper":
                from src.config import get_config

                if not bool(getattr(get_config(), "stock_platform_live_trading_enabled", False)):
                    raise OrderPlatformError(
                        "live_trading_disabled",
                        "Live broker order submission is disabled",
                        status_code=403,
                    )

            resolved_credential_id = int(credential_id) if credential_id else None
            if resolved_credential_id is not None:
                credential = session.scalar(
                    select(BrokerCredentialRecord).where(
                        BrokerCredentialRecord.id == resolved_credential_id,
                        BrokerCredentialRecord.user_id == int(actor.id),
                        BrokerCredentialRecord.is_active.is_(True),
                    )
                )
                if credential is None:
                    raise OrderPlatformError(
                        "credential_not_found",
                        "Broker credential not found",
                        status_code=404,
                    )
                if credential.broker_id != resolved_broker:
                    raise OrderPlatformError(
                        "credential_broker_mismatch",
                        "Credential does not match the selected broker",
                    )
            elif resolved_broker != "paper":
                raise OrderPlatformError(
                    "credential_required",
                    "Live broker orders require a broker credential",
                )

            row = OrderIntentRecord(
                user_id=int(actor.id),
                strategy_id=strategy.id if strategy else None,
                credential_id=resolved_credential_id,
                instrument_id=instrument.id,
                broker_id=resolved_broker,
                source=clean_source,
                side=clean_side,
                order_type=clean_order_type,
                quantity=float(quantity),
                limit_price=float(limit_price),
                reference_price=float(reference_price),
                status="pending",
                idempotency_key=scoped_key,
                client_order_id=client_order_id,
                metadata_json=json.dumps(
                    metadata or {}, ensure_ascii=False, sort_keys=True
                ),
                available_at=utcnow_naive(),
                max_attempts=10,
            )
            session.add(row)
            session.flush()
            if strategy is not None and clean_source == "manual":
                # 人工在策略挂单期间介入 = 人工干预：单独留一条事件，便于与自动决策对比复盘
                self._record_intervention(
                    session=session,
                    order=row,
                    strategy_status=strategy.status,
                )
            if clean_side == "sell" and strategy is not None:
                self._reserve_sell_quantity(
                    session=session,
                    order=row,
                    market=instrument.market,
                )
            elif clean_side == "buy" and strategy is not None:
                # 按估算成本（名义金额 + 佣金 + 滑点缓冲）冻结资金；可用资金不足则抛
                # insufficient_funds(409)，整个下单事务回滚。
                reserve_order_cash(
                    session=session,
                    order=row,
                    price=float(limit_price or reference_price),
                )
            return row

    def list_orders(
        self,
        *,
        actor: PlatformUser,
        strategy_id: Optional[int] = None,
        limit: int = 100,
    ) -> list[OrderIntentRecord]:
        bounded_limit = max(1, min(int(limit), 500))
        with self.db.session() as session:
            statement = select(OrderIntentRecord).where(
                OrderIntentRecord.user_id == int(actor.id)
            )
            if strategy_id is not None:
                statement = statement.where(
                    OrderIntentRecord.strategy_id == int(strategy_id)
                )
            statement = statement.order_by(OrderIntentRecord.id.desc()).limit(bounded_limit)
            return list(session.scalars(statement).all())

    def get_order(
        self,
        *,
        actor: PlatformUser,
        order_id: int,
    ) -> Optional[OrderIntentRecord]:
        with self.db.session() as session:
            return session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.user_id == int(actor.id),
                )
            )

    def cancel_order(
        self,
        *,
        actor: PlatformUser,
        order_id: int,
    ) -> bool:
        with self.db.transaction(immediate=True) as session:
            row = session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.user_id == int(actor.id),
                )
            )
            if row is None:
                raise OrderPlatformError(
                    "order_not_found",
                    "Order not found",
                    status_code=404,
                )
            if row.status not in {"pending", "submitted", "partially_filled"}:
                raise OrderPlatformError(
                    "order_not_cancellable",
                    "Order is not cancellable in its current state",
                    status_code=409,
                )
            snapshot = {
                "id": int(row.id),
                "user_id": int(row.user_id),
                "credential_id": int(row.credential_id) if row.credential_id else None,
                "broker_id": row.broker_id,
                "broker_order_id": row.broker_order_id,
                "status": row.status,
            }

        if snapshot["status"] != "pending" and snapshot["broker_order_id"]:
            adapter = get_broker_adapter(snapshot["broker_id"])
            credential_config: dict[str, Any] = {}
            if snapshot["credential_id"]:
                from src.stock_platform.credentials import BrokerCredentialService

                credential_config = BrokerCredentialService(self.db).decrypt_config(
                    user_id=int(snapshot["user_id"]),
                    credential_id=int(snapshot["credential_id"]),
                )
            try:
                adapter.connect(credential_config)
                cancelled = adapter.cancel_order(str(snapshot["broker_order_id"]))
            except Exception as exc:
                with self.db.transaction(immediate=True) as session:
                    row = session.get(OrderIntentRecord, int(snapshot["id"]))
                    if row is not None and row.user_id == int(actor.id):
                        row.error_message = f"Broker cancellation failed: {exc}"[:4000]
                raise OrderPlatformError(
                    "broker_cancel_failed",
                    f"Broker cancellation failed: {exc}",
                    status_code=502,
                ) from exc
            if not cancelled:
                raise OrderPlatformError(
                    "broker_cancel_rejected",
                    "Broker did not accept the cancellation request",
                    status_code=409,
                )

        with self.db.transaction(immediate=True) as session:
            row = session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.user_id == int(actor.id),
                )
            )
            if row is None:
                raise OrderPlatformError(
                    "order_not_found",
                    "Order not found",
                    status_code=404,
                )
            if row.status not in {"pending", "submitted", "partially_filled"}:
                return True
            row.status = "cancelled"
            row.error_message = ""
            row.updated_at = utcnow_naive()
            self._update_order_reservation(session=session, order=row)
            return True

    def claim_next(
        self,
        *,
        worker_id: str,
        lease_seconds: int = DEFAULT_ORDER_LEASE_SECONDS,
    ) -> Optional[OrderIntentRecord]:
        now = utcnow_naive()
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        with self.db.transaction(immediate=True) as session:
            statement = (
                select(OrderIntentRecord)
                .where(
                    OrderIntentRecord.status == "pending",
                    OrderIntentRecord.available_at <= now,
                )
                .order_by(
                    OrderIntentRecord.available_at.asc(),
                    OrderIntentRecord.id.asc(),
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

    def reap_expired_orders(self) -> int:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            rows = list(
                session.scalars(
                    select(OrderIntentRecord).where(
                        OrderIntentRecord.status == "processing",
                        OrderIntentRecord.lease_expires_at.is_not(None),
                        OrderIntentRecord.lease_expires_at < now,
                    )
                ).all()
            )
            for row in rows:
                row.claimed_by = ""
                row.claimed_at = None
                row.lease_expires_at = None
                if int(row.attempts or 0) >= int(row.max_attempts or 10):
                    row.status = "failed"
                    row.error_message = "Order lease expired after maximum attempts"
                else:
                    row.status = "pending"
                    row.available_at = now
                # 终态（failed）时释放该单剩余的资金/数量冻结，避免租约过期后永久占用
                self._update_order_reservation(session=session, order=row)
            return len(rows)

    def process_claimed(
        self,
        *,
        order_id: int,
        worker_id: str,
    ) -> dict[str, Any]:
        order = self._get_claimed_order(order_id=order_id, worker_id=worker_id)
        if order is None:
            return {"processed": False, "reason": "claim_lost"}

        try:
            adapter = get_broker_adapter(order.broker_id)
            credential_config: dict[str, Any] = {}
            if order.credential_id:
                from src.stock_platform.credentials import BrokerCredentialService

                credential_config = BrokerCredentialService(self.db).decrypt_config(
                    user_id=int(order.user_id),
                    credential_id=int(order.credential_id),
                )
            adapter.connect(credential_config)
            # 下单时写入的 metadata（前收 / 当日高低 / 标的名称，供涨跌停拦截）随请求带到券商适配器
            request = BrokerOrderRequest(
                order_intent_id=int(order.id),
                client_order_id=order.client_order_id,
                market=self._instrument_market(int(order.instrument_id)),
                symbol=self._instrument_symbol(int(order.instrument_id)),
                side=order.side,
                order_type=order.order_type,
                quantity=float(order.quantity),
                limit_price=float(order.limit_price or 0.0),
                reference_price=float(order.reference_price or 0.0),
                metadata={**_parse_metadata(order.metadata_json), "worker_id": worker_id},
            )
            result = adapter.submit_order(request)
            applied = self._apply_result(
                order_id=int(order.id),
                worker_id=worker_id,
                result=result,
            )
            return {"processed": True, **applied}
        except Exception as exc:
            self._mark_order_failure(
                order_id=int(order.id),
                worker_id=worker_id,
                error=str(exc),
                retryable=isinstance(exc, BrokerAdapterError) and exc.retryable,
            )
            return {"processed": False, "error": str(exc)}

    def _get_claimed_order(
        self,
        *,
        order_id: int,
        worker_id: str,
    ) -> Optional[OrderIntentRecord]:
        with self.db.session() as session:
            return session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.status == "processing",
                    OrderIntentRecord.claimed_by == worker_id,
                )
            )

    def sync_open_orders(self, *, limit: int = 20) -> int:
        """Refresh submitted and partially-filled orders from the venue."""
        with self.db.session() as session:
            orders = list(
                session.scalars(
                    select(OrderIntentRecord)
                    .where(
                        OrderIntentRecord.status.in_(("submitted", "partially_filled")),
                        OrderIntentRecord.broker_order_id != "",
                    )
                    .order_by(OrderIntentRecord.updated_at.asc(), OrderIntentRecord.id.asc())
                    .limit(max(1, min(int(limit), 200)))
                ).all()
            )
        synced = 0
        for order in orders:
            try:
                adapter = get_broker_adapter(order.broker_id)
                credential_config: dict[str, Any] = {}
                if order.credential_id:
                    from src.stock_platform.credentials import BrokerCredentialService

                    credential_config = BrokerCredentialService(self.db).decrypt_config(
                        user_id=int(order.user_id),
                        credential_id=int(order.credential_id),
                    )
                adapter.connect(credential_config)
                result = adapter.get_order(order.broker_order_id)
                with self.db.transaction(immediate=True) as session:
                    current = session.get(OrderIntentRecord, int(order.id))
                    if current is None:
                        continue
                    self._apply_result_to_order(
                        session=session,
                        order=current,
                        result=result,
                        clear_claim=False,
                    )
                synced += 1
            except Exception as exc:  # noqa: BLE001 - polling must isolate per order.
                logger.warning(
                    "Order status sync failed order_id=%s broker=%s: %s",
                    order.id,
                    order.broker_id,
                    exc,
                )
        return synced

    def _apply_result(
        self,
        *,
        order_id: int,
        worker_id: str,
        result,
    ) -> dict[str, Any]:
        with self.db.transaction(immediate=True) as session:
            order = session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.status == "processing",
                    OrderIntentRecord.claimed_by == worker_id,
                )
            )
            if order is None:
                return {"applied": False, "reason": "claim_lost"}
            return self._apply_result_to_order(
                session=session,
                order=order,
                result=result,
                clear_claim=True,
            )

    def _apply_result_to_order(
        self,
        *,
        session,
        order: OrderIntentRecord,
        result,
        clear_claim: bool,
    ) -> dict[str, Any]:
        now = utcnow_naive()
        fill_id = result.fill_id or (
            f"{order.broker_id}:{order.id}:{float(result.filled_quantity or 0.0)}"
            if float(result.filled_quantity or 0.0) > 0
            else ""
        )
        existing_fill = None
        if fill_id:
            existing_fill = session.scalar(
                select(OrderFillRecord).where(
                    OrderFillRecord.broker_id == order.broker_id,
                    OrderFillRecord.exchange_fill_id == fill_id,
                )
            )
        previous_filled = float(order.quantity_filled or 0.0)
        previous_fee = float(order.fee or 0.0)
        cumulative_filled = max(previous_filled, float(result.filled_quantity or 0.0))
        delta_quantity = cumulative_filled - previous_filled
        if existing_fill is not None:
            delta_quantity = 0.0

        status = (result.status or "submitted").strip().lower()
        order.status = status
        order.broker_order_id = result.broker_order_id or order.broker_order_id
        order.quantity_filled = cumulative_filled
        order.avg_fill_price = (
            float(result.average_fill_price or 0.0)
            if cumulative_filled > 0
            else 0.0
        )
        order.fee = max(previous_fee, float(result.fee or 0.0))
        order.error_message = ""
        if clear_claim:
            order.claimed_by = ""
            order.claimed_at = None
            order.lease_expires_at = None
        if status in {"submitted", "partially_filled"}:
            order.submitted_at = order.submitted_at or now
        if status == "filled":
            order.submitted_at = order.submitted_at or now
            order.filled_at = now

        if delta_quantity > 1e-12 and fill_id:
            fee_delta = max(0.0, order.fee - previous_fee)
            fill = OrderFillRecord(
                order_intent_id=order.id,
                strategy_id=order.strategy_id,
                broker_id=order.broker_id,
                exchange_fill_id=fill_id,
                price=float(result.average_fill_price or order.avg_fill_price or 0.0),
                quantity=delta_quantity,
                notional=float(result.average_fill_price or order.avg_fill_price or 0.0)
                * delta_quantity,
                fee=fee_delta,
                filled_at=now,
                raw_json=json.dumps(result.raw or {}, ensure_ascii=False, sort_keys=True),
            )
            session.add(fill)
            self._apply_position(session=session, order=order, fill=fill)
            # 资金结算：买入按实际成交额扣款并退回多冻结部分；卖出入账（成交额 - 费用）
            settle_order_fill(session=session, order=order, fill=fill)
            # 净值快照必须落在结算之后：否则冻结资金尚未释放，净值会把「即将解冻的待付款」
            # 与「已入账的持仓」重复计算（实测虚高 10200 而非 9999.98）。
            # 人工下单不经过策略运行循环，靠这里补齐净值点；无策略归属的订单跳过。
            if order.strategy_id:
                record_equity_snapshot(
                    session,
                    strategy_id=int(order.strategy_id),
                    user_id=int(order.user_id),
                    price=fill.price,
                )

        # 冻结释放必须放在成交结算之后：否则终态订单会先把全部冻结解冻，成交结算就失去
        # 资金来源，只能额外记一笔净额流水，账本语义错乱（见 test_platform_cash_ledger）。
        self._update_order_reservation(session=session, order=order)

        session.flush()
        return {
            "applied": True,
            "duplicate_fill": existing_fill is not None,
            "status": order.status,
            "quantity_filled": order.quantity_filled,
            "average_fill_price": order.avg_fill_price,
        }

    def _apply_position(self, *, session, order: OrderIntentRecord, fill: OrderFillRecord) -> None:
        if not order.strategy_id:
            return
        position = session.scalar(
            select(StrategyPositionRecord).where(
                StrategyPositionRecord.strategy_id == order.strategy_id,
                StrategyPositionRecord.instrument_id == order.instrument_id,
                StrategyPositionRecord.broker_id == order.broker_id,
                StrategyPositionRecord.side == "long",
            )
        )
        if position is None:
            position = StrategyPositionRecord(
                user_id=order.user_id,
                strategy_id=order.strategy_id,
                instrument_id=order.instrument_id,
                broker_id=order.broker_id,
                side="long",
                quantity=0.0,
                avg_entry_price=0.0,
                current_price=fill.price,
                realized_pnl=0.0,
                unrealized_pnl=0.0,
            )
            session.add(position)
            session.flush()

        realized = 0.0
        if order.side == "buy":
            new_quantity = float(position.quantity or 0.0) + fill.quantity
            if new_quantity > 0:
                position.avg_entry_price = (
                    float(position.avg_entry_price or 0.0) * float(position.quantity or 0.0)
                    + fill.price * fill.quantity
                ) / new_quantity
            position.quantity = new_quantity
        else:
            if fill.quantity > float(position.quantity or 0.0) + 1e-12:
                raise OrderPlatformError(
                    "insufficient_position",
                    "Sell order exceeds the strategy position",
                )
            realized = (
                fill.price - float(position.avg_entry_price or 0.0)
            ) * fill.quantity - fill.fee
            position.quantity = float(position.quantity or 0.0) - fill.quantity
            position.realized_pnl = float(position.realized_pnl or 0.0) + realized

        position.current_price = fill.price
        position.unrealized_pnl = (
            fill.price - float(position.avg_entry_price or 0.0)
        ) * float(position.quantity or 0.0)
        position.updated_at = utcnow_naive()

        session.add(
            StrategyTradeRecord(
                user_id=order.user_id,
                strategy_id=order.strategy_id,
                instrument_id=order.instrument_id,
                order_intent_id=order.id,
                side=order.side,
                quantity=fill.quantity,
                price=fill.price,
                notional=fill.notional,
                fee=fill.fee,
                realized_pnl=realized,
                broker_id=order.broker_id,
                exchange_fill_id=fill.exchange_fill_id,
                created_at=fill.filled_at,
            )
        )
    def _mark_order_failure(
        self,
        *,
        order_id: int,
        worker_id: str,
        error: str,
        retryable: bool,
    ) -> None:
        now = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            order = session.scalar(
                select(OrderIntentRecord).where(
                    OrderIntentRecord.id == int(order_id),
                    OrderIntentRecord.status == "processing",
                    OrderIntentRecord.claimed_by == worker_id,
                )
            )
            if order is None:
                return
            order.error_message = (error or "order failed")[:4000]
            order.claimed_by = ""
            order.claimed_at = None
            order.lease_expires_at = None
            attempts = int(order.attempts or 0)
            max_attempts = int(order.max_attempts or 10)
            if retryable and attempts < max_attempts:
                order.status = "pending"
                order.available_at = now + timedelta(seconds=min(300, 5 * (2 ** attempts)))
            else:
                order.status = "failed"
            self._update_order_reservation(session=session, order=order)

    def _reserve_sell_quantity(
        self, *, session, order: OrderIntentRecord, market: str
    ) -> None:
        position_statement = select(StrategyPositionRecord).where(
            StrategyPositionRecord.strategy_id == order.strategy_id,
            StrategyPositionRecord.instrument_id == order.instrument_id,
            StrategyPositionRecord.broker_id == order.broker_id,
            StrategyPositionRecord.side == "long",
        )
        if session.bind and session.bind.dialect.name != "sqlite":
            position_statement = position_statement.with_for_update()
        position = session.scalar(position_statement)
        current_quantity = float(position.quantity or 0.0) if position is not None else 0.0
        reserved_quantity = float(
            session.scalar(
                select(func.coalesce(func.sum(OrderReservationRecord.quantity), 0.0)).where(
                    OrderReservationRecord.strategy_id == order.strategy_id,
                    OrderReservationRecord.instrument_id == order.instrument_id,
                    OrderReservationRecord.broker_id == order.broker_id,
                    OrderReservationRecord.status == "active",
                )
            )
            or 0.0
        )
        # T+1：A 股当日买入的股票当日不可卖出；港美股无此限制（T+0）。
        # 判定用成交记录的 UTC 自然日——A 股连续竞价在 01:30–07:00 UTC，与交易日同一天。
        t_plus_1_locked = 0.0
        if str(market or "").strip().lower() == "cn":
            session_start = utcnow_naive().replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            t_plus_1_locked = float(
                session.scalar(
                    select(func.coalesce(func.sum(StrategyTradeRecord.quantity), 0.0)).where(
                        StrategyTradeRecord.strategy_id == order.strategy_id,
                        StrategyTradeRecord.instrument_id == order.instrument_id,
                        StrategyTradeRecord.broker_id == order.broker_id,
                        StrategyTradeRecord.side == "buy",
                        StrategyTradeRecord.created_at >= session_start,
                    )
                )
                or 0.0
            )
        available_quantity = current_quantity - reserved_quantity
        sellable_quantity = available_quantity - t_plus_1_locked
        if float(order.quantity) > sellable_quantity + 1e-12:
            if t_plus_1_locked > 1e-12:
                raise OrderPlatformError(
                    "t_plus_1_locked",
                    (
                        "Sell order blocked by A-share T+1: "
                        f"{t_plus_1_locked:g} shares bought today are not sellable "
                        f"(sellable={max(0.0, sellable_quantity):g}, "
                        f"requested={float(order.quantity):g})"
                    ),
                    status_code=409,
                )
            raise OrderPlatformError(
                "insufficient_available_position",
                (
                    "Sell order exceeds the strategy's available position "
                    f"(available={available_quantity:g}, requested={float(order.quantity):g})"
                ),
                status_code=409,
            )
        session.add(
            OrderReservationRecord(
                order_intent_id=order.id,
                user_id=order.user_id,
                strategy_id=order.strategy_id,
                instrument_id=order.instrument_id,
                broker_id=order.broker_id,
                side="long",
                quantity=float(order.quantity),
                status="active",
            )
        )

    @staticmethod
    def _update_order_reservation(*, session, order: OrderIntentRecord) -> None:
        reservation = session.get(OrderReservationRecord, int(order.id))
        # 买入单只有资金冻结、没有数量冻结记录，因此这里不能提前 return，
        # 否则订单进入终态后资金冻结将永远不会释放。
        if reservation is not None:
            if order.status in {"filled", "failed", "cancelled", "expired"}:
                reservation.quantity = 0.0
                reservation.status = "released"
            else:
                remaining = max(
                    0.0, float(order.quantity or 0.0) - float(order.quantity_filled or 0.0)
                )
                reservation.quantity = remaining
                reservation.status = "active" if remaining > 1e-12 else "released"
            reservation.updated_at = utcnow_naive()
        # 订单进入终态时同步释放该单剩余的资金冻结（部分成交但仍在途时保留，见 release_order_cash）
        release_order_cash(session=session, order=order)

    @staticmethod
    def _record_intervention(*, session, order: OrderIntentRecord, strategy_status: str) -> None:
        from src.stock_platform.models import StrategyEventRecord

        still_running = strategy_status == "running"
        session.add(
            StrategyEventRecord(
                strategy_id=int(order.strategy_id),
                strategy_run_id=0,
                event_type="strategy.manual_override",
                severity="info",
                message=(
                    "人工介入下单"
                    f"：{order.side} {float(order.quantity):g} 股"
                    f"（策略状态 {strategy_status}）"
                ),
                payload_json=json.dumps(
                    {
                        "order_id": int(order.id),
                        "side": order.side,
                        "quantity": float(order.quantity),
                        "reference_price": float(order.reference_price or 0.0),
                        "strategy_status": strategy_status,
                        "strategy_running": still_running,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                created_at=utcnow_naive(),
            )
        )

    def _instrument_market(self, instrument_id: int) -> str:
        instrument = self.instruments.get_instrument(instrument_id)
        if instrument is None:
            raise OrderPlatformError(
                "instrument_not_found",
                "Instrument not found",
                status_code=404,
            )
        return instrument.market

    def _instrument_symbol(self, instrument_id: int) -> str:
        instrument = self.instruments.get_instrument(instrument_id)
        if instrument is None:
            raise OrderPlatformError(
                "instrument_not_found",
                "Instrument not found",
                status_code=404,
            )
        return instrument.symbol
