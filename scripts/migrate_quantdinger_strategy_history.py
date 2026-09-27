#!/usr/bin/env python3
"""Migrate QuantDinger Strategy V2 definitions and historical ledgers."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select  # noqa: E402

from src.stock_platform.database import StockPlatformDatabase  # noqa: E402
from src.stock_platform.instruments import InstrumentService  # noqa: E402
from src.stock_platform.models import (  # noqa: E402
    PlatformUser,
    StrategyEquitySnapshotRecord,
    StrategyPositionRecord,
    StrategyRecord,
    StrategyTradeRecord,
    StrategyVersionRecord,
    utcnow_naive,
)

MARKET_MAP = {
    "CNStock": "cn",
    "HKStock": "hk",
    "USStock": "us",
}


def map_market(value: Any) -> Optional[str]:
    return MARKET_MAP.get(str(value or "").strip())


def map_broker(exchange_config: Any, market: str) -> str:
    config = exchange_config if isinstance(exchange_config, dict) else {}
    exchange_id = str(
        config.get("exchange_id")
        or config.get("broker_id")
        or config.get("broker")
        or ""
    ).strip().lower()
    if exchange_id in {"alpaca", "ibkr"}:
        return exchange_id
    return "paper" if market in {"cn", "hk", "us"} else "paper"


def migrate_strategy_history(
    *,
    source_database_url: str,
    limit: int = 0,
    include_history: bool = True,
    dry_run: bool = False,
    update_existing: bool = False,
) -> dict[str, int]:
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
    except ImportError as exc:
        raise RuntimeError("psycopg2-binary is required for source migration") from exc

    with psycopg2.connect(source_database_url) as source:
        with source.cursor(cursor_factory=RealDictCursor) as cursor:
            strategy_query = "SELECT * FROM qd_strategies_trading ORDER BY id ASC"
            params: tuple[Any, ...] = ()
            if limit > 0:
                strategy_query += " LIMIT %s"
                params = (int(limit),)
            cursor.execute(strategy_query, params)
            strategies = [_row_dict(row) for row in cursor.fetchall()]
            source_ids = sorted({int(row["id"]) for row in strategies})
            source_rows, versions = _load_script_sources(
                cursor,
                _referenced_source_ids(strategies),
            )
            positions = _load_history(
                cursor,
                "qd_strategy_positions",
                source_ids,
                include_history,
            )
            trades = _load_history(
                cursor,
                "qd_strategy_trades",
                source_ids,
                include_history,
            )
            equity = _load_history(
                cursor,
                "qd_strategy_equity_snapshots",
                source_ids,
                include_history,
            )

    if dry_run:
        return {
            "strategies": len(strategies),
            "sources": len(source_rows),
            "source_versions": len(versions),
            "positions": len(positions),
            "trades": len(trades),
            "equity": len(equity),
            "created": 0,
            "updated": 0,
            "skipped": 0,
        }

    database = StockPlatformDatabase.get_instance()
    result = _migrate_payloads(
        database=database,
        strategies=strategies,
        source_rows=source_rows,
        source_versions=versions,
        positions=positions,
        trades=trades,
        equity=equity,
        update_existing=update_existing,
    )
    result.update(
        {
            "strategies": len(strategies),
            "sources": len(source_rows),
            "source_versions": len(versions),
            "positions": len(positions),
            "trades": len(trades),
            "equity": len(equity),
        }
    )
    return result


def _migrate_payloads(
    *,
    database: StockPlatformDatabase,
    strategies: list[dict[str, Any]],
    source_rows: dict[int, dict[str, Any]],
    source_versions: dict[int, dict[str, Any]],
    positions: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    equity: list[dict[str, Any]],
    update_existing: bool,
) -> dict[str, int]:
    created = 0
    updated = 0
    skipped = 0
    instruments = InstrumentService(database)
    strategy_map: dict[int, int] = {}
    with database.session() as session:
        users = {
            str(row.legacy_id): row
            for row in session.scalars(
                select(PlatformUser).where(
                    PlatformUser.legacy_source == "quantdinger"
                )
            ).all()
        }
    prepared: list[tuple[dict[str, Any], PlatformUser, Any]] = []
    for raw in strategies:
        market = map_market(raw.get("market_category"))
        symbol = str(raw.get("symbol") or "").strip()
        user = users.get(str(raw.get("user_id")))
        if market is None or not symbol or user is None:
            skipped += 1
            continue
        instrument = instruments.ensure_instrument(market=market, symbol=symbol)
        prepared.append((raw, user, instrument))

    with database.transaction(immediate=True) as session:
        for raw, user, instrument in prepared:
            source_market = str(raw.get("market_category") or "").strip()
            market = map_market(source_market)
            symbol = str(raw.get("symbol") or "").strip()
            if market is None or not symbol:
                continue
            existing = session.scalar(
                select(StrategyRecord).where(
                    StrategyRecord.legacy_source == "quantdinger",
                    StrategyRecord.legacy_id == str(raw.get("id")),
                )
            )
            trading_config = _json_object(raw.get("trading_config"))
            source_id = _positive_int(trading_config.get("script_source_id"))
            exchange_config = _json_object(raw.get("exchange_config"))
            broker_id = map_broker(exchange_config, market)
            values = {
                "owner_id": int(user.id),
                "name": str(raw.get("strategy_name") or f"QuantDinger {raw.get('id')}")[:255],
                "description": "",
                "market": market,
                "symbol": instrument.symbol,
                "instrument_id": int(instrument.id),
                "strategy_type": "quantdinger_v2",
                "execution_mode": "paper",
                "broker_id": broker_id,
                "status": "stopped",
                "initial_capital": float(raw.get("initial_capital") or 100000.0),
                "config_json": json.dumps(
                    {
                        "source_strategy_id": raw.get("id"),
                        "source_execution_mode": raw.get("execution_mode"),
                        "exchange_config": exchange_config,
                        "trading_config": trading_config,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "legacy_source": "quantdinger",
                "legacy_id": str(raw.get("id")),
            }
            if existing is None:
                existing = StrategyRecord(**values)
                session.add(existing)
                session.flush()
                created += 1
            elif update_existing:
                for key, value in values.items():
                    setattr(existing, key, value)
                updated += 1
            else:
                skipped += 1
            strategy_map[int(raw["id"])] = int(existing.id)

            source = source_rows.get(source_id) if source_id else None
            if not source:
                continue
            code = str(source.get("code") or "").strip()
            if not code:
                continue
            version = session.scalar(
                select(StrategyVersionRecord).where(
                    StrategyVersionRecord.strategy_id == existing.id,
                    StrategyVersionRecord.version_no == 1,
                )
            )
            if version is None:
                version = StrategyVersionRecord(
                    strategy_id=existing.id,
                    version_no=1,
                    code=code,
                    code_hash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
                    parameter_schema_json=json.dumps(
                        source.get("param_schema") or {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    parameters_json=json.dumps(
                        source_versions.get(int(source_id), {}).get("metadata")
                        or {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    created_by=int(user.id),
                    created_at=_utc_naive(source.get("created_at")) or utcnow_naive(),
                )
                session.add(version)
                session.flush()
            existing.current_version_id = int(version.id)

        _migrate_positions(
            session=session,
            rows=positions,
            strategy_map=strategy_map,
        )
        _migrate_trades(
            session=session,
            rows=trades,
            strategy_map=strategy_map,
        )
        _migrate_equity(
            session=session,
            rows=equity,
            strategy_map=strategy_map,
        )
    return {"created": created, "updated": updated, "skipped": skipped}


def _migrate_positions(*, session, rows, strategy_map) -> None:
    for raw in rows:
        strategy_id = strategy_map.get(_positive_int(raw.get("strategy_id")) or 0)
        if strategy_id is None:
            continue
        strategy = session.get(StrategyRecord, strategy_id)
        if strategy is None or strategy.instrument_id is None:
            continue
        existing = session.scalar(
            select(StrategyPositionRecord).where(
                StrategyPositionRecord.strategy_id == strategy_id,
                StrategyPositionRecord.instrument_id == strategy.instrument_id,
                StrategyPositionRecord.side == str(raw.get("side") or "long"),
            )
        )
        values = {
            "user_id": int(strategy.owner_id),
            "quantity": float(raw.get("size") or 0.0),
            "avg_entry_price": float(raw.get("entry_price") or 0.0),
            "current_price": float(raw.get("current_price") or 0.0),
            "unrealized_pnl": float(raw.get("unrealized_pnl") or 0.0),
            "realized_pnl": 0.0,
        }
        if existing is None:
            session.add(
                StrategyPositionRecord(
                    strategy_id=strategy_id,
                    instrument_id=int(strategy.instrument_id),
                    broker_id=strategy.broker_id,
                    side=str(raw.get("side") or "long"),
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(existing, key, value)


def _migrate_trades(*, session, rows, strategy_map) -> None:
    for raw in rows:
        strategy_id = strategy_map.get(_positive_int(raw.get("strategy_id")) or 0)
        if strategy_id is None:
            continue
        fill_id = f"quantdinger:{raw.get('id')}"
        existing = session.scalar(
            select(StrategyTradeRecord).where(
                StrategyTradeRecord.broker_id == "quantdinger",
                StrategyTradeRecord.exchange_fill_id == fill_id,
            )
        )
        if existing is not None:
            continue
        strategy = session.get(StrategyRecord, strategy_id)
        if strategy is None or strategy.instrument_id is None:
            continue
        side = str(raw.get("type") or "").lower()
        normalized_side = "buy" if side.startswith(("open_long", "close_short")) else "sell"
        price = float(raw.get("price") or 0.0)
        quantity = float(raw.get("amount") or 0.0)
        session.add(
            StrategyTradeRecord(
                user_id=int(strategy.owner_id),
                strategy_id=strategy_id,
                instrument_id=int(strategy.instrument_id),
                order_intent_id=0,
                side=normalized_side,
                quantity=quantity,
                price=price,
                notional=float(raw.get("value") or price * quantity),
                fee=abs(float(raw.get("commission") or 0.0)),
                realized_pnl=float(raw.get("profit") or 0.0),
                broker_id="quantdinger",
                exchange_fill_id=fill_id,
                created_at=_utc_naive(raw.get("created_at")) or utcnow_naive(),
            )
        )


def _migrate_equity(*, session, rows, strategy_map) -> None:
    for raw in rows:
        strategy_id = strategy_map.get(_positive_int(raw.get("strategy_id")) or 0)
        if strategy_id is None:
            continue
        captured_at = _utc_naive(raw.get("captured_at"))
        if captured_at is None:
            continue
        existing = session.scalar(
            select(StrategyEquitySnapshotRecord).where(
                StrategyEquitySnapshotRecord.strategy_id == strategy_id,
                StrategyEquitySnapshotRecord.captured_at == captured_at,
            )
        )
        strategy = session.get(StrategyRecord, strategy_id)
        if strategy is None:
            continue
        values = {
            "user_id": int(strategy.owner_id),
            "equity": float(raw.get("equity") or 0.0),
            "realized_pnl": float(raw.get("realized_pnl") or 0.0),
            "unrealized_pnl": float(raw.get("unrealized_pnl") or 0.0),
            "initial_capital": float(
                raw.get("initial_capital") or strategy.initial_capital or 0.0
            ),
            "payload_json": json.dumps(
                {"source_equity_id": raw.get("id")},
                ensure_ascii=False,
                sort_keys=True,
            ),
        }
        if existing is None:
            session.add(
                StrategyEquitySnapshotRecord(
                    strategy_id=strategy_id,
                    captured_at=captured_at,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(existing, key, value)


def _load_script_sources(cursor, source_ids: list[int]):
    if not source_ids:
        return {}, {}
    cursor.execute(
        "SELECT * FROM qd_script_sources WHERE id = ANY(%s)",
        (source_ids,),
    )
    rows = {int(row["id"]): _row_dict(row) for row in cursor.fetchall()}
    cursor.execute(
        """
        SELECT DISTINCT ON (source_id) *
        FROM qd_script_source_versions
        WHERE source_id = ANY(%s)
        ORDER BY source_id, version_no DESC
        """,
        (source_ids,),
    )
    versions = {
        int(row["source_id"]): _row_dict(row) for row in cursor.fetchall()
    }
    return rows, versions


def _load_history(cursor, table: str, strategy_ids: list[int], enabled: bool):
    if not enabled or not strategy_ids:
        return []
    cursor.execute(
        f"SELECT * FROM {table} WHERE strategy_id = ANY(%s) ORDER BY id ASC",
        (strategy_ids,),
    )
    return [_row_dict(row) for row in cursor.fetchall()]


def _referenced_source_ids(strategies: Iterable[dict[str, Any]]) -> list[int]:
    ids = set()
    for raw in strategies:
        config = _json_object(raw.get("trading_config"))
        source_id = _positive_int(config.get("script_source_id"))
        if source_id:
            ids.add(source_id)
    return sorted(ids)


def _row_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items()}


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _positive_int(value: Any) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _utc_naive(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc).replace(tzinfo=None)
            if value.tzinfo
            else value
        )
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (
        parsed.astimezone(timezone.utc).replace(tzinfo=None)
        if parsed.tzinfo
        else parsed
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-database-url", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--update-existing", action="store_true")
    args = parser.parse_args()
    result = migrate_strategy_history(
        source_database_url=args.source_database_url,
        limit=max(0, int(args.limit)),
        include_history=not args.no_history,
        dry_run=bool(args.dry_run),
        update_existing=bool(args.update_existing),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
