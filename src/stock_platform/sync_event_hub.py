"""In-memory pub/sub event hub for real-time cross-device sync.

每个登录用户持有一个事件队列。当某设备修改了 watchlist / favorites /
settings / activity 时，向该用户的队列推送一条事件；其他已连接 SSE
的设备会立即收到并触发本地拉取，实现真正的实时同步。

SSE 事件格式:
  event: sync
  data: {"domain": "watchlist", "version": "2026-09-25T11:00:00", "source": "device_x"}
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Dict, Optional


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

    每个 user_id 维护一个 asyncio.Queue；SSE 端点从中读取事件。
    """

    _instance: Optional["SyncEventHub"] = None

    def __init__(self) -> None:
        self._queues: Dict[int, asyncio.Queue] = {}

    @classmethod
    def get_instance(cls) -> "SyncEventHub":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def _queue(self, user_id: int) -> asyncio.Queue:
        q = self._queues.get(user_id)
        if q is None:
            q = asyncio.Queue(maxsize=256)
            self._queues[user_id] = q
        return q

    def publish(self, user_id: int, event: SyncEvent) -> None:
        """向指定用户的所有 SSE 连接推送事件。"""
        q = self._queue(int(user_id))
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            # 队列满时丢弃最旧的一条再放入，保证最新事件可达
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    async def subscribe(self, user_id: int) -> SyncEvent:
        """阻塞等待下一条事件（供 SSE 端点调用）。"""
        q = self._queue(int(user_id))
        return await q.get()

    def disconnect(self, user_id: int) -> None:
        """用户登出时清理队列。"""
        self._queues.pop(int(user_id), None)
