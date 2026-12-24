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


def test_report_heartbeat_skips_remote_call_in_offline_mode(monkeypatch):
    monkeypatch.setattr(platform_auth, "license_center_offline", lambda: True)

    def _should_not_call(*args, **kwargs):
        raise AssertionError("离线模式不应调用任何授权/上报逻辑")

    monkeypatch.setattr(platform_auth, "PlatformUserService", _should_not_call)
    monkeypatch.setattr(platform_auth, "LicenseActivationService", _should_not_call)
    monkeypatch.setattr(platform_auth, "_should_report_heartbeat", _should_not_call)

    asyncio.run(platform_auth._report_heartbeat(SimpleNamespace(id=7), "MC-1"))
