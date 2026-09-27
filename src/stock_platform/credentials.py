"""Encrypted broker credential vault."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select

from src.stock_platform.constants import BROKER_IDS
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import BrokerCredentialRecord
from src.stock_platform.security import (
    decrypt_credential_payload,
    encrypt_credential_payload,
)


class BrokerCredentialError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_credential(row: BrokerCredentialRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "name": row.name,
        "broker_id": row.broker_id,
        "environment": row.environment,
        "key_hint": row.key_hint,
        "is_active": bool(row.is_active),
        "last_verified_at": row.last_verified_at.isoformat() if row.last_verified_at else None,
        "last_error": row.last_error,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class BrokerCredentialService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()

    def create_credential(
        self,
        *,
        user_id: int,
        name: str,
        broker_id: str,
        environment: str,
        config: dict[str, Any],
    ) -> BrokerCredentialRecord:
        clean_name = (name or "").strip()
        clean_broker = (broker_id or "").strip().lower()
        clean_environment = (environment or "paper").strip().lower()
        if not clean_name or len(clean_name) > 128:
            raise BrokerCredentialError(
                "invalid_name",
                "Credential name must contain 1 to 128 characters",
            )
        if clean_broker not in BROKER_IDS:
            raise BrokerCredentialError("invalid_broker", "Unsupported broker")
        if clean_environment not in {"paper", "live"}:
            raise BrokerCredentialError("invalid_environment", "Invalid broker environment")
        if not isinstance(config, dict) or not config:
            raise BrokerCredentialError("invalid_config", "Credential config is required")

        key_hint = self._key_hint(config)
        encrypted = encrypt_credential_payload(config)
        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(BrokerCredentialRecord).where(
                    BrokerCredentialRecord.user_id == int(user_id),
                    BrokerCredentialRecord.name == clean_name,
                )
            )
            if existing is not None:
                raise BrokerCredentialError(
                    "credential_exists",
                    "A credential with this name already exists",
                    status_code=409,
                )
            row = BrokerCredentialRecord(
                user_id=int(user_id),
                name=clean_name,
                broker_id=clean_broker,
                environment=clean_environment,
                key_hint=key_hint,
                encrypted_config=encrypted,
                is_active=True,
            )
            session.add(row)
            session.flush()
            return row

    def list_credentials(self, *, user_id: int) -> list[BrokerCredentialRecord]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(BrokerCredentialRecord)
                    .where(BrokerCredentialRecord.user_id == int(user_id))
                    .order_by(BrokerCredentialRecord.id.desc())
                ).all()
            )

    def get_credential(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> Optional[BrokerCredentialRecord]:
        with self.db.session() as session:
            return session.scalar(
                select(BrokerCredentialRecord).where(
                    BrokerCredentialRecord.id == int(credential_id),
                    BrokerCredentialRecord.user_id == int(user_id),
                )
            )

    def decrypt_config(
        self,
        *,
        user_id: int,
        credential_id: int,
    ) -> dict[str, Any]:
        row = self.get_credential(user_id=user_id, credential_id=credential_id)
        if row is None or not row.is_active:
            raise BrokerCredentialError(
                "credential_not_found",
                "Broker credential not found",
                status_code=404,
            )
        return decrypt_credential_payload(row.encrypted_config)

    def delete_credential(self, *, user_id: int, credential_id: int) -> bool:
        with self.db.transaction(immediate=True) as session:
            row = session.scalar(
                select(BrokerCredentialRecord).where(
                    BrokerCredentialRecord.id == int(credential_id),
                    BrokerCredentialRecord.user_id == int(user_id),
                )
            )
            if row is None:
                return False
            session.delete(row)
            return True

    @staticmethod
    def _key_hint(config: dict[str, Any]) -> str:
        for key in ("api_key", "apiKey", "access_token", "token"):
            value = str(config.get(key) or "").strip()
            if not value:
                continue
            if len(value) <= 8:
                return f"{value[:2]}***"
            return f"{value[:4]}...{value[-4:]}"
        return ""

