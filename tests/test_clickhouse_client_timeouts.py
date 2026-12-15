# -*- coding: utf-8 -*-
"""ClickHouse 连接超时与离线测试隔离回归。

历史缺陷：客户端 get_client 未设连接超时，配合测试把 host 指向 127.0.0.1:1
的「快速失败」假设，在 Windows 上导致连接停在 SynSent，全量 pytest 挂死。
"""

from __future__ import annotations

import src.clickhouse_client as ch_client


class _FakeClient:
    def command(self, sql):  # noqa: ARG002 - 仅验证连接参数
        return None

    def close(self):
        return None


def test_get_client_receives_explicit_timeouts(monkeypatch) -> None:
    calls: list[dict] = []

    class _FakeClickHouseConnect:
        @staticmethod
        def get_client(**kwargs):
            calls.append(kwargs)
            return _FakeClient()

    monkeypatch.setenv("CLICKHOUSE_ENABLED", "true")
    monkeypatch.setenv("CLICKHOUSE_CONNECT_TIMEOUT", "3")
    monkeypatch.setenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", "17")
    monkeypatch.setattr(ch_client, "_import_clickhouse_connect", lambda: _FakeClickHouseConnect)

    # 绕过单例构造，避免污染其他测试的共享连接状态。
    manager = object.__new__(ch_client.ClickHouseManager)
    manager._client = None
    manager._init_connection()

    assert len(calls) == 2, "应分别建立无库连接与业务库连接"
    for kwargs in calls:
        assert kwargs["connect_timeout"] == 3
        assert kwargs["send_receive_timeout"] == 17
    assert calls[-1]["database"] == "quant_db"


def test_default_timeouts_are_finite(monkeypatch) -> None:
    """未配置环境变量时也必须有有限超时，防止不可达主机永久阻塞。"""
    calls: list[dict] = []

    class _FakeClickHouseConnect:
        @staticmethod
        def get_client(**kwargs):
            calls.append(kwargs)
            return _FakeClient()

    monkeypatch.setenv("CLICKHOUSE_ENABLED", "true")
    monkeypatch.delenv("CLICKHOUSE_CONNECT_TIMEOUT", raising=False)
    monkeypatch.delenv("CLICKHOUSE_SEND_RECEIVE_TIMEOUT", raising=False)
    monkeypatch.setattr(ch_client, "_import_clickhouse_connect", lambda: _FakeClickHouseConnect)

    manager = object.__new__(ch_client.ClickHouseManager)
    manager._client = None
    manager._init_connection()

    assert calls
    assert all(kwargs["connect_timeout"] > 0 for kwargs in calls)
    assert all(kwargs["send_receive_timeout"] > 0 for kwargs in calls)


def test_pytest_environment_disables_clickhouse() -> None:
    """autouse fixture 必须彻底关闭 ClickHouse，而非依赖端口快速失败。"""
    assert ch_client.is_clickhouse_enabled() is False
