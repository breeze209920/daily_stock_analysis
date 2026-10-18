"""进程内 TTL 缓存（线程安全，无外部依赖）。

用途：只读、可容忍短时过期的接口结果（连板梯队、四价榜单这类"算一次能用几十秒"
的数据）。放在进程里比走 Redis 更直接 —— 这些接口本来就被同一批 uvicorn worker
反复调用，命中一次就省掉一次数秒级的重算。

注意：
- ``get`` 命中过期项会删除并返回 ``None``，所以**不要缓存 None**；
- 计算不持锁（避免慢计算把整张表堵住），并发未命中时可能重复算一次，可接受。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Hashable, Optional, Tuple


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 64) -> None:
        self.ttl_seconds = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._items: Dict[Hashable, Tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            hit = self._items.get(key)
            if not hit:
                return None
            expires_at, value = hit
            if expires_at <= now:
                self._items.pop(key, None)
                return None
            return value

    def set(self, key: Hashable, value: Any) -> None:
        if value is None:
            return
        now = time.monotonic()
        with self._lock:
            if len(self._items) >= self.max_entries:
                # 先清过期，再按到期时间丢最旧的一条
                expired = [k for k, (exp, _) in self._items.items() if exp <= now]
                for k in expired:
                    self._items.pop(k, None)
                if len(self._items) >= self.max_entries:
                    oldest = min(self._items.items(), key=lambda kv: kv[1][0])[0]
                    self._items.pop(oldest, None)
            self._items[key] = (now + self.ttl_seconds, value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def delete(self, key: Hashable) -> None:
        """主动失效单条（例如退出登录时立刻丢掉该会话的解析缓存）。"""
        with self._lock:
            self._items.pop(key, None)
