# -*- coding: utf-8 -*-
"""公共池后台刷新器：新鲜度触发 + 同码单飞 + 受控并发 + 写回池。

对应需求 4/5/6：
- 只有 is_stale 为真才触发后台刷新（要求 4）；
- 同一 code 在途时不重复投递（single-flight），避免并发重复做同一份全量分析（要求 5）；
- 刷新跑在独立**守护线程**、并发由信号量限制（默认 2），不占用 API 默认执行器，
  也不会拖住进程退出（要求 6）。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, Optional

from src.services import stock_pool

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENCY = 2

_lock = threading.Lock()
_semaphore = threading.BoundedSemaphore(DEFAULT_MAX_CONCURRENCY)
_inflight: Dict[str, threading.Thread] = {}
_counters = {"submitted": 0, "skipped_fresh": 0, "skipped_inflight": 0, "done": 0, "failed": 0}


def reset_for_tests() -> None:
    with _lock:
        _inflight.clear()
        for key in _counters:
            _counters[key] = 0


def stats() -> Dict[str, int]:
    with _lock:
        return dict(_counters, inflight=sum(1 for t in _inflight.values() if t.is_alive()))


def is_inflight(code: str) -> bool:
    key = str(code or "").strip().upper()
    with _lock:
        thread = _inflight.get(key)
        return bool(thread is not None and thread.is_alive())


def _worker(key: str, runner: Callable[[str], Optional[Dict[str, Any]]], db_path: Optional[str]) -> None:
    try:
        with _semaphore:  # 受控并发：超出并发的任务在此排队，不抢占 API 资源
            try:
                result = runner(key)
            except Exception as exc:  # noqa: BLE001 - 后台失败不能影响调用方
                logger.warning("[stock_pool] refresh failed for %s: %s", key, exc)
                with _lock:
                    _counters["failed"] += 1
                return
            stock_pool.upsert_stock(
                key,
                name=(result or {}).get("name"),
                payload=(result or {}).get("payload"),
                data_ts=(result or {}).get("data_ts"),
                analysis_status="idle",
                source="pool_refresh",
                db_path=db_path,
            )
            with _lock:
                _counters["done"] += 1
    finally:
        with _lock:
            _inflight.pop(key, None)


def refresh_if_stale(
    code: str,
    runner: Callable[[str], Optional[Dict[str, Any]]],
    *,
    ttl_seconds: int = stock_pool.DEFAULT_FRESH_TTL_SECONDS,
    db_path: Optional[str] = None,
) -> bool:
    """过期则投递后台刷新；返回本次是否真的投递了任务。"""
    key = str(code or "").strip().upper()
    if not key:
        return False
    if not stock_pool.is_stale(key, ttl_seconds=ttl_seconds, db_path=db_path):
        with _lock:
            _counters["skipped_fresh"] += 1
        return False
    with _lock:
        current = _inflight.get(key)
        if current is not None and current.is_alive():
            _counters["skipped_inflight"] += 1
            return False
        stock_pool.upsert_stock(key, analysis_status="refreshing", db_path=db_path)
        thread = threading.Thread(
            target=_worker,
            args=(key, runner, db_path),
            name="stock-pool-refresh:%s" % key,
            daemon=True,
        )
        _inflight[key] = thread  # 先登记再启动，保证并发调用的单飞判定确定
        _counters["submitted"] += 1
    thread.start()
    return True


def wait_all(timeout: float = 10.0) -> None:
    """测试辅助：等待在途刷新结束（守护线程，不阻塞进程退出）。"""
    with _lock:
        threads = list(_inflight.values())
    for thread in threads:
        thread.join(timeout=timeout)
