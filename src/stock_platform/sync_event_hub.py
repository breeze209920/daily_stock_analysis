"""In-memory pub/sub event hub for real-time cross-device sync.

每个登录用户可持有多个 SSE 连接（手机、电脑、多标签页）。当某设备修改了
watchlist / favorites / settings / activity 时，向该用户的**所有**连接各投递
一份事件，各设备收到后触发本地拉取，实现真正的多端实时同步。

旧实现每个 user_id 只有一个 asyncio.Queue：一条事件会被某一个连接 get 走
（竞争消费），其余设备收不到——多端同步名存实亡。现改为每个连接一个专属队列。

SSE 事件格式:
  event: sync
  data: {"domain": "watchlist", "version": "2026-09-25T11:00:00", "source": "device_x"}
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Set


@dataclass
class SyncEvent:
    domain: str
    version: str
    source: str = ""
    ts: float = field(default_factory=time.time)

    def to_sse(self) -> str:
        payload = json.dumps(
            {"domain": self.domain, "version": self.version, "source": self.source, "ts": self.ts},
            ensure_ascii=False,
        )
        return f"event: sync\ndata: {payload}\n\n"


class SyncEventHub:
    """进程内事件枢纽（单例）。

    每个 user_id 维护一组订阅队列，**每个 SSE 连接一个**。publish 时向该用户
    的每个连接各投递一份，保证多端都能收到。

    推荐使用 ``create_subscription`` / ``close_subscription`` 管理连接生命周期；
    SSE 端点负责在断开时注销队列，避免随连接数累积泄漏。
    """

    _instance: Optional["SyncEventHub"] = None

    def __init__(self) -> None:
        # user_id -> 该用户的全部订阅队列（每个 SSE 连接一个）
        self._queues: Dict[int, Set[asyncio.Queue]] = {}
        # 兼容旧 subscribe() 的"用户级默认队列"：仅在有人调用 subscribe() 时
        # 惰性创建；publish 只向已存在的默认队列投递，不主动创建。
        # SSE 端点走 create_subscription 路径，生产环境不产生本字典条目。
        self._default_queues: Dict[int, asyncio.Queue] = {}

    @classmethod
    def get_instance(cls) -> "SyncEventHub":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def create_subscription(self, user_id: int) -> asyncio.Queue:
        """为一个 SSE 连接创建专属订阅队列（连接建立时调用）。"""
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._queues.setdefault(int(user_id), set()).add(q)
        return q

    def close_subscription(self, user_id: int, queue: asyncio.Queue) -> None:
        """连接断开时注销其专属队列，避免泄漏。"""
        queues = self._queues.get(int(user_id))
        if queues is None:
            return
        queues.discard(queue)
        if not queues:
            self._queues.pop(int(user_id), None)

    @staticmethod
    def _put_latest(q: asyncio.Queue, event: SyncEvent) -> None:
        """向单个连接投递事件；队列满时丢弃最旧的一条，保证最新事件可达。"""
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def publish(self, user_id: int, event: SyncEvent) -> None:
        """向指定用户的**所有** SSE 连接各推送一份事件（多端广播）。"""
        uid = int(user_id)
        queues = self._queues.get(uid)
        if queues:
            for q in list(queues):
                self._put_latest(q, event)
        # 兼容旧 subscribe() 的用户级默认队列（由 subscribe() 惰性创建，
        # 上限 256、disconnect 时清理）。publish 只投递已存在的默认队列，
        # 不会为无订阅者凭空创建——否则 SSE 路径会产生永不消费的积压队列。
        # 只向已存在的默认队列投递：不主动创建。生产 SSE 端点走
        # create_subscription 路径，若在此惰性创建会留下永不消费的队列并累积。
        default = self._default_queues.get(uid)
        if default is not None:
            self._put_latest(default, event)

    async def subscribe(self, user_id: int) -> SyncEvent:
        """兼容旧接口：从该用户的"默认队列"等待下一条事件。

        保留旧行为（测试与非 SSE 调用方依赖它）。注意：默认队列是单队列，
        多个并发 subscribe 会竞争消费——多端广播请用 SSE 端点的
        ``create_subscription`` 路径。
        """
        uid = int(user_id)
        q = self._default_queues.get(uid)
        if q is None:
            q = asyncio.Queue(maxsize=256)
            self._default_queues[uid] = q
        return await q.get()

    def disconnect(self, user_id: int) -> None:
        """用户登出时清理其全部订阅队列（保留旧 API 兼容）。"""
        uid = int(user_id)
        self._queues.pop(uid, None)
        self._default_queues.pop(uid, None)
