"""Per-user settings backed by an isolated user database."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from sqlalchemy import Boolean, Column, DateTime, String, Text, select

from src.config import Config
from src.core.config_registry import (
    WEB_SETTINGS_HIDDEN_FROM_UI,
    get_field_definition,
    get_registered_field_keys,
)
from src.stock_platform.models import utcnow_naive
from src.stock_platform.security import (
    decrypt_credential_payload,
    encrypt_credential_payload,
)
from src.stock_platform.user_data import (
    PlatformUserDatabaseManager,
    UserDataBase,
)

_USER_SETTING_CATEGORIES = frozenset(
    {"base", "ai_model", "data_source", "notification", "agent", "backtest"}
)
_LLM_CHANNEL_KEY_RE = re.compile(
    r"^LLM_([A-Z0-9_]+)_(PROTOCOL|BASE_URL|API_KEY|API_KEYS|MODELS|EXTRA_HEADERS|ENABLED)$"
)
_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class PlatformUserSettingsError(ValueError):
    """Raised when a user setting is invalid or unavailable."""


class UserSettingRecord(UserDataBase):
    __tablename__ = "user_settings"

    key = Column(String(128), primary_key=True)
    value = Column(Text, nullable=False, default="")
    is_secret = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime,
        default=utcnow_naive,
        onupdate=utcnow_naive,
        nullable=False,
    )


class PlatformUserSettingsService:
    """Read and write settings only inside the authenticated user's data store."""

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None):
        self.db = database or PlatformUserDatabaseManager.get_instance()

    def get_settings(self, user_id: int, *, mask_token: str = "******") -> Dict[str, Any]:
        with self.db.session(int(user_id)) as session:
            records = list(session.scalars(select(UserSettingRecord)).all())

        items: List[Dict[str, Any]] = []
        for record in records:
            field = get_field_definition(record.key, "")
            value = mask_token if record.is_secret and record.value else record.value
            items.append(
                {
                    "key": record.key,
                    "value": value,
                    "raw_value_exists": bool(record.value),
                    "is_masked": bool(record.is_secret and record.value),
                    "is_sensitive": bool(record.is_secret),
                    "category": field.get("category", "uncategorized"),
                }
            )
        items.sort(key=lambda item: item["key"])
        return {
            "config_version": self._version_from_records(records),
            "mask_token": mask_token,
            "items": items,
        }

    def version(self, user_id: int) -> str:
        """Lightweight change-detection version used by cross-device sync."""
        with self.db.session(int(user_id)) as session:
            records = list(session.scalars(select(UserSettingRecord)).all())
        return self._version_from_records(records)

    def update_settings(
        self,
        user_id: int,
        *,
        items: Sequence[Dict[str, str]],
        mask_token: str = "******",
        expected_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        current = self.get_settings(user_id, mask_token=mask_token)
        if expected_version and expected_version != current["config_version"]:
            raise PlatformUserSettingsError("User settings version conflict")

        existing = self.get_decrypted_settings(user_id)
        effective = dict(existing)
        for item in items:
            key = str(item.get("key") or "").strip().upper()
            value = str(item.get("value") or "")
            if key:
                effective[key] = value

        channel_names = self._llm_channel_names(effective.get("LLM_CHANNELS", ""))
        for item in items:
            key = str(item.get("key") or "").strip().upper()
            value = str(item.get("value") or "")
            if not key:
                raise PlatformUserSettingsError("Setting key is required")
            if not self._is_allowed_key(key, channel_names):
                raise PlatformUserSettingsError(f"Setting is not user-editable: {key}")
            if value == mask_token and key in existing:
                continue
            self._validate_value(key, value)

        with self.db.transaction(int(user_id), immediate=True) as session:
            records = list(session.scalars(select(UserSettingRecord)).all())
            if expected_version and self._version_from_records(records) != expected_version:
                raise PlatformUserSettingsError("User settings version conflict")
            for item in items:
                key = str(item.get("key") or "").strip().upper()
                value = str(item.get("value") or "")
                if value == mask_token and key in existing:
                    continue
                record = session.get(UserSettingRecord, key)
                is_secret = self._is_sensitive_key(key)
                stored_value = (
                    encrypt_credential_payload({"value": value})
                    if is_secret
                    else value.replace("\n", "")
                )
                if record is None:
                    session.add(
                        UserSettingRecord(
                            key=key,
                            value=stored_value,
                            is_secret=is_secret,
                        )
                    )
                else:
                    record.value = stored_value
                    record.is_secret = is_secret
        from src.stock_platform.user_context import clear_cached_user_config

        clear_cached_user_config(user_id)
        return self.get_settings(user_id, mask_token=mask_token)

    def get_decrypted_settings(self, user_id: int) -> Dict[str, str]:
        with self.db.session(int(user_id)) as session:
            records = list(session.scalars(select(UserSettingRecord)).all())

        values: Dict[str, str] = {}
        for record in records:
            if not record.is_secret:
                values[record.key] = record.value
                continue
            try:
                payload = decrypt_credential_payload(record.value)
            except ValueError as exc:
                raise PlatformUserSettingsError(
                    f"Unable to decrypt setting: {record.key}"
                ) from exc
            values[record.key] = str(payload.get("value") or "")
        return values

    def build_config(self, user_id: int) -> Config:
        overrides = self._isolation_overrides()
        overrides.update(self.get_decrypted_settings(user_id))
        return Config._load_from_env_overrides(overrides)

    @staticmethod
    def _isolation_overrides() -> Dict[str, str]:
        """Start from product defaults without inheriting global user settings."""
        overrides: Dict[str, str] = {}
        for key in get_registered_field_keys():
            normalized = str(key).strip().upper()
            if normalized in WEB_SETTINGS_HIDDEN_FROM_UI:
                continue
            field = get_field_definition(normalized, "")
            if field.get("category") in _USER_SETTING_CATEGORIES:
                default_value = field.get("default_value")
                overrides[normalized] = "" if default_value is None else str(default_value)
        for key in os.environ:
            normalized = str(key).strip().upper()
            if _LLM_CHANNEL_KEY_RE.match(normalized):
                overrides[normalized] = ""
        return overrides

    def delete_setting(self, user_id: int, key: str) -> bool:
        normalized = (key or "").strip().upper()
        if not normalized:
            return False
        with self.db.transaction(int(user_id), immediate=True) as session:
            record = session.get(UserSettingRecord, normalized)
            if record is None:
                return False
            session.delete(record)
        from src.stock_platform.user_context import clear_cached_user_config

        clear_cached_user_config(user_id)
        return True

    @staticmethod
    def _llm_channel_names(raw_channels: str) -> Set[str]:
        return {
            item.strip().upper()
            for item in str(raw_channels or "").split(",")
            if item.strip()
        }

    def _is_allowed_key(self, key: str, channel_names: Set[str]) -> bool:
        if key in WEB_SETTINGS_HIDDEN_FROM_UI:
            return False
        match = _LLM_CHANNEL_KEY_RE.match(key)
        if match:
            return match.group(1) in channel_names
        if key not in get_registered_field_keys():
            return False
        field = get_field_definition(key, "")
        return bool(
            field.get("is_editable", True)
            and field.get("category") in _USER_SETTING_CATEGORIES
        )

    @staticmethod
    def _is_sensitive_key(key: str) -> bool:
        if key.endswith(("_API_KEY", "_API_KEYS", "_SECRET", "_TOKEN", "_EXTRA_HEADERS")):
            return True
        return bool(get_field_definition(key, "").get("is_sensitive", False))

    @staticmethod
    def _validate_value(key: str, value: str) -> None:
        field = get_field_definition(key, value)
        data_type = str(field.get("data_type") or "string")
        validation = field.get("validation") if isinstance(field.get("validation"), dict) else {}

        enum_values = validation.get("enum")
        if isinstance(enum_values, list) and value not in {str(item) for item in enum_values}:
            raise PlatformUserSettingsError(f"Setting has an unsupported value: {key}")

        if data_type == "boolean":
            if value.strip().lower() not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                raise PlatformUserSettingsError(f"Setting must be a boolean: {key}")
        elif data_type == "integer":
            try:
                number = int(value)
            except ValueError as exc:
                raise PlatformUserSettingsError(f"Setting must be an integer: {key}") from exc
            PlatformUserSettingsService._validate_numeric_range(key, number, validation)
        elif data_type == "number":
            try:
                number = float(value)
            except ValueError as exc:
                raise PlatformUserSettingsError(f"Setting must be a number: {key}") from exc
            PlatformUserSettingsService._validate_numeric_range(key, number, validation)
        elif data_type == "json":
            try:
                json.loads(value) if value.strip() else None
            except json.JSONDecodeError as exc:
                raise PlatformUserSettingsError(f"Setting must be valid JSON: {key}") from exc
        elif data_type == "time" and value and not _TIME_PATTERN.fullmatch(value):
            raise PlatformUserSettingsError(f"Setting must use HH:MM: {key}")

    @staticmethod
    def _validate_numeric_range(
        key: str,
        value: int | float,
        validation: Dict[str, Any],
    ) -> None:
        minimum = validation.get("min")
        maximum = validation.get("max")
        if minimum is not None and value < minimum:
            raise PlatformUserSettingsError(f"Setting is below the minimum: {key}")
        if maximum is not None and value > maximum:
            raise PlatformUserSettingsError(f"Setting is above the maximum: {key}")

    @staticmethod
    def _version_from_records(records: Iterable[UserSettingRecord]) -> str:
        digest = hashlib.sha256()
        for record in sorted(records, key=lambda item: item.key):
            digest.update(record.key.encode("utf-8"))
            digest.update(b"\0")
            digest.update((record.value or "").encode("utf-8"))
            digest.update(b"\0")
        return digest.hexdigest()
