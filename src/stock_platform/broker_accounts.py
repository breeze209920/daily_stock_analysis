"""Broker account snapshots, positions, and reconciliation."""

from __future__ import annotations

import json
from typing import Any, Callable, Iterable, Optional

from sqlalchemy import delete, select

from src.stock_platform.brokers import get_broker_adapter
from src.stock_platform.brokers.base import BrokerAdapter
from src.stock_platform.credentials import BrokerCredentialService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService, resolve_instrument
from src.stock_platform.models import (
    BrokerAccountPositionRecord,
    BrokerAccountSnapshotRecord,
    InstrumentRecord,
    StrategyPositionRecord,
    utcnow_naive,
)


class BrokerAccountPlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_account_snapshot(row: BrokerAccountSnapshotRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "credential_id": int(row.credential_id),
        "broker_id": row.broker_id,
        "account_id": row.account_id,
        "currency": row.currency,
        "cash": float(row.cash or 0.0),
        "equity": float(row.equity or 0.0),
        "buying_power": float(row.buying_power or 0.0),
        "captured_at": row.captured_at.isoformat() if row.captured_at else None,
    }


def _instrument_labels(
    session: Any,
    instrument_ids: Iterable[int],
) -> dict[int, dict[str, str]]:
    """按 instrument_id 批量取展示用标签（市场 / 代码 / 名称）。"""
    ids = sorted({int(instrument_id) for instrument_id in instrument_ids})
    if not ids:
        return {}
    rows = session.scalars(
        select(InstrumentRecord).where(InstrumentRecord.id.in_(ids))
    ).all()
    return {
        int(row.id): {
            "market": row.market or "",
            "symbol": row.symbol or "",
            "name": row.name or "",
        }
        for row in rows
    }


