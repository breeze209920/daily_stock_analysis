# -*- coding: utf-8 -*-
"""P0-1：平台心跳不阻塞请求路径 + 离线模式跳过授权外呼。"""

import asyncio
from types import SimpleNamespace

import api.v1.endpoints.platform_auth as platform_auth


def test_heartbeat_endpoint_schedules_report_without_awaiting(monkeypatch):
    user = SimpleNamespace(id=7, token_version=1, username="u", display_name="U")
    monkeypatch.setattr(
        platform_auth, "_current_user", lambda request, force_guard=False: user
    )
    monkeypatch.setattr(platform_auth, "_current_session_id", lambda request: "sess-1")
    monkeypatch.setattr(platform_auth, "_request_machine_code", lambda request: "MC-1")

    touched = {"n": 0}

    def _touch(self, **kwargs):
        touched["n"] += 1

    monkeypatch.setattr(platform_auth.PlatformSessionService, "touch", _touch)

    scheduled = []

    def _schedule(coro):
        scheduled.append(coro)

    monkeypatch.setattr(platform_auth, "_schedule_background", _schedule)

    response = asyncio.run(platform_auth.platform_heartbeat(None))
    assert response.status_code == 204
    assert touched["n"] == 1
    assert len(scheduled) == 1
    # 上报被放进后台任务，请求路径没有 await 外呼
    assert scheduled[0].cr_code is platform_auth._report_heartbeat.__code__
    scheduled[0].close()


def test_report_heartbeat_skips_license_but_reports_monitor_in_offline_mode(monkeypatch):
    """授权中心离线时跳过 entitlement 解析，但仍上报本地中控心跳。"""
    monkeypatch.setattr(platform_auth, "license_center_offline", lambda: True)
    monkeypatch.setattr(
        platform_auth,
        "PlatformUserService",
        lambda: SimpleNamespace(access_info=lambda user: {"label": "标准授权"}),
    )
    reported = []

    class _LicenseService:
        def app_code(self):
            return "STOCK"

        async def heartbeat(self, **kwargs):
            reported.append(kwargs)

    monkeypatch.setattr(platform_auth, "LicenseActivationService", _LicenseService)
    async def _allow_report(**kwargs):
        return True

    monkeypatch.setattr(platform_auth, "_should_report_heartbeat", _allow_report)

    user = SimpleNamespace(id=7, username="admin", display_name="admin")
    asyncio.run(platform_auth._report_heartbeat(user, "STOCK-MC-1"))

    assert reported == [
        {
            "machine_code": "STOCK-MC-1",
            "user_name": "admin",
            "status": "标准授权",
            "app_code": "STOCK",
        }
    ]
