"""User-scoped adapter for the existing system configuration API."""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from src.services.system_config_service import (
    ConfigConflictError,
    ConfigValidationError,
    SystemConfigService,
)
from src.stock_platform.user_settings import (
    PlatformUserSettingsError,
    PlatformUserSettingsService,
)


class _PlatformUserConfigManager:
    """Minimal ConfigManager-compatible read view over one user's settings."""

    def __init__(self, service: "PlatformUserSystemConfigService"):
        self._service = service

    def read_config_map(self) -> Dict[str, str]:
        return self._service._effective_user_config_map()

    def get_config_version(self) -> str:
        return self._service.settings.get_settings(self._service.user_id)["config_version"]

    def get_updated_at(self) -> Optional[str]:
        return None


class PlatformUserSystemConfigService:
    """Expose the global settings contract while persisting only user data."""

    def __init__(self, user_id: int):
        self.user_id = int(user_id)
        self.settings = PlatformUserSettingsService()
        self._manager = _PlatformUserConfigManager(self)
        self._service = SystemConfigService(manager=self._manager)
        self._schema_service = SystemConfigService()

    def _effective_user_config_map(self) -> Dict[str, str]:
        values = PlatformUserSettingsService._isolation_overrides()
        values.update(self.settings.get_decrypted_settings(self.user_id))
        return values

    def _is_user_key(
        self,
        key: str,
        *,
        existing: Optional[Dict[str, str]] = None,
        channel_names: Optional[set[str]] = None,
    ) -> bool:
        normalized = str(key or "").strip().upper()
        if not normalized:
            return False
        if channel_names is None:
            existing = existing or self.settings.get_decrypted_settings(self.user_id)
            channel_names = PlatformUserSettingsService._llm_channel_names(
                existing.get("LLM_CHANNELS", "")
            )
        return self.settings._is_allowed_key(normalized, channel_names)

    def _invalid_key_issue(self, key: str) -> Dict[str, Any]:
        return {
            "key": key,
            "code": "not_user_editable",
            "message": f"Setting is not available to this user: {key}",
            "severity": "error",
            "expected": "user-editable settings key",
            "actual": key,
        }

    def get_schema(self) -> Dict[str, Any]:
        return self._schema_service.get_schema()

    def get_config(
        self,
        include_schema: bool = True,
        mask_token: str = "******",
    ) -> Dict[str, Any]:
        payload = self._service.get_config(
            include_schema=include_schema,
            mask_token=mask_token,
        )
        stored_settings = self.settings.get_settings(
            self.user_id,
            mask_token=mask_token,
        )
        existing = self.settings.get_decrypted_settings(self.user_id)
        channel_names = PlatformUserSettingsService._llm_channel_names(
            existing.get("LLM_CHANNELS", "")
        )
        masked = {
            item["key"].upper(): bool(item.get("is_masked"))
            for item in stored_settings["items"]
        }
        payload["items"] = [
            item
            for item in payload["items"]
            if self._is_user_key(
                item["key"],
                existing=existing,
                channel_names=channel_names,
            )
        ]
        for item in payload["items"]:
            key = item["key"].upper()
            if masked.get(key):
                item["value"] = mask_token
                item["raw_value_exists"] = True
                item["is_masked"] = True
        payload["config_version"] = stored_settings["config_version"]
        payload["mask_token"] = mask_token
        payload["updated_at"] = None
        return payload

    def validate(
        self,
        items: Sequence[Dict[str, str]],
        mask_token: str = "******",
    ) -> Dict[str, Any]:
        issues = self._service.validate(items=items, mask_token=mask_token)["issues"]
        existing = self.settings.get_decrypted_settings(self.user_id)
        # 与 PlatformUserSettingsService.update_settings 保持一致：先把本次提交合并进现有
        # 配置，再据此判定渠道键归属。否则用户首次保存渠道配置时，会因已保存的
        # LLM_CHANNELS 为空而把所有 LLM_<CHANNEL>_* 误判为不可编辑。
        effective = dict(existing)
        for item in items:
            key = str(item.get("key") or "").strip().upper()
            if not key:
                continue
            value = str(item.get("value") or "")
            if value == mask_token and key in existing:
                continue
            effective[key] = value
        channel_names = PlatformUserSettingsService._llm_channel_names(
            effective.get("LLM_CHANNELS", "")
        )
        for item in items:
            key = str(item.get("key") or "").strip().upper()
            if key and not self._is_user_key(
                key,
                existing=effective,
                channel_names=channel_names,
            ):
                issues.append(self._invalid_key_issue(key))
        return {
            "valid": not any(issue["severity"] == "error" for issue in issues),
            "issues": issues,
        }

    def update(
        self,
        config_version: str,
        items: Sequence[Dict[str, str]],
        mask_token: str = "******",
        reload_now: bool = True,
    ) -> Dict[str, Any]:
        del reload_now
        current_version = self.settings.get_settings(self.user_id)["config_version"]
        if config_version != current_version:
            raise ConfigConflictError(current_version=current_version)

        validation = self.validate(items=items, mask_token=mask_token)
        errors = [issue for issue in validation["issues"] if issue["severity"] == "error"]
        if errors:
            raise ConfigValidationError(issues=errors)

        existing = self.settings.get_decrypted_settings(self.user_id)
        skipped_masked = sum(
            1
            for item in items
            if str(item.get("value") or "") == mask_token
            and str(item.get("key") or "").strip().upper() in existing
        )
        updated_keys = [
            str(item.get("key") or "").strip().upper()
            for item in items
            if str(item.get("value") or "") != mask_token
            or str(item.get("key") or "").strip().upper() not in existing
        ]
        try:
            updated = self.settings.update_settings(
                self.user_id,
                items=items,
                mask_token=mask_token,
                expected_version=config_version,
            )
        except PlatformUserSettingsError as exc:
            message = str(exc)
            if "version conflict" in message.lower():
                raise ConfigConflictError(
                    current_version=self.settings.get_settings(self.user_id)["config_version"]
                ) from exc
            raise ConfigValidationError(
                issues=[
                    {
                        "key": "",
                        "code": "invalid_user_settings",
                        "message": message,
                        "severity": "error",
                        "expected": "valid user-editable settings",
                        "actual": message,
                    }
                ]
            ) from exc

        warnings = [
            str(issue.get("message") or "")
            for issue in validation["issues"]
            if issue["severity"] == "warning" and issue.get("message")
        ]
        return {
            "success": True,
            "config_version": updated["config_version"],
            "applied_count": len(updated_keys),
            "skipped_masked_count": skipped_masked,
            "reload_triggered": False,
            "updated_keys": updated_keys,
            "warnings": warnings,
        }

    def get_setup_status(self) -> Dict[str, Any]:
        return self._service.get_setup_status()

    def get_generation_backend_status(self) -> Dict[str, Any]:
        return self._service.get_generation_backend_status()

    def preview_generation_backend_status(
        self,
        *,
        items: Sequence[Dict[str, str]],
        mask_token: str = "******",
    ) -> Dict[str, Any]:
        return self._service.preview_generation_backend_status(
            items=items,
            mask_token=mask_token,
        )

    def test_generation_backend(self, **kwargs) -> Dict[str, Any]:
        return self._service.test_generation_backend(**kwargs)

    def test_llm_channel(self, **kwargs) -> Dict[str, Any]:
        return self._service.test_llm_channel(**kwargs)

    def test_notification_channel(self, **kwargs) -> Dict[str, Any]:
        return self._service.test_notification_channel(**kwargs)

    def discover_llm_channel_models(self, **kwargs) -> Dict[str, Any]:
        return self._service.discover_llm_channel_models(**kwargs)

    def export_env(self) -> Dict[str, Any]:
        values = self._effective_user_config_map()
        content = "\n".join(
            f"{key}={str(value).replace(chr(10), '')}"
            for key, value in sorted(values.items())
        )
        if content:
            content += "\n"
        return {
            "content": content,
            "config_version": self.settings.get_settings(self.user_id)["config_version"],
            "updated_at": None,
        }

    def export_desktop_env(self) -> Dict[str, Any]:
        return self.export_env()

    def import_env(
        self,
        *,
        config_version: str,
        content: str,
        reload_now: bool = True,
    ) -> Dict[str, Any]:
        current_version = self.settings.get_settings(self.user_id)["config_version"]
        if config_version != current_version:
            raise ConfigConflictError(current_version=current_version)
        updates = self._schema_service._parse_imported_env_content(content)
        return self.update(
            config_version=config_version,
            items=updates,
            mask_token="__DSA_IMPORT_LITERAL_MASK__",
            reload_now=reload_now,
        )

    def import_desktop_env(self, **kwargs) -> Dict[str, Any]:
        return self.import_env(**kwargs)
