# -*- coding: utf-8 -*-
"""回归测试：SyncEventHub 必须向同一用户的**所有** SSE 连接广播事件。

背景：模块 docstring 与 SSE 端点注释都写明这是"多端实时同步"——A 设备改了
watchlist，B/C 设备的 SSE 连接应立即收到刷新事件。但旧实现是每个 user_id 一个
asyncio.Queue，一条事件只会有一个连接 get 到（竞争消费），其余设备收不到。

本测试锁定"同一用户多连接都能收到同一条事件"的广播契约，以及断连注销不泄漏。
"""
import asyncio

from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub


def test_broadcast_to_all_connections_of_same_user():
    hub = SyncEventHub()

    async def run():
        # 同一用户建立两个独立 SSE 连接（各一个专属队列）
        q_a = hub.create_subscription(1)
        q_b = hub.create_subscription(1)

        hub.publish(1, SyncEvent(domain="watchlist", version="v1"))

        a = await asyncio.wait_for(q_a.get(), timeout=1.0)
        b = await asyncio.wait_for(q_b.get(), timeout=1.0)
        assert a.version == "v1" and b.version == "v1", (
            f"广播失败：conn_a={a.version if a else None}, conn_b={b.version if b else None}"
        )

    asyncio.run(run())


def test_events_isolated_between_users_even_with_multiple_connections():
    hub = SyncEventHub()

    async def run():
        q_a1 = hub.create_subscription(1)
        q_a2 = hub.create_subscription(1)
        q_b = hub.create_subscription(2)

        hub.publish(2, SyncEvent(domain="settings", version="for-b"))
        hub.publish(1, SyncEvent(domain="watchlist", version="for-a"))

        # 用户1的两个连接各拿到 for-a；用户2拿到 for-b
        a1 = await asyncio.wait_for(q_a1.get(), timeout=1.0)
        a2 = await asyncio.wait_for(q_a2.get(), timeout=1.0)
        b = await asyncio.wait_for(q_b.get(), timeout=1.0)
        assert {a1.version, a2.version} == {"for-a"}
        assert b.version == "for-b"

    asyncio.run(run())


def test_close_subscription_removes_only_that_connection():
    hub = SyncEventHub()

    async def run():
        q_a = hub.create_subscription(1)
        q_b = hub.create_subscription(1)
        assert len(hub._queues[1]) == 2

        hub.close_subscription(1, q_a)
        assert len(hub._queues[1]) == 1

        # 只剩 q_b，广播只到 q_b；q_a 不再收到
        hub.publish(1, SyncEvent(domain="watchlist", version="v2"))
        b = await asyncio.wait_for(q_b.get(), timeout=1.0)
        assert b.version == "v2"
        assert q_a.empty()

        hub.close_subscription(1, q_b)
        assert 1 not in hub._queues  # 最后一个连接注销后用户条目清理

    asyncio.run(run())
