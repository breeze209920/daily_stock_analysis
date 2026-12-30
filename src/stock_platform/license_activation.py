"""Client for validating machine-bound registration codes."""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Dict, Optional

import httpx


class LicenseActivationError(ValueError):
    """Raised when the license center rejects or cannot process activation."""


def _field(payload: Dict[str, Any], *names: str) -> Any:
    lowered = {str(key).lower(): value for key, value in payload.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def license_center_offline() -> bool:
    """授权中心离线模式（仅跳过对授权中心 5041 的外呼，不屏蔽本地中控心跳）。

    与 ``license_guard._offline_mode`` 保持同一口径：只有显式设置
    ``STOCK_PLATFORM_LICENSE_OFFLINE`` 才视为授权中心离线。
    注意：该开关只应屏蔽不可达的授权中心（5041），不能屏蔽已配置的
    ``STOCK_PLATFORM_MONITOR_API_URL``（本机中控 8080），否则中控面板会判定
    股票系统心跳中断、会员全部离线。
    """
    return (os.getenv("STOCK_PLATFORM_LICENSE_OFFLINE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


class LicenseActivationService:
    _legacy_migration_lock = threading.Lock()
    _legacy_migration_attempts: Dict[str, float] = {}
    _legacy_migration_retry_seconds = 600.0

    @staticmethod
    def _base_url() -> str:
        return (os.getenv("STOCK_PLATFORM_LICENSE_API_URL") or "").strip().rstrip("/")

    @staticmethod
    def app_code() -> str:
        return (os.getenv("STOCK_PLATFORM_LICENSE_APP_CODE") or "STOCK").strip().upper() or "STOCK"

    @classmethod
    def is_configured(cls) -> bool:
        return bool(cls._base_url())

    async def activate(
        self,
        *,
        machine_code: str,
        registration_code: str,
    ) -> Dict[str, Any]:
        base_url = self._base_url()
        if not base_url:
            raise LicenseActivationError("License activation service is not configured")
        if not machine_code.strip():
            raise LicenseActivationError("Machine code is required")
        if not registration_code.strip():
            raise LicenseActivationError("Registration code is required")

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(
                    f"{base_url}/api/license/activate",
                    json={
                        "MachineCode": machine_code.strip(),
                        "RegCode": registration_code.strip(),
                        "AppCode": self.app_code(),
                        "Platform": "StockWeb",
                        "Version": os.getenv("STOCK_PLATFORM_CLIENT_VERSION", "1.0.0"),
                    },
                )
        except httpx.HTTPError as exc:
            raise LicenseActivationError(
                "License activation service is unavailable"
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise LicenseActivationError(
                f"License activation returned HTTP {response.status_code}"
            ) from exc

        success = _field(payload, "Success", "success")
        if response.status_code >= 400 or success is False:
            message = _field(payload, "Message", "message") or "Registration code rejected"
            clean_message = re.sub(r"\s*\(Debug:[^)]*\)", "", str(message)).strip()
            raise LicenseActivationError(clean_message or "Registration code rejected")

        return payload

    @staticmethod
    def _monitor_url() -> str:
        return (os.getenv("STOCK_PLATFORM_MONITOR_API_URL") or "").strip().rstrip("/")

    @staticmethod
    def _monitor_api_key() -> str:
        return (os.getenv("STOCK_PLATFORM_MONITOR_API_KEY") or "").strip()

    async def heartbeat(
        self,
        *,
        machine_code: str,
        user_name: str = "",
        status: str = "",
        app_code: Optional[str] = None,
    ) -> None:
        machine = machine_code.strip()
        if not machine:
            return
        # 授权中心离线时仅跳过 5041 外呼；本地中控监控心跳（8080）仍须正常上报。
        license_url = "" if license_center_offline() else self._base_url()
        monitor_url = self._monitor_url()
        if not license_url and not monitor_url:
            return
        resolved_app_code = (app_code or self.app_code()).strip().upper()
        payload = {
            "MachineCode": machine,
            "AppCode": resolved_app_code,
            "Platform": "StockWeb",
            "Version": os.getenv("STOCK_PLATFORM_CLIENT_VERSION", "1.0.0"),
            "UserName": user_name,
            "Status": status,
        }
        targets: Dict[str, Dict[str, str]] = {}
        if license_url:
            targets[f"{license_url}/api/client/heartbeat"] = {}
        if monitor_url:
            monitor_headers: Dict[str, str] = {}
            api_key = self._monitor_api_key()
            if api_key:
                monitor_headers["Authorization"] = f"Bearer {api_key}"
            targets[f"{monitor_url}/api/client/heartbeat"] = monitor_headers
        # 连接超时单独收紧到 2s：授权中心不可达时不应把调用方拖住 5s。
        async with httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=2.0)) as client:
            for url, headers in targets.items():
                try:
                    await client.post(url, json=payload, headers=headers or None)
                except httpx.HTTPError:
                    continue

    def status(
        self,
        *,
        machine_code: str,
        app_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        base_url = self._base_url()
        if not base_url or not machine_code.strip():
            raise LicenseActivationError("License activation service is not configured")
        resolved_app_code = (app_code or self.app_code()).strip().upper()
        payload = self._fetch_status_payload(
            base_url=base_url,
            machine_code=machine_code.strip(),
            app_code=resolved_app_code,
        )
        if not self._should_try_legacy_app(
            payload=payload,
            machine_code=machine_code.strip(),
            app_code=resolved_app_code,
        ):
            return payload

        try:
            legacy_payload = self._fetch_status_payload(
                base_url=base_url,
                machine_code=machine_code.strip(),
                app_code="JYAI",
            )
        except LicenseActivationError:
            return payload
        if not self._is_registered(legacy_payload) or bool(
            _field(legacy_payload, "revoked", False)
        ):
            return payload
        if self._license_rank(legacy_payload) <= self._license_rank(payload):
            return payload

        resolved = dict(legacy_payload)
        resolved["legacyAppCode"] = "JYAI"
        resolved["requestedAppCode"] = resolved_app_code
        self._maybe_migrate_legacy_app_code(
            machine_code=machine_code.strip(),
            payload=resolved,
        )
        return resolved

    @staticmethod
    def _fetch_status_payload(
        *,
        base_url: str,
        machine_code: str,
        app_code: str,
    ) -> Dict[str, Any]:
        try:
            with httpx.Client(timeout=4.0) as client:
                response = client.get(
                    f"{base_url}/api/client/license-status",
                    params={
                        "machineCode": machine_code,
                        "appCode": app_code,
                    },
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LicenseActivationError(
                "License status service is unavailable"
            ) from exc
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _is_registered(payload: Dict[str, Any]) -> bool:
        return bool(_field(payload, "registered", False)) and not bool(
            _field(payload, "notFound", False)
        )

    @classmethod
    def _should_try_legacy_app(
        cls,
        *,
        payload: Dict[str, Any],
        machine_code: str,
        app_code: str,
    ) -> bool:
        if app_code == "JYAI" or not machine_code.upper().startswith("STOCK-"):
            return False
        if not cls._is_registered(payload):
            return True
        if bool(_field(payload, "revoked", False)):
            return False
        if bool(_field(payload, "isPermanent", False)):
            return False

        license_type = str(_field(payload, "licenseType", "") or "").strip().lower()
        if license_type in {"trial", "试用", "试用版"}:
            return True

        try:
            days_remaining = int(_field(payload, "daysRemaining", 0) or 0)
        except (TypeError, ValueError):
            days_remaining = 0
        return days_remaining < 0

    @staticmethod
    def _license_rank(payload: Dict[str, Any]) -> tuple[int, int, int]:
        """Rank usable records so a stale Trial cannot shadow a stronger license."""
        if not LicenseActivationService._is_registered(payload):
            return (-1, -1, -1)
        if bool(_field(payload, "revoked", False)):
            return (-1, -1, -1)

        permanent = 1 if bool(_field(payload, "isPermanent", False)) else 0
        license_type = str(_field(payload, "licenseType", "") or "").strip().lower()
        trial = 1 if license_type in {"trial", "试用", "试用版"} else 0
        try:
            days_remaining = int(_field(payload, "daysRemaining", 0) or 0)
        except (TypeError, ValueError):
            days_remaining = 0
        return (permanent, 0 if trial else 1, days_remaining)

    def migrate_legacy_app_code(
        self,
        *,
        machine_code: str,
        payload: Dict[str, Any],
    ) -> bool:
        """Re-register a valid legacy JYAI machine under the STOCK app code."""
        base_url = self._base_url()
        if not base_url or not machine_code.strip():
            return False
        try:
            with httpx.Client(timeout=6.0) as client:
                response = client.post(
                    f"{base_url}/api/license/unblock-or-extend",
                    json={
                        "MachineCode": machine_code.strip(),
                        "AppCode": self.app_code(),
                        "IsPermanent": bool(
                            _field(payload, "IsPermanent", "isPermanent") or False
                        ),
                        "ExpirationDate": _field(
                            payload,
                            "ExpirationDate",
                            "expirationDate",
                            "ExpiryDate",
                            "expiryDate",
                        ),
                        "UserName": _field(payload, "UserName", "userName") or "",
                        "Type": _field(payload, "LicenseType", "licenseType") or "",
                    },
                )
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict):
                    raise ValueError("Unexpected license service response")
        except (httpx.HTTPError, ValueError):
            return False
        return bool(_field(result, "Success", "success"))

    def bind_machine(
        self,
        *,
        machine_code: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Clone the account entitlement onto another machine under the stock app code."""
        base_url = self._base_url()
        if not base_url or not machine_code.strip():
            raise LicenseActivationError("License activation service is not configured")
        try:
            with httpx.Client(timeout=10.0) as client:
                response = client.post(
                    f"{base_url}/api/license/unblock-or-extend",
                    json={
                        "MachineCode": machine_code.strip(),
                        "AppCode": self.app_code(),
                        "IsPermanent": bool(
                            _field(payload, "IsPermanent", "isPermanent") or False
                        ),
                        "ExpirationDate": _field(
                            payload,
                            "ExpirationDate",
                            "expirationDate",
                            "ExpiryDate",
                            "expiryDate",
                        ),
                        "UserName": _field(payload, "UserName", "userName") or "",
                        "Type": _field(payload, "LicenseType", "licenseType") or "",
                    },
                )
                result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LicenseActivationError(
                "Unable to bind this device to the existing license"
            ) from exc
        if response.status_code >= 400 or _field(result, "Success", "success") is False:
            message = _field(result, "Message", "message") or "Device binding failed"
            raise LicenseActivationError(str(message))
        return result

    def _maybe_migrate_legacy_app_code(
        self,
        *,
        machine_code: str,
        payload: Dict[str, Any],
    ) -> None:
        now = time.monotonic()
        machine_key = machine_code.strip().upper()
        with self._legacy_migration_lock:
            last_attempt = self._legacy_migration_attempts.get(machine_key, 0.0)
            if now - last_attempt < self._legacy_migration_retry_seconds:
                return
            self._legacy_migration_attempts[machine_key] = now

        self.migrate_legacy_app_code(
            machine_code=machine_key,
            payload=payload,
        )
