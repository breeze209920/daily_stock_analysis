# -*- coding: utf-8 -*-
"""盯盘 Agent 服务门面：短缓存、总开关与启停入口。"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Dict

from src.services.monitor_agents.base import AgentContext  # noqa: F401 - 对外复用类型
from src.services.monitor_agents.metrics import METRICS
from src.services.monitor_agents.pipeline import MonitorAgentPipeline
from src.services.monitor_agents.registry import REGISTRY

# 同一标的 45s 内重复打开大屏不重复计算；手动刷新或启停变化会立即失效。
_CACHE_TTL_SECONDS = 45.0
_cache: Dict[tuple, tuple] = {}
_cache_lock = threading.Lock()

_pipeline = MonitorAgentPipeline(REGISTRY, metrics=METRICS)


def _master_enabled() -> bool:
    raw = (os.environ.get("DSA_MONITOR_AGENTS_ENABLED", "true") or "").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def enabled() -> bool:
    return _master_enabled()


def _cache_key(code: str) -> tuple:
    signature = tuple(sorted(REGISTRY.enabled_map().items()))
    return (code.strip().upper(), signature)


def invalidate_cache() -> None:
    with _cache_lock:
        _cache.clear()


def run(code: str, *, refresh: bool = False, **kwargs: Any) -> Dict[str, Any]:
    """执行完整链路；``bars`` 等显式参数用于测试或独立调试，不进入缓存。"""
    key_code = code.strip().upper()
    injected = any(
        kwargs.get(name) is not None
        for name in ("bars", "market_bars", "calibration", "kronos_reference")
    )
    if not injected and not refresh:
        cache_key = _cache_key(key_code)
        with _cache_lock:
            hit = _cache.get(cache_key)
            if hit is not None and time.monotonic() - hit[0] < _CACHE_TTL_SECONDS:
                return hit[1]
    payload = _pipeline.run(key_code, **kwargs)
    if not injected:
        with _cache_lock:
            _cache[_cache_key(key_code)] = (time.monotonic(), payload)
    return payload


def run_single(key: str, code: str, *, refresh: bool = False, **kwargs: Any) -> Dict[str, Any]:
    if refresh:
        invalidate_cache()
    return _pipeline.run_single(key, code.strip().upper(), **kwargs)


def toggle(key: str, enabled_value: bool) -> bool:
    state = REGISTRY.set_enabled(key, enabled_value)
    invalidate_cache()
    return state


def descriptors() -> list:
    return REGISTRY.descriptors()


def metrics_snapshot() -> Dict[str, Any]:
    """可观测快照：单元耗时 / 成功率 / 熔断状态 / 告警，供运维与调试面板消费。"""
    snapshot = METRICS.snapshot()
    breaker = _pipeline.scheduler.breaker
    states = breaker.snapshot(REGISTRY.enabled_map())
    return {
        "metrics": snapshot,
        "breaker": states,
        "alerts": METRICS.evaluate_alerts(snapshot, config=_pipeline.config, breaker_states=states),
        "config": {
            "mode": "dag" if _pipeline.config.parallel else "serial",
            "max_workers": _pipeline.config.max_workers,
            "timeout_ms": _pipeline.config.timeout_ms,
            "max_retries": _pipeline.config.max_retries,
            "breaker_threshold": _pipeline.config.breaker_threshold,
            "breaker_cooldown_s": _pipeline.config.breaker_cooldown_s,
            "dynamic_weight": _pipeline.config.dynamic_weight,
            "pipeline_budget_ms": _pipeline.config.pipeline_budget_ms,
        },
        "cache_ttl_seconds": _CACHE_TTL_SECONDS,
    }
