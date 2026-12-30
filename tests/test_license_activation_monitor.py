from __future__ import annotations

import asyncio

import httpx
import pytest

from src.stock_platform.license_activation import LicenseActivationService


class _Recorder:
    def __init__(self, fail_urls: tuple[str, ...] = ()) -> None:
        self.calls: list[dict] = []
        self.fail_urls = set(fail_urls)

    async def __aenter__(self) -> "_Recorder":
        return self

    async def __aexit__(self, *exc_info) -> bool:
        return False

    async def post(self, url: str, json=None, headers=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        if url in self.fail_urls:
            raise httpx.ConnectError("boom")
        return type("_Response", (), {"status_code": 200})()


def _install(monkeypatch: pytest.MonkeyPatch, recorder: _Recorder) -> None:
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: recorder)


def test_heartbeat_dual_reports_license_and_monitor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local:5041")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_URL", "http://127.0.0.1:8080/")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_KEY", "local-monitor-key")
    recorder = _Recorder()
    _install(monkeypatch, recorder)

    asyncio.run(
        LicenseActivationService().heartbeat(
            machine_code="STOCK-ABC",
            user_name="breeze",
            status="标准授权",
        )
    )

    urls = [call["url"] for call in recorder.calls]
    assert "http://license.local:5041/api/client/heartbeat" in urls
    assert "http://127.0.0.1:8080/api/client/heartbeat" in urls
    monitor = next(call for call in recorder.calls if call["url"].startswith("http://127.0.0.1:8080"))
    assert monitor["headers"] == {"Authorization": "Bearer local-monitor-key"}
    assert monitor["json"]["MachineCode"] == "STOCK-ABC"
    assert monitor["json"]["UserName"] == "breeze"
    assert monitor["json"]["Platform"] == "StockWeb"


def test_heartbeat_reports_monitor_when_license_url_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STOCK_PLATFORM_LICENSE_API_URL", raising=False)
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_URL", "http://127.0.0.1:8080")
    monkeypatch.delenv("STOCK_PLATFORM_MONITOR_API_KEY", raising=False)
    recorder = _Recorder()
    _install(monkeypatch, recorder)

    asyncio.run(LicenseActivationService().heartbeat(machine_code="STOCK-ABC"))

    assert [call["url"] for call in recorder.calls] == ["http://127.0.0.1:8080/api/client/heartbeat"]
    assert recorder.calls[0]["headers"] is None


def test_heartbeat_skips_without_machine_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local:5041")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_URL", "http://127.0.0.1:8080")
    recorder = _Recorder()
    _install(monkeypatch, recorder)

    asyncio.run(LicenseActivationService().heartbeat(machine_code="  "))

    assert recorder.calls == []


def test_heartbeat_monitor_still_reports_when_license_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://license.local:5041")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_URL", "http://127.0.0.1:8080")
    recorder = _Recorder(fail_urls=("http://license.local:5041/api/client/heartbeat",))
    _install(monkeypatch, recorder)

    asyncio.run(LicenseActivationService().heartbeat(machine_code="STOCK-ABC"))

    urls = [call["url"] for call in recorder.calls]
    assert urls == [
        "http://license.local:5041/api/client/heartbeat",
        "http://127.0.0.1:8080/api/client/heartbeat",
    ]


def test_heartbeat_offline_mode_only_reports_monitor(monkeypatch: pytest.MonkeyPatch) -> None:
    """授权中心离线（.env STOCK_PLATFORM_LICENSE_OFFLINE=1）时仍须上报本地中控心跳。"""
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_OFFLINE", "1")
    monkeypatch.setenv("STOCK_PLATFORM_LICENSE_API_URL", "http://127.0.0.1:5041")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_URL", "http://127.0.0.1:8080")
    monkeypatch.setenv("STOCK_PLATFORM_MONITOR_API_KEY", "default123456")
    recorder = _Recorder()
    _install(monkeypatch, recorder)

    asyncio.run(
        LicenseActivationService().heartbeat(
            machine_code="STOCK-E60C72",
            user_name="admin",
            status="标准授权",
        )
    )

    assert [call["url"] for call in recorder.calls] == [
        "http://127.0.0.1:8080/api/client/heartbeat"
    ]
    assert recorder.calls[0]["headers"] == {"Authorization": "Bearer default123456"}
    assert recorder.calls[0]["json"]["UserName"] == "admin"
