"""按批次合并并发请求（batch single-flight）。

背景：个股中控台会一次性对 50 只股票请求趋势预测 / 红利机会 / 引擎信号。
单批在 8s 墙钟预算内跑不完，接口先返回已完成部分并标 `pending`，客户端随即重发。
旧实现下每次重发都会新建一个 6 线程的 executor 重复拉取同一批数据，形成
「pending → 立即重试 → 再开线程」的风暴，线上实测把 API 进程的一整核 CPU 打满。

`BatchSingleFlight` 让相同 key 的并发请求共享同一次计算：只有第一个请求真正执行，
其余请求等待同一个结果。计算本身仍受调用方自己的墙钟预算约束。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, Hashable, Optional, Tuple

logger = logging.getLogger(__name__)


class BatchSingleFlight:
    """同一 key 的并发调用只执行一次 loader，其余调用共享同一个结果。"""

    def __init__(self, name: str, *, max_entries: int = 128) -> None:
        self._name = name
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._inflight: Dict[Hashable, Tuple[threading.Event, Dict[str, Any]]] = {}
        # 只读观测计数（P2-2 单一写者/防击穿可观测化）：均在现有 _lock 下更新，
        # 不改变 run() 的并发决策与异常语义。
        self._stats: Dict[str, int] = {
            "owner_runs": 0,
            "coalesced": 0,
            "timeout_fallback": 0,
            "error_fallback": 0,
            "capacity_fallback": 0,
        }

    def stats(self) -> Dict[str, Any]:
        """返回累计快照（只读拷贝），用于评估 single-flight 抑制效果。"""
        with self._lock:
            return {"name": self._name, "inflight": len(self._inflight), **self._stats}

    def _bump(self, key: str) -> None:
        with self._lock:
            self._stats[key] += 1

    def run(
        self,
        key: Hashable,
        loader: Callable[[], Any],
        *,
        timeout: Optional[float] = None,
    ) -> Any:
        """执行 loader；相同 key 正在执行时等待并复用其结果。

        - loader 抛异常时原样抛给发起者；等待者改为自行执行，避免把别人的失败
          扩散给它（与合并前「各自独立计算」的语义一致）。
        - 等待超过 ``timeout`` 同样退化为自行执行。
        """
        with self._lock:
            entry = self._inflight.get(key)
            if entry is None and len(self._inflight) < self._max_entries:
                entry = (threading.Event(), {})
                self._inflight[key] = entry
                owner = True
                self._stats["owner_runs"] += 1
            else:
                owner = False

        if entry is None:
            # 合并表已满：退化为独立执行，保证可用性优先。
            self._bump("capacity_fallback")
            return loader()

        event, box = entry
        if not owner:
            if not event.wait(timeout):
                logger.debug("[%s] 等待同批次结果超时，改为独立执行", self._name)
                self._bump("timeout_fallback")
                return loader()
            if "error" in box:
                self._bump("error_fallback")
                return loader()
            self._bump("coalesced")
            return box["value"]

        try:
            box["value"] = loader()
        except BaseException as exc:  # noqa: BLE001 - 需要把异常原样交还发起者
            box["error"] = exc
            raise
        finally:
            with self._lock:
                if self._inflight.get(key) is entry:
                    self._inflight.pop(key, None)
            event.set()
        return box["value"]
