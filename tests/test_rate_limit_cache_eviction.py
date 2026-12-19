# -*- coding: utf-8 -*-
"""回归测试：鉴权限流与心跳节流的进程内字典必须回收过期条目。

对标成熟限流器（limits / fastapi-limiter 均带 TTL 自动过期）：本系统原先
`_attempts` 与 `_HEARTBEAT_LAST_SENT` 只写不清理——
  · `_attempts` 的 key 是 IP（外部可控），探测过登录接口的 IP 永久残留；
  · `_HEARTBEAT_LAST_SENT` 按 (user, machine, app) 累积，换设备/重装永不回收。
修复为惰性全局清扫：写入时距上次清扫超过阈值则批量淘汰过期条目。
"""
import asyncio
from unittest.mock import patch

import api.v1.endpoints.platform_auth as pa


class _FakeRequest:
    """最小 Request 替身：只提供 _client_ip 需要的字段。"""

    def __init__(self, ip: str) -> None:
        self.headers = {}
        self.client = type("Client", (), {"host": ip})()
        self.cookies = {}


def _reset():
    pa._attempts.clear()
    pa._HEARTBEAT_LAST_SENT.clear()
    pa._LAST_ATTEMPT_SWEEP = 0.0
    pa._LAST_HEARTBEAT_SWEEP = 0.0


def test_attempts_evicts_expired_ips_on_sweep():
    """过期 IP 条目在后续写入时被批量清除，活跃 IP 保留。"""
    _reset()
    with patch.object(pa.time, "monotonic", side_effect=[1000.0, 1000.0, 1400.0, 1400.0]):
        pa._enforce_attempt_limit(_FakeRequest("10.0.0.1"))
        pa._enforce_attempt_limit(_FakeRequest("10.0.0.2"))
        assert len(pa._attempts) == 2
        # 1400s：距上次清扫 400s > 阈值 300s → 淘汰已过 60s 窗口的两条
        pa._enforce_attempt_limit(_FakeRequest("10.0.0.3"))

    assert "10.0.0.1" not in pa._attempts
    assert "10.0.0.2" not in pa._attempts
    assert "10.0.0.3" in pa._attempts
    _reset()


def test_heartbeat_last_sent_evicts_expired_devices_on_sweep():
    """过期 (user, machine, app) 条目在后续写入时被批量清除。"""
    _reset()

    async def run():
        # 用真实 async 函数写入三个键（ts=1000），再 patch 时间推进触发清扫
        with patch.object(pa.time, "monotonic", side_effect=[1000.0, 1000.0, 1000.0]):
            await pa._should_report_heartbeat(user_id=1, machine_code="dev-a", app_code="app")
            await pa._should_report_heartbeat(user_id=2, machine_code="dev-b", app_code="app")
            await pa._should_report_heartbeat(user_id=3, machine_code="dev-c", app_code="app")
        assert len(pa._HEARTBEAT_LAST_SENT) == 3
        # 距上次清扫 400s > 300s → 淘汰 ts=1000 的三条（心跳间隔 60s 已过）
        with patch.object(pa.time, "monotonic", return_value=1400.0):
            await pa._should_report_heartbeat(user_id=4, machine_code="dev-d", app_code="app")

    asyncio.run(run())
    for key in [(1, "dev-a", "APP"), (2, "dev-b", "APP"), (3, "dev-c", "APP")]:
        assert key not in pa._HEARTBEAT_LAST_SENT, key
    assert (4, "dev-d", "APP") in pa._HEARTBEAT_LAST_SENT
    _reset()
