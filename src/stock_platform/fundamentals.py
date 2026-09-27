"""Point-in-time fundamental snapshots."""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Optional

from sqlalchemy import select

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService
from src.stock_platform.models import FundamentalSnapshotRecord


class FundamentalPlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


FUNDAMENTAL_FIELDS = (
    "revenue",
    "net_income",
    "book_value",
    "shareholder_equity",
    "total_debt",
    "free_cash_flow",
    "shares_outstanding",
    "market_cap",
    "pe_ratio",
    "pb_ratio",
    "return_on_equity",
    "revenue_growth",
    "debt_to_equity",
)


def serialize_fundamental(row: FundamentalSnapshotRecord) -> dict[str, Any]:
    payload = {
        "id": int(row.id),
        "instrument_id": int(row.instrument_id),
        "period_end": row.period_end.isoformat(),
        "available_at": row.available_at.isoformat(),
        "frequency": row.frequency,
        "currency": row.currency,
        "source": row.source,
        "source_version": row.source_version,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    payload.update({field: getattr(row, field) for field in FUNDAMENTAL_FIELDS})
    return payload


class FundamentalService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()
        self.instruments = InstrumentService(self.db)

    def upsert_snapshot(
        self,
        *,
        market: str,
        symbol: str,
        period_end: date,
        available_at: date,
        frequency: str,
        currency: str,
        source: str,
        source_version: str = "",
        metrics: Optional[dict[str, Any]] = None,
        payload: Optional[dict[str, Any]] = None,
    ) -> FundamentalSnapshotRecord:
        clean_frequency = (frequency or "quarterly").strip().lower()
        if clean_frequency not in {"quarterly", "annual", "ttm"}:
            raise FundamentalPlatformError("invalid_frequency", "Invalid fundamental frequency")
        if available_at < period_end:
            raise FundamentalPlatformError(
                "invalid_availability",
                "available_at cannot be earlier than period_end",
            )
        clean_source = (source or "").strip()
        if not clean_source:
            raise FundamentalPlatformError("source_required", "Fundamental source is required")
        instrument = self.instruments.ensure_instrument(market=market, symbol=symbol)
        clean_metrics = self._normalize_metrics(metrics or {})
        with self.db.transaction(immediate=True) as session:
            row = session.scalar(
                select(FundamentalSnapshotRecord).where(
                    FundamentalSnapshotRecord.instrument_id == instrument.id,
                    FundamentalSnapshotRecord.period_end == period_end,
                    FundamentalSnapshotRecord.available_at == available_at,
                    FundamentalSnapshotRecord.frequency == clean_frequency,
                    FundamentalSnapshotRecord.source == clean_source,
                )
            )
            if row is None:
                row = FundamentalSnapshotRecord(
                    instrument_id=instrument.id,
                    period_end=period_end,
                    available_at=available_at,
                    frequency=clean_frequency,
                    currency=(currency or instrument.currency or "").strip().upper()[:16],
                    source=clean_source[:64],
                    source_version=(source_version or "").strip()[:64],
                    payload_json=json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                    **clean_metrics,
                )
                session.add(row)
            else:
                for field, value in clean_metrics.items():
                    setattr(row, field, value)
                row.currency = (currency or row.currency or instrument.currency or "").strip().upper()[:16]
                row.source_version = (source_version or row.source_version or "").strip()[:64]
                row.payload_json = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
            session.flush()
            return row

    def list_latest_as_of(
        self,
        *,
        market: str,
        symbol: str,
        as_of: date,
        limit: int = 20,
    ) -> list[FundamentalSnapshotRecord]:
        instrument = self.instruments.ensure_instrument(market=market, symbol=symbol)
        bounded_limit = max(1, min(int(limit), 100))
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(FundamentalSnapshotRecord)
                    .where(
                        FundamentalSnapshotRecord.instrument_id == instrument.id,
                        FundamentalSnapshotRecord.available_at <= as_of,
                    )
                    .order_by(
                        FundamentalSnapshotRecord.available_at.desc(),
                        FundamentalSnapshotRecord.period_end.desc(),
                        FundamentalSnapshotRecord.id.desc(),
                    )
                    .limit(bounded_limit)
                ).all()
            )

    @staticmethod
    def _normalize_metrics(metrics: dict[str, Any]) -> dict[str, Optional[float]]:
        output: dict[str, Optional[float]] = {}
        for field in FUNDAMENTAL_FIELDS:
            value = metrics.get(field)
            if value is None or value == "":
                output[field] = None
                continue
            try:
                output[field] = float(value)
            except (TypeError, ValueError) as exc:
                raise FundamentalPlatformError(
                    "invalid_metric",
                    f"Fundamental metric {field} must be numeric",
                ) from exc
        return output

