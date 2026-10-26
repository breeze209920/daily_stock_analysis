# -*- coding: utf-8 -*-
"""Agent 节点生命周期测试。

线上 2026-10-25 的现象：Redis 里 443 个 key、0 个 ``agent:nodes:*``，
但 50052/50053/50054/50056 都被 dsa-api 进程监听。原因是
``BaseNode.__init__`` 的 ``_running = False`` 只有 ``main()`` 会置 True，
而 API 进程走的是 ``start()`` + ``_start_heartbeat()`` + ``run()``，
于是心跳协程刚进入 ``while self._running`` 就退出、节点永远不注册到 Redis。

这里固定契约：``start()`` 负责把节点标记为运行态，子类必须 ``super().start()``。
"""

import asyncio
import contextlib

from src.agent_core.base import node as node_module
from src.agent_core.base.node import BaseNode
from src.agent_core.protocols import NodeType


class _FakeRedis:
    """最小 Redis 替身：只记录心跳注册。"""

    is_initialized = True

    def __init__(self):
        self.registered = []
        self.unregistered = []

    async def register_node(self, node_id, node_info, ttl):
        self.registered.append((node_id, node_info, ttl))

    async def unregister_node(self, node_id):
        self.unregistered.append(node_id)
        return True


class _FakeNode(BaseNode):
    node_type = NodeType.LISTENER

    async def start(self) -> None:
        await super().start()

    async def stop(self) -> None:
        return None

    async def run(self) -> None:
        return None


def test_start_marks_node_running_without_main():
    node = _FakeNode(node_id="listener-test")

    assert node._running is False
    assert node._get_status() == "offline"

    asyncio.run(node.start())

    assert node._running is True
    assert node._get_status() == "online"
    assert node._start_time is not None


def test_heartbeat_registers_node_after_start(monkeypatch):
    fake_redis = _FakeRedis()
    monkeypatch.setattr(node_module, "redis_manager", fake_redis)

    node = _FakeNode(node_id="listener-test")
    node.HEARTBEAT_INTERVAL = 0.01

    async def _scenario():
        await node.start()
        task = asyncio.create_task(node._start_heartbeat())
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(_scenario())

    assert fake_redis.registered, "心跳没有写入 Redis"
    node_id, node_info, ttl = fake_redis.registered[0]
    assert node_id == "listener-test"
    assert node_info["status"] == "online"
    assert ttl == BaseNode.HEARTBEAT_TTL


def test_heartbeat_stays_silent_when_start_not_called(monkeypatch):
    """未调用 start() 时心跳不应注册 —— 这正是线上 0 个节点 key 的原因。"""
    fake_redis = _FakeRedis()
    monkeypatch.setattr(node_module, "redis_manager", fake_redis)

    node = _FakeNode(node_id="listener-test")

    asyncio.run(node._start_heartbeat())

    assert fake_redis.registered == []
