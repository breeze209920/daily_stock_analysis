"""Multi-user identity, role, and login services."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func, or_, select, update

from src.stock_platform.constants import PLATFORM_ROLES, PLATFORM_USER_STATUSES
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.machine_identity import normalize_machine_code
from src.stock_platform.models import (
    PlatformAuditLog,
    PlatformDeviceBinding,
    PlatformLoginAttempt,
    PlatformMachineLicense,
    PlatformMachineTrial,
    PlatformUser,
    utcnow_naive,
)
from src.stock_platform.security import (
    hash_password,
    is_legacy_password_hash,
    verify_password,
)

logger = logging.getLogger(__name__)

LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 300
ROLE_RANK = {"viewer": 10, "trader": 20, "manager": 30, "admin": 40}


class PlatformUserError(ValueError):
    """Stable user-facing platform authentication error."""

    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_user(user: PlatformUser) -> dict[str, Any]:
    return {
        "id": int(user.id),
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "must_change_password": bool(user.must_change_password),
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "updated_at": user.updated_at.isoformat() if user.updated_at else None,
    }


class PlatformUserService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()

    def bootstrap_required(self) -> bool:
        with self.db.session() as session:
            return int(session.scalar(select(func.count(PlatformUser.id))) or 0) == 0

    def bootstrap(
        self,
        *,
        username: str,
        password: str,
        display_name: str = "",
        email: str = "",
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        clean_username = self._normalize_username(username)
        with self.db.transaction(immediate=True) as session:
            user_count = int(session.scalar(select(func.count(PlatformUser.id))) or 0)
            if user_count > 0:
                raise PlatformUserError(
                    "bootstrap_completed",
                    "Platform administrator has already been initialized",
                    status_code=409,
                )
            user = PlatformUser(
                username=clean_username,
                password_hash=hash_password(password),
                role="admin",
                status="active",
                display_name=(display_name or clean_username).strip()[:128],
                email=(email or "").strip()[:255],
            )
            session.add(user)
            session.flush()
            self._audit(
                session,
                user_id=user.id,
                action="bootstrap_admin",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
            )
            session.flush()
            return user

    def register(
        self,
        *,
        username: str,
        password: str,
        display_name: str = "",
        email: str = "",
        role: str = "viewer",
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        """Public self-registration. Creates a new account with role='viewer' by default."""
        clean_username = self._normalize_username(username)
        role = self._validate_role(role or "viewer")
        clean_email = (email or "").strip().lower()[:255]
        if clean_email and len(clean_email) < 3:
            clean_email = ""
        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(PlatformUser).where(PlatformUser.username == clean_username)
            )
            if existing is not None:
                raise PlatformUserError(
                    "username_exists",
                    "Username is already in use",
                    status_code=409,
                )
            if clean_email:
                existing_email = session.scalar(
                    select(PlatformUser).where(PlatformUser.email == clean_email)
                )
                if existing_email is not None:
                    raise PlatformUserError(
                        "email_exists",
                        "Email is already in use",
                        status_code=409,
                    )
            user = PlatformUser(
                username=clean_username,
                password_hash=hash_password(password),
                role=role,
                status="active",
                display_name=(display_name or clean_username).strip()[:128],
                email=clean_email,
            )
            session.add(user)
            session.flush()
            self._audit(
                session,
                user_id=user.id,
                action="register",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
                details={"username": clean_username},
            )
            session.flush()
            return user

    def authenticate(
        self,
        *,
        username: str,
        password: str,
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        clean_username = self._normalize_username(username)
        identifier = self._rate_limit_identifier(clean_username, client_ip)
        now = utcnow_naive()

        with self.db.transaction(immediate=True) as session:
            attempt = session.scalar(
                select(PlatformLoginAttempt).where(
                    PlatformLoginAttempt.identifier == identifier
                )
            )
            if attempt and attempt.locked_until and attempt.locked_until > now:
                raise PlatformUserError(
                    "rate_limited",
                    "Too many failed login attempts; try again later",
                    status_code=429,
                )

            user = session.scalar(
                select(PlatformUser).where(PlatformUser.username == clean_username)
            )
            valid = bool(
                user
                and user.status == "active"
                and verify_password(password, user.password_hash)
            )
            if not valid:
                self._record_failure(session, identifier, now)
                raise PlatformUserError(
                    "invalid_credentials",
                    "Invalid username or password",
                    status_code=401,
                )

            if is_legacy_password_hash(user.password_hash):
                # Imported accounts stay able to sign in, but a successful login
                # retires the single-round SHA-256 record immediately.
                user.password_hash = hash_password(password)

            if attempt is not None:
                session.delete(attempt)
            user.last_login_at = now
            self._audit(
                session,
                user_id=user.id,
                action="login",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
            )
            session.flush()
            return user

    def activate_licensed_machine(
        self,
        *,
        machine_code: str,
        registration_code: str = "",
        username: str = "",
        password: str = "",
        license_payload: Optional[dict[str, Any]] = None,
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        """Create or refresh the local identity bound to an activated machine."""
        clean_machine = (machine_code or "").strip()
        if not clean_machine:
            raise PlatformUserError("invalid_machine_code", "Machine code is required")

        machine_key = hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()
        requested_username = (
            self._normalize_username(username)
            if username.strip()
            else ""
        )
        payload = license_payload if isinstance(license_payload, dict) else {}
        license_info = {}
        if payload:
            raw_license_info = payload.get("LicenseInfo") or payload.get("licenseInfo")
            if isinstance(raw_license_info, dict):
                license_info = raw_license_info
        display_name = str(
            license_info.get("UserName")
            or license_info.get("userName")
            or license_info.get("CustomerName")
            or "授权用户"
        ).strip()[:128]
        email = str(license_info.get("Email") or license_info.get("email") or "").strip()[:255]

        with self.db.transaction(immediate=True) as session:
            user = session.scalar(
                select(PlatformUser).where(
                    PlatformUser.legacy_source == "license_center",
                    PlatformUser.legacy_id == machine_key,
                )
            )
            if user is None and requested_username:
                user = session.scalar(
                    select(PlatformUser).where(
                        PlatformUser.username == requested_username
                    )
                )
                if user is not None:
                    if not password or not verify_password(password, user.password_hash):
                        raise PlatformUserError(
                            "invalid_credentials",
                            "Invalid username or password",
                            status_code=401,
                        )
                    if user.status != "active":
                        raise PlatformUserError(
                            "user_inactive",
                            "This account has been disabled",
                            status_code=403,
                        )
                    user.legacy_source = "license_center"
                    user.legacy_id = machine_key
            if user is None:
                user_count = int(session.scalar(select(func.count(PlatformUser.id))) or 0)
                clean_username = requested_username or f"stock_{machine_key[:16]}"
                if session.scalar(
                    select(PlatformUser).where(PlatformUser.username == clean_username)
                ):
                    raise PlatformUserError(
                        "username_exists",
                        "Username is already in use",
                        status_code=409,
                    )
                user = PlatformUser(
                    username=clean_username,
                    password_hash=(
                        hash_password(password)
                        if password
                        else hash_password(secrets.token_urlsafe(32))
                    ),
                    role="admin" if user_count == 0 else "viewer",
                    status="active",
                    display_name=display_name or "授权用户",
                    email=email,
                    legacy_source="license_center",
                    legacy_id=machine_key,
                )
                session.add(user)
                session.flush()
            elif user.status == "locked":
                # Older builds permanently locked a machine after remote revocation.
                # A fresh successful activation is an explicit re-authorization.
                user.status = "active"
                user.display_name = display_name or user.display_name
                if email:
                    user.email = email
            elif user.status != "active":
                raise PlatformUserError(
                    "user_inactive",
                    "This machine account has been disabled",
                    status_code=403,
                )
            else:
                if requested_username:
                    clean_username = requested_username
                    conflict = session.scalar(
                        select(PlatformUser).where(
                            PlatformUser.username == clean_username,
                            PlatformUser.id != user.id,
                        )
                    )
                    if conflict is not None:
                        raise PlatformUserError(
                            "username_exists",
                            "Username is already in use",
                            status_code=409,
                        )
                    user.username = clean_username
                if password:
                    user.password_hash = hash_password(password)
                    user.must_change_password = False
                user.display_name = display_name or user.display_name
                if email:
                    user.email = email

            plan = str(
                license_info.get("Type")
                or license_info.get("type")
                or payload.get("Type")
                or payload.get("type")
                or "Professional"
            ).strip()
            is_permanent = bool(
                license_info.get("IsPermanent")
                or license_info.get("isPermanent")
                or payload.get("IsPermanent")
                or payload.get("isPermanent")
            )
            expires_at = self._parse_license_datetime(
                license_info.get("ExpirationDate")
                or license_info.get("expirationDate")
                or payload.get("ExpirationDate")
                or payload.get("expirationDate")
            )
            machine_licenses = list(
                session.scalars(
                    select(PlatformMachineLicense).where(
                        PlatformMachineLicense.user_id == int(user.id)
                    )
                )
            )
            machine_license = next(
                (
                    item
                    for item in machine_licenses
                    if item.machine_key == machine_key
                ),
                machine_licenses[0] if machine_licenses else None,
            )
            if machine_license is None:
                machine_license = PlatformMachineLicense(
                    machine_key=machine_key,
                    user_id=int(user.id),
                )
                session.add(machine_license)
            elif machine_license.machine_key != machine_key:
                conflict = session.scalar(
                    select(PlatformMachineLicense).where(
                        PlatformMachineLicense.machine_key == machine_key
                    )
                )
                if conflict is not None:
                    if int(conflict.user_id) == int(user.id):
                        session.delete(conflict)
                        session.flush()
                    else:
                        raise PlatformUserError(
                            "machine_already_bound",
                            "This machine is already bound to another account",
                            status_code=409,
                        )
                machine_license.machine_key = machine_key
            for duplicate in machine_licenses:
                if duplicate is not machine_license:
                    session.delete(duplicate)
            machine_license.plan = plan
            machine_license.is_permanent = is_permanent
            machine_license.expires_at = None if is_permanent else expires_at
            machine_license.registration_code_hash = hashlib.sha256(
                (registration_code or "").encode("utf-8")
            ).hexdigest()
            self._bind_device_in_session(
                session,
                user_id=int(user.id),
                machine_code=clean_machine,
                is_primary=True,
            )

            user.last_login_at = utcnow_naive()
            self._audit(
                session,
                user_id=user.id,
                action="activate_machine",
                target_type="machine",
                target_id=machine_key[:16],
                request_id=request_id,
                client_ip=client_ip,
            )
            session.flush()
            return user

    def primary_device_machine_code(self, user: PlatformUser) -> str:
        with self.db.session() as session:
            binding = session.scalar(
                select(PlatformDeviceBinding)
                .where(PlatformDeviceBinding.user_id == int(user.id))
                .order_by(
                    PlatformDeviceBinding.is_primary.desc(),
                    PlatformDeviceBinding.created_at.asc(),
                )
            )
            return str(binding.machine_code or "") if binding is not None else ""

    def owned_machine_codes(self, user: PlatformUser) -> list[str]:
        """Return this account's device codes that have a local license row."""
        with self.db.session() as session:
            bindings = list(
                session.scalars(
                    select(PlatformDeviceBinding)
                    .where(PlatformDeviceBinding.user_id == int(user.id))
                    .order_by(
                        PlatformDeviceBinding.is_primary.desc(),
                        PlatformDeviceBinding.created_at.asc(),
                    )
                )
            )
            license_keys = {
                str(key)
                for key in session.scalars(
                    select(PlatformMachineLicense.machine_key).where(
                        PlatformMachineLicense.user_id == int(user.id)
                    )
                )
            }

        owned: list[str] = []
        for binding in bindings:
            machine_code = normalize_machine_code(binding.machine_code)
            if not machine_code:
                continue
            machine_key = hashlib.sha256(machine_code.encode("utf-8")).hexdigest()
            if machine_key in license_keys and machine_code not in owned:
                owned.append(machine_code)
        return owned

    def user_owns_machine_license(
        self,
        user: PlatformUser,
        machine_code: str,
    ) -> bool:
        """Return whether this machine has a local license for this account."""
        clean_machine = normalize_machine_code(machine_code)
        if not clean_machine:
            return False
        machine_key = hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()
        with self.db.session() as session:
            return (
                session.scalar(
                    select(PlatformMachineLicense.id).where(
                        PlatformMachineLicense.machine_key == machine_key,
                        PlatformMachineLicense.user_id == int(user.id),
                    )
                )
                is not None
            )

    def bind_device(
        self,
        user: PlatformUser,
        machine_code: str,
        *,
        is_primary: bool = False,
        request_id: str = "",
        client_ip: str = "",
    ) -> None:
        clean_machine = normalize_machine_code(machine_code)
        if not clean_machine:
            raise PlatformUserError("invalid_machine_code", "Machine code is required")
        with self.db.transaction(immediate=True) as session:
            self._bind_device_in_session(
                session,
                user_id=int(user.id),
                machine_code=clean_machine,
                is_primary=is_primary,
            )
            self._audit(
                session,
                user_id=user.id,
                action="bind_device",
                target_type="device",
                target_id=hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()[:16],
                request_id=request_id,
                client_ip=client_ip,
            )

    def rebind_primary_device(
        self,
        user: PlatformUser,
        machine_code: str,
        *,
        license_payload: Optional[dict[str, Any]] = None,
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        """Move the local account entitlement to a newly authorized device."""
        clean_machine = normalize_machine_code(machine_code)
        if not clean_machine:
            raise PlatformUserError("invalid_machine_code", "Machine code is required")
        machine_key = hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()
        payload = license_payload if isinstance(license_payload, dict) else {}

        with self.db.transaction(immediate=True) as session:
            current = session.get(PlatformUser, int(user.id))
            if current is None or current.status != "active":
                raise PlatformUserError(
                    "user_not_found",
                    "Platform user is unavailable",
                    status_code=404,
                )
            conflict = session.scalar(
                select(PlatformMachineLicense).where(
                    PlatformMachineLicense.machine_key == machine_key,
                    PlatformMachineLicense.user_id != int(current.id),
                )
            )
            if conflict is not None:
                raise PlatformUserError(
                    "machine_already_bound",
                    "This machine is already bound to another account",
                    status_code=409,
                )

            machine_license = session.scalar(
                select(PlatformMachineLicense).where(
                    PlatformMachineLicense.user_id == int(current.id)
                )
            )
            if machine_license is None:
                machine_license = PlatformMachineLicense(
                    machine_key=machine_key,
                    user_id=int(current.id),
                )
                session.add(machine_license)
            else:
                machine_license.machine_key = machine_key

            plan = str(
                payload.get("LicenseType")
                or payload.get("licenseType")
                or payload.get("Type")
                or payload.get("type")
                or machine_license.plan
                or ""
            ).strip()
            permanent = bool(
                payload.get("IsPermanent")
                or payload.get("isPermanent")
                or False
            )
            expires_at = self._parse_license_datetime(
                payload.get("ExpirationDate")
                or payload.get("expirationDate")
                or payload.get("ExpiryDate")
                or payload.get("expiryDate")
            )
            machine_license.plan = plan
            machine_license.is_permanent = permanent
            machine_license.expires_at = None if permanent else expires_at
            current.legacy_source = "license_center"
            current.legacy_id = machine_key
            self._bind_device_in_session(
                session,
                user_id=int(current.id),
                machine_code=clean_machine,
                is_primary=True,
            )
            self._audit(
                session,
                user_id=current.id,
                action="rebind_primary_device",
                target_type="machine",
                target_id=machine_key[:16],
                request_id=request_id,
                client_ip=client_ip,
            )
            session.flush()
            return current

    @staticmethod
    def _bind_device_in_session(
        session,
        *,
        user_id: int,
        machine_code: str,
        is_primary: bool,
    ) -> None:
        clean_machine = normalize_machine_code(machine_code)
        if not clean_machine:
            raise PlatformUserError("invalid_machine_code", "Machine code is required")
        machine_key = hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()
        binding = session.scalar(
            select(PlatformDeviceBinding).where(
                PlatformDeviceBinding.user_id == int(user_id),
                PlatformDeviceBinding.machine_key == machine_key,
            )
        )
        if is_primary:
            other_primary_bindings = session.scalars(
                select(PlatformDeviceBinding).where(
                    PlatformDeviceBinding.user_id == int(user_id),
                    PlatformDeviceBinding.is_primary.is_(True),
                )
            )
            for other in other_primary_bindings:
                if binding is None or int(other.id) != int(binding.id):
                    other.is_primary = False
        if binding is None:
            binding = PlatformDeviceBinding(
                user_id=int(user_id),
                machine_key=machine_key,
                machine_code=clean_machine,
                is_primary=bool(is_primary),
            )
            session.add(binding)
        elif is_primary:
            binding.is_primary = True
        binding.last_seen_at = utcnow_naive()

    def start_machine_trial(
        self,
        *,
        machine_code: str,
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        """Create or resume the one-time one-day trial for a machine."""
        clean_machine = (machine_code or "").strip()
        if not clean_machine:
            raise PlatformUserError("invalid_machine_code", "Machine code is required")
        machine_key = hashlib.sha256(clean_machine.encode("utf-8")).hexdigest()
        now = utcnow_naive()

        with self.db.transaction(immediate=True) as session:
            trial = session.scalar(
                select(PlatformMachineTrial).where(
                    PlatformMachineTrial.machine_key == machine_key
                )
            )
            if trial is not None:
                if trial.expires_at <= now:
                    raise PlatformUserError(
                        "trial_expired",
                        "One-day trial has expired",
                        status_code=403,
                    )
                user = session.get(PlatformUser, int(trial.user_id))
                if user is None or user.status != "active":
                    raise PlatformUserError(
                        "trial_unavailable",
                        "Trial account is unavailable",
                        status_code=403,
                    )
                user.last_login_at = now
                return user

            licensed_user = session.scalar(
                select(PlatformUser).where(
                    PlatformUser.legacy_source == "license_center",
                    PlatformUser.legacy_id == machine_key,
                )
            )
            if licensed_user is not None and licensed_user.status == "active":
                licensed_user.last_login_at = now
                return licensed_user

            user_count = int(session.scalar(select(func.count(PlatformUser.id))) or 0)
            user = PlatformUser(
                username=f"trial_{machine_key[:16]}",
                password_hash=hash_password(secrets.token_urlsafe(32)),
                role="admin" if user_count == 0 else "viewer",
                status="active",
                display_name="试用用户",
                legacy_source="trial",
                legacy_id=machine_key,
                last_login_at=now,
            )
            session.add(user)
            session.flush()
            session.add(
                PlatformMachineTrial(
                    machine_key=machine_key,
                    user_id=int(user.id),
                    started_at=now,
                    expires_at=now + timedelta(days=1),
                )
            )
            self._audit(
                session,
                user_id=user.id,
                action="start_machine_trial",
                target_type="machine",
                target_id=machine_key[:16],
                request_id=request_id,
                client_ip=client_ip,
            )
            session.flush()
            return user

    def remaining_access_seconds(self, user: PlatformUser) -> Optional[int]:
        """Return remaining access seconds for trial users, or None when unrestricted."""
        if user.legacy_source != "trial":
            return None
        with self.db.session() as session:
            trial = session.scalar(
                select(PlatformMachineTrial).where(
                    PlatformMachineTrial.user_id == int(user.id)
                )
            )
        if trial is None:
            return 0
        return max(0, int((trial.expires_at - utcnow_naive()).total_seconds()))

    def ensure_user_access(self, user: PlatformUser) -> None:
        remaining = self.remaining_access_seconds(user)
        if remaining is not None and remaining <= 0:
            raise PlatformUserError(
                "trial_expired",
                "One-day trial has expired",
                status_code=403,
            )
        try:
            from src.stock_platform.user_data import PlatformUserDatabaseManager

            PlatformUserDatabaseManager.get_instance().ensure_retention(int(user.id))
        except Exception as exc:  # noqa: BLE001 - retention must not block access
            logger.warning(
                "[PlatformUser] personal database retention failed for user %s: %s",
                int(user.id),
                exc,
            )

    def access_info(self, user: PlatformUser) -> dict[str, Any]:
        """Return display-safe entitlement information for one platform user."""
        now = utcnow_naive()
        if user.legacy_source == "trial":
            with self.db.session() as session:
                trial = session.scalar(
                    select(PlatformMachineTrial).where(
                        PlatformMachineTrial.user_id == int(user.id)
                    )
                )
            if trial is None:
                return {"access_type": "none", "label": "未授权"}
            remaining = max(0, int((trial.expires_at - now).total_seconds()))
            return {
                "access_type": "trial",
                "label": "试用版",
                "expires_at": trial.expires_at.isoformat(),
                "remaining_seconds": remaining,
                "is_permanent": False,
                "plan": "Trial",
            }

        if user.legacy_source == "license_center":
            with self.db.session() as session:
                machine_license = session.scalar(
                    select(PlatformMachineLicense).where(
                        PlatformMachineLicense.user_id == int(user.id)
                    )
                )
            if machine_license is None:
                return {
                    "access_type": "licensed",
                    "label": "注册版",
                    "is_permanent": False,
                    "plan": "",
                }
            remaining = None
            if (
                not machine_license.is_permanent
                and machine_license.expires_at is not None
            ):
                remaining = max(
                    0,
                    int((machine_license.expires_at - now).total_seconds()),
                )
            return {
                "access_type": "licensed",
                "label": "注册版",
                "expires_at": (
                    machine_license.expires_at.isoformat()
                    if machine_license.expires_at
                    else None
                ),
                "remaining_seconds": remaining,
                "is_permanent": bool(machine_license.is_permanent),
                "plan": machine_license.plan,
            }

        return {
            "access_type": "licensed" if user.role == "admin" else "none",
            "label": "管理员" if user.role == "admin" else "未授权",
            "is_permanent": True if user.role == "admin" else False,
        }

    def machine_license_info(self, user: PlatformUser) -> dict[str, Any]:
        """Return local machine-license metadata without exposing code material."""
        if user.legacy_source not in {"license_center", "trial"}:
            return {}
        if user.legacy_source == "trial":
            with self.db.session() as session:
                trial = session.scalar(
                    select(PlatformMachineTrial).where(
                        PlatformMachineTrial.user_id == int(user.id)
                    )
                )
            if trial is None:
                return {}
            return {
                "registration_code_status": "trial",
                "registration_code_bound": True,
                "created_at": trial.started_at.isoformat(),
                "updated_at": trial.updated_at.isoformat() if trial.updated_at else None,
            }

        with self.db.session() as session:
            machine_license = session.scalar(
                select(PlatformMachineLicense).where(
                    PlatformMachineLicense.user_id == int(user.id)
                )
            )
        if machine_license is None:
            return {
                "registration_code_status": "not_bound",
                "registration_code_bound": False,
            }
        return {
            "registration_code_status": (
                "bound" if machine_license.registration_code_hash else "not_bound"
            ),
            "registration_code_bound": bool(machine_license.registration_code_hash),
            "created_at": machine_license.created_at.isoformat(),
            "updated_at": machine_license.updated_at.isoformat()
            if machine_license.updated_at
            else None,
        }

    @staticmethod
    def _parse_license_datetime(value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        text = str(value).strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None

    def create_user(
        self,
        *,
        actor: PlatformUser,
        username: str,
        password: str,
        role: str,
        display_name: str = "",
        email: str = "",
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        self._require_min_role(actor, "admin")
        role = self._validate_role(role)
        clean_username = self._normalize_username(username)
        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(PlatformUser).where(PlatformUser.username == clean_username)
            )
            if existing is not None:
                raise PlatformUserError(
                    "username_exists",
                    "Username already exists",
                    status_code=409,
                )
            user = PlatformUser(
                username=clean_username,
                password_hash=hash_password(password),
                role=role,
                status="active",
                display_name=(display_name or clean_username).strip()[:128],
                email=(email or "").strip()[:255],
                must_change_password=True,
            )
            session.add(user)
            session.flush()
            self._audit(
                session,
                user_id=actor.id,
                action="create_user",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
                details={"username": clean_username, "role": role},
            )
            session.flush()
            return user

    def list_users(self, *, actor: PlatformUser) -> list[PlatformUser]:
        self._require_min_role(actor, "manager")
        with self.db.session() as session:
            return list(
                session.scalars(select(PlatformUser).order_by(PlatformUser.id.asc())).all()
            )

    def list_users_for_admin_bridge(
        self,
        *,
        query: str = "",
        include_trials: bool = False,
        limit: int = 500,
    ) -> list[PlatformUser]:
        """List member accounts for trusted registration-machine integrations."""
        clean_query = (query or "").strip()
        clean_limit = max(1, min(int(limit), 2000))
        with self.db.session() as session:
            statement = select(PlatformUser)
            if not include_trials:
                statement = statement.where(PlatformUser.legacy_source != "trial")
            if clean_query:
                pattern = f"%{clean_query}%"
                statement = statement.where(
                    or_(
                        PlatformUser.username.ilike(pattern),
                        PlatformUser.display_name.ilike(pattern),
                        PlatformUser.email.ilike(pattern),
                    )
                )
            statement = statement.order_by(PlatformUser.id.asc()).limit(clean_limit)
            return list(session.scalars(statement).all())

    def reset_password_for_admin_bridge(
        self,
        *,
        user_id: int,
        new_password: str,
        request_id: str = "",
        client_ip: str = "",
    ) -> None:
        """Reset one member password using the registration-machine service identity."""
        with self.db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None:
                raise PlatformUserError("user_not_found", "User not found", status_code=404)
            user.password_hash = hash_password(new_password)
            user.token_version = int(user.token_version or 1) + 1
            user.must_change_password = True
            self._audit(
                session,
                user_id=None,
                action="admin_bridge_reset_password",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
                details={
                    "source": "registration_machine",
                    "username": user.username,
                },
            )

    def get_user(self, user_id: int) -> Optional[PlatformUser]:
        with self.db.session() as session:
            return session.get(PlatformUser, int(user_id))

    def update_user(
        self,
        *,
        actor: PlatformUser,
        user_id: int,
        role: Optional[str] = None,
        status: Optional[str] = None,
        display_name: Optional[str] = None,
        email: Optional[str] = None,
        request_id: str = "",
        client_ip: str = "",
    ) -> PlatformUser:
        self._require_min_role(actor, "admin")
        if int(actor.id) == int(user_id) and status is not None and status != "active":
            raise PlatformUserError(
                "cannot_disable_self",
                "The current administrator cannot disable itself",
            )
        with self.db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None:
                raise PlatformUserError("user_not_found", "User not found", status_code=404)
            if role is not None:
                user.role = self._validate_role(role)
            if status is not None:
                if status not in PLATFORM_USER_STATUSES:
                    raise PlatformUserError("invalid_status", "Invalid user status")
                user.status = status
            if display_name is not None:
                user.display_name = display_name.strip()[:128]
            if email is not None:
                user.email = email.strip()[:255]
            user.token_version = int(user.token_version or 1) + 1
            self._audit(
                session,
                user_id=actor.id,
                action="update_user",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
                details={"role": user.role, "status": user.status},
            )
            session.flush()
            return user

    def reset_password(
        self,
        *,
        actor: PlatformUser,
        user_id: int,
        new_password: str,
        request_id: str = "",
        client_ip: str = "",
    ) -> None:
        self._require_min_role(actor, "admin")
        with self.db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None:
                raise PlatformUserError("user_not_found", "User not found", status_code=404)
            user.password_hash = hash_password(new_password)
            user.token_version = int(user.token_version or 1) + 1
            user.must_change_password = True
            self._audit(
                session,
                user_id=actor.id,
                action="reset_password",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
            )

    def change_password(
        self,
        *,
        user_id: int,
        current_password: str,
        new_password: str,
        request_id: str = "",
        client_ip: str = "",
    ) -> None:
        with self.db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None or user.status != "active":
                raise PlatformUserError(
                    "user_not_found",
                    "User not found",
                    status_code=404,
                )
            if not verify_password(current_password, user.password_hash):
                raise PlatformUserError(
                    "invalid_current_password",
                    "Current password is incorrect",
                    status_code=401,
                )
            user.password_hash = hash_password(new_password)
            user.token_version = int(user.token_version or 1) + 1
            user.must_change_password = False
            self._audit(
                session,
                user_id=user.id,
                action="change_password",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
            )

    def invalidate_sessions(
        self,
        *,
        user_id: int,
        request_id: str = "",
        client_ip: str = "",
    ) -> int:
        """Invalidate every outstanding session for one account."""
        with self.db.transaction(immediate=True) as session:
            user = session.get(PlatformUser, int(user_id))
            if user is None:
                return 0
            version = self._rotate_session_version(session, user)
            self._audit(
                session,
                user_id=user.id,
                action="logout_all_sessions",
                target_type="user",
                target_id=str(user.id),
                request_id=request_id,
                client_ip=client_ip,
            )
            return version

    @staticmethod
    def _rotate_session_version(
        session,
        user: PlatformUser,
    ) -> int:
        """Atomically rotate a user's session generation.

        A plain Python increment can lose updates when two login requests race.
        The SQL expression makes the database perform the increment atomically.
        """
        session.execute(
            update(PlatformUser)
            .where(PlatformUser.id == int(user.id))
            .values(token_version=PlatformUser.token_version + 1)
            .execution_options(synchronize_session=False)
        )
        session.flush()
        session.refresh(user)
        return int(user.token_version or 1)

    def audit(
        self,
        *,
        user_id: Optional[int],
        action: str,
        target_type: str = "",
        target_id: str = "",
        request_id: str = "",
        client_ip: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        with self.db.transaction(immediate=True) as session:
            self._audit(
                session,
                user_id=user_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request_id=request_id,
                client_ip=client_ip,
                details=details,
            )

    @staticmethod
    def _normalize_username(username: str) -> str:
        clean = (username or "").strip().lower()
        if len(clean) < 3 or len(clean) > 64:
            raise PlatformUserError(
                "invalid_username",
                "Username must contain 3 to 64 characters",
            )
        if any(char.isspace() for char in clean):
            raise PlatformUserError("invalid_username", "Username cannot contain spaces")
        return clean

    @staticmethod
    def _validate_role(role: str) -> str:
        clean = (role or "").strip().lower()
        if clean not in PLATFORM_ROLES:
            raise PlatformUserError("invalid_role", "Invalid platform role")
        return clean

    @staticmethod
    def _require_min_role(user: PlatformUser, role: str) -> None:
        if ROLE_RANK.get(user.role, 0) < ROLE_RANK[role]:
            raise PlatformUserError(
                "forbidden",
                "Insufficient permissions",
                status_code=403,
            )

    @staticmethod
    def _rate_limit_identifier(username: str, client_ip: str) -> str:
        return f"{client_ip or 'unknown'}:{username}"

    @staticmethod
    def _record_failure(
        session,
        identifier: str,
        now: datetime,
    ) -> None:
        attempt = session.scalar(
            select(PlatformLoginAttempt).where(
                PlatformLoginAttempt.identifier == identifier
            )
        )
        if attempt is None:
            session.add(
                PlatformLoginAttempt(
                    identifier=identifier,
                    failure_count=1,
                    first_failed_at=now,
                    last_failed_at=now,
                )
            )
            return
        if (
            attempt.first_failed_at is None
            or now - attempt.first_failed_at > timedelta(seconds=LOGIN_WINDOW_SECONDS)
        ):
            attempt.failure_count = 1
            attempt.first_failed_at = now
        else:
            attempt.failure_count = int(attempt.failure_count or 0) + 1
        attempt.last_failed_at = now
        if attempt.failure_count >= LOGIN_MAX_FAILURES:
            attempt.locked_until = now + timedelta(seconds=LOGIN_LOCK_SECONDS)

    @staticmethod
    def _audit(
        session,
        *,
        user_id: Optional[int],
        action: str,
        target_type: str = "",
        target_id: str = "",
        request_id: str = "",
        client_ip: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        session.add(
            PlatformAuditLog(
                user_id=int(user_id) if user_id else None,
                action=action,
                target_type=target_type,
                target_id=target_id,
                request_id=request_id,
                client_ip=client_ip,
                details_json=json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
                created_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
        )
