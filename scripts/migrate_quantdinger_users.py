#!/usr/bin/env python3
"""Migrate QuantDinger users into the stock platform multi-user schema."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select  # noqa: E402

from src.stock_platform.database import StockPlatformDatabase  # noqa: E402
from src.stock_platform.models import PlatformUser  # noqa: E402

ROLE_MAP = {
    "admin": "admin",
    "manager": "manager",
    "user": "trader",
    "trader": "trader",
    "viewer": "viewer",
}
STATUS_MAP = {
    "active": "active",
    "disabled": "disabled",
    "locked": "locked",
    "pending": "disabled",
}


def map_role(value: Any) -> str:
    return ROLE_MAP.get(str(value or "").strip().lower(), "viewer")


def map_status(value: Any) -> str:
    return STATUS_MAP.get(str(value or "").strip().lower(), "disabled")


def migrate_users(
    *,
    source_database_url: str,
    limit: int = 0,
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
            query = """
                SELECT id, username, password_hash, email, nickname, status, role,
                       token_version, last_login_at, created_at, updated_at
                FROM qd_users
                ORDER BY id ASC
            """
            params: tuple[Any, ...] = ()
            if limit > 0:
                query += " LIMIT %s"
                params = (int(limit),)
            cursor.execute(query, params)
            rows = [dict(row) for row in cursor.fetchall()]

    if dry_run:
        return {
            "source_users": len(rows),
            "created": 0,
            "updated": 0,
            "skipped": len(rows),
        }

    database = StockPlatformDatabase.get_instance()
    created = 0
    updated = 0
    skipped = 0
    for offset in range(0, len(rows), 500):
        chunk = rows[offset:offset + 500]
        with database.transaction(immediate=True) as session:
            for raw in chunk:
                username = str(raw.get("username") or "").strip().lower()
                password_hash = str(raw.get("password_hash") or "").strip()
                if not username or not password_hash:
                    skipped += 1
                    continue
                existing = session.scalar(
                    select(PlatformUser).where(
                        (PlatformUser.username == username)
                        | (
                            (PlatformUser.legacy_source == "quantdinger")
                            & (PlatformUser.legacy_id == str(raw.get("id")))
                        )
                    )
                )
                if existing is not None and not update_existing:
                    skipped += 1
                    continue
                values = {
                    "username": username,
                    "password_hash": password_hash,
                    "role": map_role(raw.get("role")),
                    "status": map_status(raw.get("status")),
                    "display_name": str(raw.get("nickname") or username)[:128],
                    "email": str(raw.get("email") or "").strip()[:255],
                    "token_version": int(raw.get("token_version") or 1),
                    "last_login_at": _utc_naive(raw.get("last_login_at")),
                    "legacy_source": "quantdinger",
                    "legacy_id": str(raw.get("id")),
                }
                if existing is None:
                    existing = PlatformUser(**values)
                    session.add(existing)
                    created += 1
                else:
                    for key, value in values.items():
                        setattr(existing, key, value)
                    updated += 1
                if raw.get("created_at"):
                    existing.created_at = _utc_naive(raw.get("created_at"))
                if raw.get("updated_at"):
                    existing.updated_at = _utc_naive(raw.get("updated_at"))
    return {
        "source_users": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
    }


def _utc_naive(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-database-url", required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--update-existing", action="store_true")
    args = parser.parse_args()
    result = migrate_users(
        source_database_url=args.source_database_url,
        limit=max(0, int(args.limit)),
        dry_run=bool(args.dry_run),
        update_existing=bool(args.update_existing),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
