# -*- coding: utf-8 -*-
"""盯盘 Agent 调度策略：超时、重试、熔断与动态权重。

所有参数都可由环境变量覆盖，默认值保证「不配置也能跑」：
- 超时只作用于单层等待窗口，超时单元标记为 ``timeout``，不阻断同层其他单元；
- 重试只发生在单元返回 ``error`` 时（超时不重试，避免重复占用预算）；
- 熔断按单元连续失败次数触发，冷却结束后放行一次探测请求（半开）；
- 动态权重按近期成功率收缩声明权重，只降不升，保证相对排序不会被噪声放大。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Callable, Optional

from src.services.monitor_agents.base import clamp

BREAKER_CLOSED = "closed"
BREAKER_OPEN = "open"
BREAKER_HALF_OPEN = "half_open"

# 动态权重需要的最小样本量：样本不足时保持声明权重，避免冷启动抖动。
MIN_WEIGHT_SAMPLES = 5


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return int(clamp(float(value), float(minimum), float(maximum)))


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name, "") or "").strip().lower()
    if not raw:
        return default
    return raw not in {"0", "false", "off", "no"}


@dataclass(frozen=True)
class SchedulerConfig:
    """一次调度的资源与可靠性参数。"""

    # 并行工作线程上限：7 个特征单元同层最多并发 7 路，默认 4 路避免抢占。
    max_workers: int = 4
    # 单层等待上限；超时单元标记 timeout，其余单元不受影响。
    timeout_ms: float = 4000.0
    # error 状态最多重试次数（不含首次）。
    max_retries: int = 1
    retry_backoff_ms: float = 20.0
    # 连续失败达到阈值后熔断，冷却期内直接跳过。
    breaker_threshold: int = 3
    breaker_cooldown_s: float = 60.0
    # 动态权重与收缩区间。
    dynamic_weight: bool = True
    weight_floor: float = 0.6
    weight_ceiling: float = 1.0
    # 是否启用 DAG 并行；关闭后退化为逐单元串行执行，仅用于基线对比。
    parallel: bool = True
    # 整条链路的技术预算，用于告警判定。
    pipeline_budget_ms: float = 6000.0

    @property
    def timeout_s(self) -> float:
        return max(0.05, self.timeout_ms / 1000.0)


def load_scheduler_config() -> SchedulerConfig:
    """从环境变量装配调度参数；非法值回落到默认值。"""
    return SchedulerConfig(
        max_workers=_env_int("DSA_MONITOR_AGENTS_MAX_WORKERS", 4, 1, 16),
        timeout_ms=_env_float("DSA_MONITOR_AGENTS_TIMEOUT_MS", 4000.0, 50.0),
        max_retries=_env_int("DSA_MONITOR_AGENTS_MAX_RETRIES", 1, 0, 3),
        retry_backoff_ms=_env_float("DSA_MONITOR_AGENTS_RETRY_BACKOFF_MS", 20.0, 0.0),
        breaker_threshold=_env_int("DSA_MONITOR_AGENTS_BREAKER_THRESHOLD", 3, 1, 20),
        breaker_cooldown_s=_env_float("DSA_MONITOR_AGENTS_BREAKER_COOLDOWN_S", 60.0, 0.0),
        dynamic_weight=_env_bool("DSA_MONITOR_AGENTS_DYNAMIC_WEIGHT", True),
        parallel=_env_bool("DSA_MONITOR_AGENTS_PARALLEL", True),
        pipeline_budget_ms=_env_float("DSA_MONITOR_AGENTS_PIPELINE_BUDGET_MS", 6000.0, 200.0),
    )


class CircuitBreaker:
    """按单元维度的轻量熔断器。

    - ``closed``：正常放行，失败累计；
    - ``open``：冷却期内直接拒绝；
    - ``half_open``：冷却结束放行一次探测，成功即闭合，失败重新打开。
    """

    def __init__(
        self,
        threshold: int,
        cooldown_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = max(1, int(threshold))
        self.cooldown_s = max(0.0, float(cooldown_s))
        self._clock = clock
        self._lock = threading.RLock()
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}
        self._probing: set = set()

    def state(self, key: str) -> str:
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return BREAKER_CLOSED
            if self._clock() >= until:
                return BREAKER_HALF_OPEN
            return BREAKER_OPEN

    def allow(self, key: str) -> bool:
        """判断是否放行；``half_open`` 只放行一个探测请求。"""
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return True
            if self._clock() < until:
                return False
            if key in self._probing:
                return False
            self._probing.add(key)
            return True

    def record(self, key: str, ok: bool) -> str:
        """记录一次执行结果，返回最新状态。"""
        with self._lock:
            self._probing.discard(key)
            if ok:
                self._failures[key] = 0
                self._open_until.pop(key, None)
                return BREAKER_CLOSED
            failures = self._failures.get(key, 0) + 1
            self._failures[key] = failures
            if failures >= self.threshold:
                self._open_until[key] = self._clock() + self.cooldown_s
                return BREAKER_OPEN
            return BREAKER_CLOSED

    def failures(self, key: str) -> int:
        with self._lock:
            return int(self._failures.get(key, 0))

    def snapshot(self, keys: Optional[Mapping[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            names = list(keys) if keys is not None else sorted(
                set(self._failures) | set(self._open_until)
            )
            return {
                key: {
                    "state": self.state(key),
                    "failures": int(self._failures.get(key, 0)),
                    "open_until_s": round(
                        max(0.0, self._open_until.get(key, 0.0) - self._clock()), 3
                    ) if key in self._open_until else 0.0,
                }
                for key in names
            }

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until.clear()
            self._probing.clear()


def dynamic_weight(
    base_weight: float,
    stats: Mapping[str, Any],
    config: SchedulerConfig,
) -> Dict[str, Any]:
    """按近期成功率收缩声明权重。

    返回结构统一带 ``base_weight`` / ``effective_weight`` / ``applied``，
    便于前端与指标面板解释「为什么这个单元票权变低了」。
    """
    base = max(0.0, float(base_weight or 0.0))
    result = {
        "base_weight": round(base, 4),
        "effective_weight": round(base, 4),
        "applied": False,
        "reason": "",
        "factor": 1.0,
    }
    if not config.dynamic_weight or base <= 0:
        result["reason"] = "动态权重未启用或单元不参与投票"
        return result

    runs = int(stats.get("runs") or 0)
    if runs < MIN_WEIGHT_SAMPLES:
        result["reason"] = f"样本不足 {MIN_WEIGHT_SAMPLES} 次，保持声明权重"
        return result

    success_rate = clamp(float(stats.get("success_rate") or 0.0), 0.0, 1.0)
    timeout_rate = clamp(float(stats.get("timeout") or 0) / runs, 0.0, 1.0)
    error_rate = clamp(float(stats.get("error") or 0) / runs, 0.0, 1.0)
    # 成功率是主因子；超时与异常额外扣减，避免「慢而错」的单元仍拿满票权。
    factor = clamp(
        0.6 + 0.4 * success_rate - 0.25 * timeout_rate - 0.2 * error_rate,
        config.weight_floor,
        config.weight_ceiling,
    )
    result.update({
        "effective_weight": round(base * factor, 4),
        "applied": True,
        "reason": (
            f"成功率 {success_rate * 100:.0f}%，超时率 {timeout_rate * 100:.0f}%，"
            f"异常率 {error_rate * 100:.0f}%"
        ),
        "factor": round(factor, 4),
    })
    return result
