"""单元测试：SSE 事件枢纽 (SyncEventHub)。

验证多用户事件隔离、发布/订阅、队列满丢弃策略、SSE 序列化格式。
"""

import asyncio
import json

import pytest

from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub


@pytest.fixture
def hub():
    # 每个测试用独立实例，避免单例状态污染
    return SyncEventHub()


@pytest.fixture(autouse=True)
def reset_singleton():
    # 测试后重置单例，避免影响其他测试
    yield
    SyncEventHub._instance = None


class TestSyncEvent:
    def test_to_sse_returns_valid_sse_format(self):
        event = SyncEvent(domain="watchlist", version="2026-09-25T00:00:00", source="dev-a")
        sse = event.to_sse()
        assert sse.startswith("event: sync\n")
        assert "data: " in sse
        assert sse.endswith("\n\n")
        # 解析 data JSON
        data_line = [ln for ln in sse.splitlines() if ln.startswith("data: ")][0]
        payload = json.loads(data_line[len("data: "):])
        assert payload["domain"] == "watchlist"
        assert payload["version"] == "2026-09-25T00:00:00"
        assert payload["source"] == "dev-a"
        assert "ts" in payload

    def test_to_sse_handles_chinese_characters(self):
        event = SyncEvent(domain="favorites", version="v1", source="设备A")
        sse = event.to_sse()
        assert "设备A" in sse


class TestSyncEventHub:
    def test_publish_and_subscribe_same_user(self, hub):
        async def run():
            task = asyncio.create_task(hub.subscribe(1))
            # 让 subscribe 先进入等待
            await asyncio.sleep(0.01)
            hub.publish(1, SyncEvent(domain="watchlist", version="v1"))
            event = await task
            assert event.domain == "watchlist"
            assert event.version == "v1"

        asyncio.run(run())

    def test_events_are_isolated_per_user(self, hub):
        async def run():
            # 用户1 订阅
            task1 = asyncio.create_task(hub.subscribe(1))
            await asyncio.sleep(0.01)
            # 给用户2发事件
            hub.publish(2, SyncEvent(domain="settings", version="v2"))
            await asyncio.sleep(0.01)
            # 用户1 不应收到用户2的事件
            assert not task1.done()
            # 给用户1发事件
            hub.publish(1, SyncEvent(domain="watchlist", version="v1"))
            event = await task1
            assert event.domain == "watchlist"

        asyncio.run(run())

    def test_publish_drops_oldest_when_queue_full(self, hub):
        """队列满时丢弃最旧事件：锁定新架构下连接级队列的丢弃策略。"""
        async def run():
            # 用连接级订阅队列（新架构主路径），灌入 300 条
            q = hub.create_subscription(1)
            for i in range(300):
                hub.publish(1, SyncEvent(domain="watchlist", version=f"v{i}"))

            versions = [q.get_nowait().version for _ in range(256)]
            # 最旧的应该被丢弃，保留最新的 256 条
            assert versions[0] == "v44"  # 300 - 256 = 44
            assert versions[-1] == "v299"

        asyncio.run(run())

    def test_publish_does_not_create_unconsumed_default_queue(self, hub):
        """publish 不得为无订阅者凭空创建默认队列（生产 SSE 路径会永久积压）。"""
        hub.publish(1, SyncEvent(domain="watchlist", version="v1"))
        assert 1 not in hub._default_queues
        assert 1 not in hub._queues

    def test_disconnect_removes_user_queue(self, hub):
        q = hub.create_subscription(1)
        hub.publish(1, SyncEvent(domain="watchlist", version="v1"))
        assert 1 in hub._queues
        hub.disconnect(1)
        assert 1 not in hub._queues
        assert q.empty() is True or 1 not in hub._queues

    def test_get_instance_is_singleton(self):
        a = SyncEventHub.get_instance()
        b = SyncEventHub.get_instance()
        assert a is b
