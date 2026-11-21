"""Real-time remote license enforcement for machine-bound platform users."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from sqlalchemy import select

from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.license_activation import (
    LicenseActivationError,
    LicenseActivationService,
)
from src.stock_platform.models import (
    PlatformMachineLicense,
    PlatformUser,
    utcnow_naive,
)


class PlatformLicenseDenied(PermissionError):
    """Raised when the remote license center no longer allows this machine."""


def _offline_mode() -> bool:
    """Whether remote license verification is disabled for local-only deployments.

    Only enabled when ``STOCK_PLATFORM_LICENSE_OFFLINE`` is explicitly set, so
    deployments with a reachable license center keep the existing enforcement.
    """
    return (os.getenv("STOCK_PLATFORM_LICENSE_OFFLINE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@dataclass
class _CacheEntry:
    checked_at: float
    valid: bool
    last_valid_at: Optional[float] = None


@dataclass
class _Resolution:
    checked_at: float
    machine_code: str
    payload: Dict[str, Any]
    valid: bool
    reason: str
    state: str
    error: str = ""


class PlatformLicenseGuard:
    """Verify a licensed machine against the license center with a short cache.

    A revoked entitlement is denied immediately. Temporary unregistered or
    expired responses during an administrative license replacement receive a
    short grace period because remote updates can briefly detach and re-bind a
    machine record. The local account and signed session are intentionally left
    intact so renewal or reinstate can recover without a new local identity.
    """

    _cache: Dict[str, _CacheEntry] = {}
    _resolution_cache: Dict[str, _Resolution] = {}
    _lock = threading.Lock()
    _cache_seconds = max(
        5.0,
        float(os.getenv("STOCK_PLATFORM_LICENSE_STATUS_CACHE_SECONDS", "30") or 30),
    )
    _network_grace_seconds = 900.0
    _update_grace_seconds = 300.0
    _started_at = time.monotonic()

    @classmethod
    def clear_for_user(cls, user: PlatformUser) -> None:
        """Drop a cached denial after an explicit successful activation or restore."""
        if user.legacy_source == "trial":
            return
        current_machine_code = cls._machine_code(user)
        primary_machine_code = cls._primary_machine_code(user)
        machine_codes = {
            item
            for item in (current_machine_code, primary_machine_code)
            if item
        }
        with cls._lock:
            for machine_code in machine_codes:
                machine_key = cls._machine_key(user, machine_code)
                cls._cache.pop(machine_key, None)
            if machine_codes:
                for allow_account_primary in (True, False):
                    cls._resolution_cache.pop(
                        cls._resolution_key(
                            user,
                            current_machine_code,
                            primary_machine_code,
                            allow_account_primary,
                        ),
                        None,
                    )

    def verify(
        self,
        user: PlatformUser,
        *,
        force: bool = False,
        machine_code: str = "",
    ) -> None:
        if user.legacy_source == "trial":
            return
        if _offline_mode():
            return
        if user.status != "active":
            raise PlatformLicenseDenied("Platform account is unavailable")

        current_machine_code = machine_code or self._machine_code(user)
        resolution = self.resolve_entitlement(
            user,
            current_machine_code=current_machine_code,
            force=force,
            allow_account_primary=False,
        )
        machine_key = self._machine_key(user, resolution.machine_code)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(machine_key)
            if not force and cached and now - cached.checked_at < self._cache_seconds:
                if cached.valid:
                    return
                raise PlatformLicenseDenied("Remote license is invalid")

        if resolution.error:
            if cached and cached.valid and now - cached.checked_at < self._network_grace_seconds:
                return
            if user.status == "active" and now - self._started_at <= self._network_grace_seconds:
                return
            raise PlatformLicenseDenied("Unable to verify remote license")

        valid = resolution.valid
        reason = resolution.reason
        state = resolution.state

        if (
            not valid
            and state in {"unregistered", "expired"}
            and cached
            and cached.last_valid_at is not None
            and now - cached.last_valid_at <= self._update_grace_seconds
        ):
            with self._lock:
                self._cache[machine_key] = _CacheEntry(
                    checked_at=now,
                    valid=True,
                    last_valid_at=cached.last_valid_at,
            )
            return

        if (
            not valid
            and state in {"unregistered", "expired"}
            and self._update_grace_seconds > 0
            and now - self._started_at <= self._update_grace_seconds
        ):
            return

        with self._lock:
            self._cache[machine_key] = _CacheEntry(
                checked_at=now,
                valid=valid,
                last_valid_at=now if valid else (cached.last_valid_at if cached else None),
            )
        if not valid:
            raise PlatformLicenseDenied(reason)

    def resolve_entitlement(
        self,
        user: PlatformUser,
        *,
        current_machine_code: str,
        force: bool = False,
        allow_account_primary: bool = True,
    ) -> _Resolution:
        """Resolve entitlement for the current device.

        Enforcement callers pass ``allow_account_primary=False`` so a license
        held on another machine cannot authorize this host. Display and rebind
        callers keep the fallback so an administrative license move stays
        visible while it is being re-registered.
        """
        current_machine_code = (
            current_machine_code or self._machine_code(user)
        ).strip()
        primary_machine_code = self._primary_machine_code(user)
        if _offline_mode():
            return _Resolution(
                checked_at=time.monotonic(),
                machine_code=current_machine_code or primary_machine_code,
                payload={"registered": True, "isPermanent": True, "offline": True},
                valid=True,
                reason="离线模式：已跳过授权中心校验",
                state="offline",
            )
        resolution_key = self._resolution_key(
            user,
            current_machine_code,
            primary_machine_code,
            allow_account_primary,
        )
        now = time.monotonic()
        with self._lock:
            cached = self._resolution_cache.get(resolution_key)
            if not force and cached and now - cached.checked_at < self._cache_seconds:
                return cached

        candidates = [
            item
            for item in (
                current_machine_code,
                primary_machine_code if allow_account_primary else "",
            )
            if item
        ]
        candidates = list(dict.fromkeys(candidates))
        service = LicenseActivationService()
        last_error = ""
        resolution: Optional[_Resolution] = None

        for candidate in candidates:
            try:
                payload = service.status(machine_code=candidate)
            except LicenseActivationError as exc:
                last_error = str(exc)
                continue

            valid, reason, state = self._evaluate(payload)
            resolution = _Resolution(
                checked_at=now,
                machine_code=candidate,
                payload=payload,
                valid=valid,
                reason=reason,
                state=state,
            )
            if valid:
                if user.legacy_source == "license_center":
                    self._apply_status(user, payload, candidate)
                break

        if resolution is None:
            resolution = _Resolution(
                checked_at=now,
                machine_code=current_machine_code or primary_machine_code,
                payload={},
                valid=False,
                reason="Unable to verify remote license",
                state="unavailable",
                error=last_error,
            )

        with self._lock:
            self._resolution_cache[resolution_key] = resolution
        return resolution

    @staticmethod
    def _machine_code(user: PlatformUser) -> str:
        from src.stock_platform.machine_identity import get_machine_code

        return get_machine_code()

    @staticmethod
    def _primary_machine_code(user: PlatformUser) -> str:
        from src.stock_platform.users import PlatformUserService

        return PlatformUserService().primary_device_machine_code(user)

    @classmethod
    def _machine_key(cls, user: PlatformUser, machine_code: str = "") -> str:
        resolved = (machine_code or cls._machine_code(user)).strip()
        return hashlib.sha256(resolved.encode("utf-8")).hexdigest()

    @staticmethod
    def _resolution_key(
        user: PlatformUser,
        current_machine_code: str,
        primary_machine_code: str,
        allow_account_primary: bool = True,
    ) -> str:
        raw = (
            f"{int(user.id)}|{current_machine_code.strip()}|"
            f"{primary_machine_code.strip()}|{1 if allow_account_primary else 0}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _field(payload: Dict[str, Any], name: str, default: Any = None) -> Any:
        lowered = {str(key).lower(): value for key, value in payload.items()}
        return lowered.get(name.lower(), default)

    def _evaluate(self, payload: Dict[str, Any]) -> tuple[bool, str, str]:
        registered = bool(self._field(payload, "registered", False))
        revoked = bool(self._field(payload, "revoked", False))
        not_found = bool(self._field(payload, "notFound", False))
        permanent = bool(self._field(payload, "isPermanent", False))
        days_remaining = self._field(payload, "daysRemaining")
        if not registered or not_found:
            return False, "机器码未在授权中心注册", "unregistered"
        if revoked:
            return False, "授权已被授权中心吊销", "revoked"
        if not permanent:
            try:
                if days_remaining is not None and int(days_remaining) < 0:
                    return False, "授权已过期", "expired"
            except (TypeError, ValueError):
                pass
            expiry = self._field(payload, "expiryDate")
            if expiry:
                try:
                    from datetime import datetime, timezone

                    parsed = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
                    if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
                    if parsed < utcnow_naive():
                        return False, "授权已过期", "expired"
                except ValueError:
                    pass
        return True, "授权有效", "active"

    def _apply_status(
        self,
        user: PlatformUser,
        payload: Dict[str, Any],
        machine_code: str,
    ) -> None:
        database = StockPlatformDatabase.get_instance()
        permanent = bool(PlatformLicenseGuard._field(payload, "isPermanent", False))
        expiry_raw = PlatformLicenseGuard._field(payload, "expiryDate")
        expiry = None
        if expiry_raw:
            try:
                from datetime import datetime

                expiry = datetime.fromisoformat(str(expiry_raw).replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                expiry = None
        with database.transaction(immediate=True) as session:
            machine_key = self._machine_key(user, machine_code)
            license_row = session.scalar(
                select(PlatformMachineLicense).where(
                    PlatformMachineLicense.machine_key == machine_key
                )
            )
            if license_row is None:
                license_row = session.scalar(
                    select(PlatformMachineLicense).where(
                        PlatformMachineLicense.user_id == int(user.id)
                    )
                )
                if license_row is None:
                    license_row = PlatformMachineLicense(
                        machine_key=machine_key,
                        user_id=int(user.id),
                    )
                    session.add(license_row)
                else:
                    license_row.machine_key = machine_key
            elif int(license_row.user_id) != int(user.id):
                # The machine license belongs to the licensed platform identity,
                # not to an administrator or another local account using the host.
                license_row.user_id = int(user.id)
            license_row.is_permanent = permanent
            license_row.expires_at = None if permanent else expiry
            plan = PlatformLicenseGuard._field(payload, "licenseType")
            if plan:
                license_row.plan = str(plan)
