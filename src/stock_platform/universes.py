"""Point-in-time stock universe management."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy import or_, select

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService, normalize_market
from src.stock_platform.models import (
    InstrumentRecord,
    UniverseMemberRecord,
    UniverseRecord,
    UniverseSnapshotRecord,
)

_CODE_RE = re.compile(r"[^a-z0-9_-]+")
UNIVERSE_TYPES = frozenset(
    {"manual", "watchlist", "index", "etf", "market_cap", "market"}
)
MAX_MEMBERS = 5000


class UniversePlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_universe(
    row: UniverseRecord,
    *,
    member_count: int = 0,
    history_from: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "owner_id": int(row.owner_id) if row.owner_id else None,
        "code": row.code,
        "name": row.name,
        "market": row.market,
        "universe_type": row.universe_type,
        "source": row.source,
        "is_system": bool(row.is_system),
        "status": row.status,
        "member_count": int(member_count),
        "history_from": history_from,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class UniverseService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()
        self.instruments = InstrumentService(self.db)

    def create_universe(
        self,
        *,
        owner_id: int,
        name: str,
        market: str,
        universe_type: str = "manual",
        members: Optional[list[dict[str, Any]]] = None,
        code: str = "",
        source: str = "manual",
        is_system: bool = False,
        valid_from: Optional[date] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> UniverseRecord:
        clean_name = (name or "").strip()
        if not clean_name or len(clean_name) > 160:
            raise UniversePlatformError(
                "invalid_name",
                "Universe name must contain 1 to 160 characters",
            )
        clean_type = (universe_type or "manual").strip().lower()
        if clean_type not in UNIVERSE_TYPES:
            raise UniversePlatformError("invalid_type", "Invalid universe type")
        clean_market = (market or "").strip().lower()
        if clean_market and clean_market != "mixed":
            clean_market = normalize_market(clean_market)
        clean_code = (code or _slug(clean_name)).strip().lower()
        clean_code = _CODE_RE.sub("-", clean_code).strip("-_")[:96]
        if not clean_code:
            raise UniversePlatformError("invalid_code", "Universe code is required")
        member_rows = self._normalize_members(
            members or [],
            default_market="" if clean_market == "mixed" else clean_market,
        )

        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(UniverseRecord).where(
                    UniverseRecord.owner_id == int(owner_id),
                    UniverseRecord.code == clean_code,
                )
            )
            if existing is not None:
                raise UniversePlatformError(
                    "universe_exists",
                    "Universe code already exists",
                    status_code=409,
                )
            row = UniverseRecord(
                owner_id=int(owner_id),
                code=clean_code,
                name=clean_name,
                market=clean_market,
                universe_type=clean_type,
                source=(source or "manual").strip()[:64],
                is_system=bool(is_system),
                status="active",
                metadata_json=json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
            )
            session.add(row)
            session.flush()
            self._insert_members(
                session,
                universe_id=int(row.id),
                members=member_rows,
                valid_from=valid_from or date.today(),
            )
            session.flush()
            return row

    def list_universes(
        self,
        *,
        owner_id: int,
        include_system: bool = True,
    ) -> list[dict[str, Any]]:
        with self.db.session() as session:
            condition = UniverseRecord.owner_id == int(owner_id)
            if include_system:
                condition = or_(condition, UniverseRecord.is_system.is_(True))
            rows = list(
                session.scalars(
                    select(UniverseRecord)
                    .where(condition, UniverseRecord.status != "deprecated")
                    .order_by(UniverseRecord.is_system.desc(), UniverseRecord.id.asc())
                ).all()
            )
            output = []
            for row in rows:
                count = len(self._current_members(session, int(row.id), date.today()))
                history_from = session.scalar(
                    select(UniverseMemberRecord.valid_from)
                    .where(UniverseMemberRecord.universe_id == row.id)
                    .order_by(UniverseMemberRecord.valid_from.asc())
                    .limit(1)
                )
                output.append(
                    serialize_universe(
                        row,
                        member_count=count,
                        history_from=history_from.isoformat() if history_from else None,
                    )
                )
            return output

    def get_universe(
        self,
        *,
        owner_id: int,
        universe_id: int,
        as_of: Optional[date] = None,
    ) -> tuple[UniverseRecord, list[dict[str, Any]]]:
        with self.db.session() as session:
            row = session.scalar(
                select(UniverseRecord).where(
                    UniverseRecord.id == int(universe_id),
                    or_(
                        UniverseRecord.owner_id == int(owner_id),
                        UniverseRecord.is_system.is_(True),
                    ),
                )
            )
            if row is None:
                raise UniversePlatformError(
                    "universe_not_found",
                    "Universe not found",
                    status_code=404,
                )
            members = self._current_members(
                session,
                int(universe_id),
                as_of or date.today(),
            )
            return row, members

    def replace_members(
        self,
        *,
        owner_id: int,
        universe_id: int,
        members: list[dict[str, Any]],
        as_of: Optional[date] = None,
    ) -> tuple[UniverseRecord, list[dict[str, Any]]]:
        effective_date = as_of or date.today()
        with self.db.session() as session:
            existing = session.scalar(
                select(UniverseRecord).where(
                    UniverseRecord.id == int(universe_id),
                    UniverseRecord.owner_id == int(owner_id),
                    UniverseRecord.is_system.is_(False),
                )
            )
            if existing is None:
                raise UniversePlatformError(
                    "universe_not_editable",
                    "Universe is not editable",
                    status_code=404,
                )
            default_market = "" if existing.market == "mixed" else existing.market
        normalized = self._normalize_members(
            members,
            default_market=default_market,
        )

        with self.db.transaction(immediate=True) as session:
            row = session.scalar(
                select(UniverseRecord).where(
                    UniverseRecord.id == int(universe_id),
                    UniverseRecord.owner_id == int(owner_id),
                    UniverseRecord.is_system.is_(False),
                )
            )
            if row is None:
                raise UniversePlatformError(
                    "universe_not_editable",
                    "Universe is not editable",
                    status_code=404,
                )
            current = self._current_members(session, int(row.id), effective_date)
            for member in current:
                member_row = session.get(UniverseMemberRecord, int(member["member_id"]))
                if member_row is not None:
                    member_row.valid_to = effective_date - timedelta(days=1)
            self._insert_members(
                session,
                universe_id=int(row.id),
                members=normalized,
                valid_from=effective_date,
            )
            session.flush()
            updated_members = self._current_members(session, int(row.id), effective_date)
            return row, updated_members

    def create_snapshot(
        self,
        *,
        owner_id: int,
        universe_id: int,
        as_of: Optional[date] = None,
    ) -> UniverseSnapshotRecord:
        snapshot_date = as_of or date.today()
        with self.db.transaction(immediate=True) as session:
            universe = session.scalar(
                select(UniverseRecord).where(
                    UniverseRecord.id == int(universe_id),
                    or_(
                        UniverseRecord.owner_id == int(owner_id),
                        UniverseRecord.is_system.is_(True),
                    ),
                )
            )
            if universe is None:
                raise UniversePlatformError(
                    "universe_not_found",
                    "Universe not found",
                    status_code=404,
                )
            members = self._current_members(session, int(universe_id), snapshot_date)
            canonical = [
                {
                    "instrument_id": member["instrument_id"],
                    "market": member["market"],
                    "symbol": member["symbol"],
                    "weight": member["weight"],
                    "rank": member["rank"],
                }
                for member in members
            ]
            payload = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
            content_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            existing = session.scalar(
                select(UniverseSnapshotRecord).where(
                    UniverseSnapshotRecord.universe_id == int(universe_id),
                    UniverseSnapshotRecord.as_of == snapshot_date,
                    UniverseSnapshotRecord.content_hash == content_hash,
                )
            )
            if existing is not None:
                return existing
            row = UniverseSnapshotRecord(
                universe_id=int(universe_id),
                as_of=snapshot_date,
                content_hash=content_hash,
                member_count=len(canonical),
                members_json=payload,
            )
            session.add(row)
            session.flush()
            return row

    def _normalize_members(
        self,
        members: list[dict[str, Any]],
        *,
        default_market: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(members, list):
            raise UniversePlatformError("invalid_members", "Members must be a list")
        if len(members) > MAX_MEMBERS:
            raise UniversePlatformError(
                "too_many_members",
                f"Universe cannot contain more than {MAX_MEMBERS} members",
            )
        output: list[dict[str, Any]] = []
        dedupe: set[int] = set()
        for raw in members:
            if not isinstance(raw, dict):
                raise UniversePlatformError("invalid_member", "Invalid universe member")
            market = str(raw.get("market") or default_market or "").strip()
            symbol = str(raw.get("symbol") or "").strip()
            instrument = self.instruments.ensure_instrument(
                market=market,
                symbol=symbol,
                name=str(raw.get("name") or ""),
            )
            instrument_id = int(instrument.id)
            if instrument_id in dedupe:
                continue
            dedupe.add(instrument_id)
            output.append(
                {
                    "instrument_id": instrument_id,
                    "market": instrument.market,
                    "symbol": instrument.symbol,
                    "name": instrument.name,
                    "weight": _optional_float(raw.get("weight")),
                    "rank": _optional_int(raw.get("rank")),
                    "metadata": raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
                }
            )
        return output

    @staticmethod
    def _insert_members(
        session,
        *,
        universe_id: int,
        members: list[dict[str, Any]],
        valid_from: date,
    ) -> None:
        for member in members:
            session.add(
                UniverseMemberRecord(
                    universe_id=int(universe_id),
                    instrument_id=int(member["instrument_id"]),
                    weight=member.get("weight"),
                    rank=member.get("rank"),
                    valid_from=valid_from,
                    valid_to=None,
                    metadata_json=json.dumps(
                        member.get("metadata") or {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                )
            )

    @staticmethod
    def _current_members(
        session,
        universe_id: int,
        as_of: date,
    ) -> list[dict[str, Any]]:
        rows = session.execute(
            select(UniverseMemberRecord, InstrumentRecord)
            .join(InstrumentRecord, InstrumentRecord.id == UniverseMemberRecord.instrument_id)
            .where(
                UniverseMemberRecord.universe_id == int(universe_id),
                UniverseMemberRecord.valid_from <= as_of,
                or_(
                    UniverseMemberRecord.valid_to.is_(None),
                    UniverseMemberRecord.valid_to >= as_of,
                ),
            )
            .order_by(UniverseMemberRecord.rank.asc(), InstrumentRecord.symbol.asc())
        ).all()
        return [
            {
                "member_id": int(member.id),
                "instrument_id": int(instrument.id),
                "market": instrument.market,
                "symbol": instrument.symbol,
                "name": instrument.name,
                "weight": float(member.weight) if member.weight is not None else None,
                "rank": int(member.rank) if member.rank is not None else None,
                "valid_from": member.valid_from.isoformat(),
                "valid_to": member.valid_to.isoformat() if member.valid_to else None,
            }
            for member, instrument in rows
        ]


def _slug(value: str) -> str:
    return (_CODE_RE.sub("-", (value or "").strip().lower()).strip("-_") or "universe")[:48]


def _optional_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise UniversePlatformError("invalid_weight", "Member weight must be numeric") from exc


def _optional_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise UniversePlatformError("invalid_rank", "Member rank must be an integer") from exc