def serialize_account_position(
    row: BrokerAccountPositionRecord,
    instrument: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    label = instrument or {}
    return {
        "id": int(row.id),
        "credential_id": int(row.credential_id),
        "broker_id": row.broker_id,
        "account_id": row.account_id,
        "instrument_id": int(row.instrument_id),
        "market": label.get("market", ""),
        "symbol": label.get("symbol", ""),
        "name": label.get("name", ""),
        "side": row.side,
        "quantity": float(row.quantity or 0.0),
        "average_entry_price": float(row.avg_entry_price or 0.0),
        "market_price": float(row.market_price or 0.0),
        "unrealized_pnl": float(row.unrealized_pnl or 0.0),
        "synced_at": row.synced_at.isoformat() if row.synced_at else None,
    }


class BrokerAccountService:
    def __init__(
        self,
        *,
        database: Optional[StockPlatformDatabase] = None,
        adapter_factory: Callable[[str], BrokerAdapter] = get_broker_adapter,
    ):
        self.db = database or StockPlatformDatabase.get_instance()
        self.credentials = BrokerCredentialService(self.db)
        self.instruments = InstrumentService(self.db)
        self.adapter_factory = adapter_factory

    def sync_account(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> dict[str, Any]:
        credential = self.credentials.get_credential(
            user_id=int(user_id),
            credential_id=int(credential_id),
        )
        if credential is None or not credential.is_active:
            raise BrokerAccountPlatformError(
                "credential_not_found",
                "Broker credential not found",
                status_code=404,
            )
        config = self.credentials.decrypt_config(
            user_id=int(user_id),
            credential_id=int(credential_id),
        )
        adapter = self.adapter_factory(credential.broker_id)
        adapter.connect(config)
        account = adapter.get_account()
        positions = adapter.get_positions()
        resolved_positions = []
        for position in positions:
            market = _market_for_broker_position(
                broker_id=credential.broker_id,
                symbol=position.symbol,
                raw=position.raw,
            )
            instrument = self.instruments.ensure_instrument(
                market=market,
                symbol=position.symbol,
            )
            resolved_positions.append((position, int(instrument.id)))
        captured_at = utcnow_naive()
        with self.db.transaction(immediate=True) as session:
            snapshot = BrokerAccountSnapshotRecord(
                user_id=int(user_id),
                credential_id=int(credential.id),
                broker_id=credential.broker_id,
                account_id=account.account_id,
                currency=account.currency,
                cash=account.cash,
                equity=account.equity,
                buying_power=account.buying_power,
                raw_json=json.dumps(account.raw or {}, ensure_ascii=False, sort_keys=True),
                captured_at=captured_at,
            )
            session.add(snapshot)
            session.flush()
            session.execute(
                delete(BrokerAccountPositionRecord).where(
                    BrokerAccountPositionRecord.credential_id == credential.id,
                    BrokerAccountPositionRecord.account_id == account.account_id,
                )
            )
            position_rows = []
            for position, instrument_id in resolved_positions:
                row = BrokerAccountPositionRecord(
                    user_id=int(user_id),
                    credential_id=int(credential.id),
                    broker_id=credential.broker_id,
                    account_id=account.account_id,
                    instrument_id=instrument_id,
                    side=position.side,
                    quantity=position.quantity,
                    avg_entry_price=position.average_entry_price,
                    market_price=position.market_price,
                    unrealized_pnl=position.unrealized_pnl,
                    raw_json=json.dumps(position.raw or {}, ensure_ascii=False, sort_keys=True),
                    synced_at=captured_at,
                )
                session.add(row)
                position_rows.append(row)
            session.flush()
            labels = _instrument_labels(
                session,
                (row.instrument_id for row in position_rows),
            )
            return {
                "snapshot": serialize_account_snapshot(snapshot),
                "positions": [
                    serialize_account_position(
                        row,
                        labels.get(int(row.instrument_id)),
                    )
                    for row in position_rows
                ],
            }

    def latest_snapshot(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> Optional[BrokerAccountSnapshotRecord]:
        with self.db.session() as session:
            return session.scalar(
                select(BrokerAccountSnapshotRecord)
                .where(
                    BrokerAccountSnapshotRecord.user_id == int(user_id),
                    BrokerAccountSnapshotRecord.credential_id == int(credential_id),
                )
                .order_by(
                    BrokerAccountSnapshotRecord.captured_at.desc(),
                    BrokerAccountSnapshotRecord.id.desc(),
                )
                .limit(1)
            )

    def list_positions(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> list[BrokerAccountPositionRecord]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(BrokerAccountPositionRecord)
                    .where(
                        BrokerAccountPositionRecord.user_id == int(user_id),
                        BrokerAccountPositionRecord.credential_id == int(credential_id),
                    )
                    .order_by(BrokerAccountPositionRecord.instrument_id.asc())
                ).all()
            )

    def position_payloads(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> list[dict[str, Any]]:
        """持仓列表 + 标的代码/名称，供前端点击进入个股中控台。"""
        rows = self.list_positions(user_id=user_id, credential_id=credential_id)
        with self.db.session() as session:
            labels = _instrument_labels(session, (row.instrument_id for row in rows))
        return [
            serialize_account_position(row, labels.get(int(row.instrument_id)))
            for row in rows
        ]

    def reconcile_strategy_positions(
        self,
        *,
        user_id: int,
        credential_id: int,
        strategy_id: Optional[int] = None,
    ) -> dict[str, Any]:
        broker_positions = self.list_positions(
            user_id=user_id,
            credential_id=credential_id,
        )
        with self.db.session() as session:
            statement = select(StrategyPositionRecord).where(
                StrategyPositionRecord.user_id == int(user_id),
            )
            if strategy_id is not None:
                statement = statement.where(
                    StrategyPositionRecord.strategy_id == int(strategy_id)
                )
            strategy_positions = list(
                session.scalars(statement).all()
            )
            labels = _instrument_labels(
                session,
                [int(row.instrument_id) for row in broker_positions]
                + [int(row.instrument_id) for row in strategy_positions],
            )
        broker_by_instrument = {
            int(row.instrument_id): float(row.quantity or 0.0)
            for row in broker_positions
        }
        strategy_by_instrument: dict[int, float] = {}
        for row in strategy_positions:
            instrument_id = int(row.instrument_id)
            strategy_by_instrument[instrument_id] = (
                strategy_by_instrument.get(instrument_id, 0.0)
                + float(row.quantity or 0.0)
            )
        instrument_ids = sorted(set(broker_by_instrument) | set(strategy_by_instrument))
        items = []
        for instrument_id in instrument_ids:
            broker_quantity = broker_by_instrument.get(instrument_id, 0.0)
            strategy_quantity = strategy_by_instrument.get(instrument_id, 0.0)
            drift = strategy_quantity - broker_quantity
            label = labels.get(instrument_id) or {}
            items.append(
                {
                    "instrument_id": instrument_id,
                    "market": label.get("market", ""),
                    "symbol": label.get("symbol", ""),
                    "name": label.get("name", ""),
                    "broker_quantity": broker_quantity,
                    "strategy_quantity": strategy_quantity,
                    "drift": drift,
                    "status": "ok" if abs(drift) <= 1e-8 else "drift",
                }
            )
        return {
            "credential_id": int(credential_id),
            "status": "ok" if all(item["status"] == "ok" for item in items) else "drift",
            "items": items,
        }


def _market_for_broker_position(
    *,
    broker_id: str,
    symbol: str,
    raw: dict[str, Any],
) -> str:
    if broker_id == "alpaca":
        return "us"
    currency = str(raw.get("currency") or "").upper()
    if currency == "HKD":
        return "hk"
    if currency == "CNY":
        return "cn"
    # 缺币种时按代码形态推断：A 股（沪深京三市，含北交所 92/43/8x）都是 6 位纯数字，
    # 直接判 cn。此前一律 resolve_instrument("us", symbol)，而美股 ticker 正则要求首字符
    # 为字母，6 位数字代码必然抛错并被兜底成 "us"——北交所持仓因此被标成美股市场，
    # 与已有的 market="cn" / exchange="BSE" 标的记录不一致。
    bare = str(symbol or "").strip().upper().split(".")[0]
    if bare.isdigit() and len(bare) == 6:
        return "cn"
    try:
        return resolve_instrument("us", symbol).market
    except ValueError:
        return "us"
