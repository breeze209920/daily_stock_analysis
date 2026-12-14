# -*- coding: utf-8 -*-
"""盯盘 Agent 的分层 DAG 调度器。

取代原先「按固定顺序串行执行」的单一循环：

1. 按 ``AGENT_PREREQUISITES`` 做拓扑分层，同层单元没有相互依赖，可并行；
2. 同层按 ``max_workers`` 并发，单层整体受 ``timeout_ms`` 约束；
3. 单元返回 ``error`` 时按 ``max_retries`` 原地重试（超时不重试）；
4. 连续失败达到阈值后熔断，冷却期内该单元直接标记 ``tripped``；
5. 每层结束回写观测指标（耗时 / 排队 / 成功率），供上层做动态权重与告警。

并行关闭时退化为「一次只提交一个」，此时行为与优化前的串行链路一致，
仅用于基线压测，不作为生产默认值。
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from src.services.monitor_agents.base import (
    AGENT_STATUS_ERROR,
    AGENT_STATUS_OK,
    AGENT_STATUS_TIMEOUT,
    AGENT_STATUS_TRIPPED,
    AgentContext,
    AgentOutput,
)
from src.services.monitor_agents.metrics import AgentMetrics
from src.services.monitor_agents.policy import CircuitBreaker, SchedulerConfig
from src.services.monitor_agents.registry import AGENT_PREREQUISITES, AgentRegistry

logger = logging.getLogger(__name__)

# 参与方向投票的特征单元，用于给并行层命名，便于指标按阶段聚合。
FEATURE_KEYS = frozenset({
    "market", "capital", "sentiment", "breadth", "factor", "scenario", "kline",
})


def build_layers(
    keys: Iterable[str],
    prerequisites: Optional[Mapping[str, tuple]] = None,
) -> List[List[str]]:
    """按依赖关系把执行计划切成有序层；层内无依赖，可并行。

    若出现循环依赖（配置错误），兜底把剩余单元一次性放行，避免死循环。
    """
    plan = list(keys)
    planned = set(plan)
    prereq = prerequisites if prerequisites is not None else AGENT_PREREQUISITES
    resolved: set = set()
    layers: List[List[str]] = []
    remaining = list(plan)
    while remaining:
        ready = [
            key for key in remaining
            if all(
                dependency in resolved or dependency not in planned
                for dependency in prereq.get(key, ())
            )
        ]
        if not ready:
            logger.warning("[monitor-agents] 检测到循环依赖，剩余单元按原顺序放行: %s", remaining)
            layers.append(remaining)
            break
        layers.append(ready)
        resolved.update(ready)
        remaining = [key for key in remaining if key not in resolved]
    return layers


def layer_name(keys: Sequence[str]) -> str:
    if keys and set(keys) <= FEATURE_KEYS:
        return "features"
    if len(keys) == 1:
        return keys[0]
    return "mixed"


class DagScheduler:
    """线程池 + 熔断 + 重试的层内调度器。"""

    def __init__(
        self,
        registry: Optional[AgentRegistry] = None,
        *,
        config: Optional[SchedulerConfig] = None,
        metrics: Optional[AgentMetrics] = None,
        breaker: Optional[CircuitBreaker] = None,
    ) -> None:
        self.registry = registry
        self.config = config or SchedulerConfig()
        self.metrics = metrics
        self.breaker = breaker or CircuitBreaker(
            self.config.breaker_threshold, self.config.breaker_cooldown_s
        )
        self._executor: Optional[ThreadPoolExecutor] = None

    # ── 生命周期 ─────────────────────────────────────────────────────
    def _pool(self) -> ThreadPoolExecutor:
        workers = max(1, self.config.max_workers if self.config.parallel else 1)
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="monitor-agent"
            )
        return self._executor

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    # ── 执行 ─────────────────────────────────────────────────────────
    def _execute(self, agent: Any, ctx: AgentContext, queued_at: float) -> AgentOutput:
        """在工作线程内执行单个单元，并在 error 时按策略重试。"""
        queue_ms = (time.monotonic() - queued_at) * 1000.0
        attempts = 0
        total_elapsed = 0.0
        output: Optional[AgentOutput] = None
        while True:
            attempts += 1
            try:
                output = agent.run(ctx)
            except Exception as exc:  # noqa: BLE001 - 调度层再兜一层，避免线程异常丢失
                logger.warning("[monitor-agents] %s 执行线程异常: %s", agent.key, exc)
                output = AgentOutput(
                    key=agent.key,
                    label=agent.label,
                    dimension=agent.dimension,
                    status=AGENT_STATUS_ERROR,
                    weight=agent.weight,
                    error=str(exc)[:240],
                )
            total_elapsed += float(output.elapsed_ms or 0.0)
            if output.status != AGENT_STATUS_ERROR or attempts > self.config.max_retries:
                break
            time.sleep(max(0.0, self.config.retry_backoff_ms / 1000.0))
        output.elapsed_ms = total_elapsed
        output.queue_ms = queue_ms
        output.attempts = attempts
        return output

    def _timeout_output(self, agent: Any) -> AgentOutput:
        return AgentOutput(
            key=agent.key,
            label=agent.label,
            dimension=agent.dimension,
            status=AGENT_STATUS_TIMEOUT,
            weight=agent.weight,
            notes=[f"超过单层等待上限 {self.config.timeout_ms:.0f}ms，本次结果被放弃"],
            elapsed_ms=self.config.timeout_ms,
        )

    def _tripped_output(self, agent: Any, state: Mapping[str, Any]) -> AgentOutput:
        return AgentOutput(
            key=agent.key,
            label=agent.label,
            dimension=agent.dimension,
            status=AGENT_STATUS_TRIPPED,
            weight=agent.weight,
            notes=[
                f"单元连续失败已达 {state.get('failures', self.config.breaker_threshold)} 次，"
                f"熔断剩余 {state.get('open_until_s', 0)}s"
            ],
        )

    def run_layer(
        self,
        layer: Sequence[str],
        ctx: AgentContext,
        *,
        index: int = 0,
    ) -> Tuple[Dict[str, AgentOutput], Dict[str, Any]]:
        """执行一层单元并返回 (输出, 阶段观测)。

        调用方需在函数返回后自行把输出写回 ``ctx.upstream``，
        以保证下一层看到完整上游结果。
        """
        started = time.perf_counter()
        outputs: Dict[str, AgentOutput] = {}
        runnable: List[str] = []
        breaker_snapshot = self.breaker.snapshot()

        for key in layer:
            agent = self.registry.get(key) if self.registry is not None else None
            if agent is None:
                continue
            if not self.breaker.allow(key):
                state = breaker_snapshot.get(key, {})
                outputs[key] = self._tripped_output(agent, state)
                continue
            runnable.append(key)

        futures: Dict[Future, Tuple[str, float]] = {}
        pool = self._pool()
        for key in runnable:
            agent = self.registry.get(key) if self.registry is not None else None
            if agent is None:
                continue
            queued_at = time.monotonic()
            futures[pool.submit(self._execute, agent, ctx, queued_at)] = (key, queued_at)

        # 并行层使用整层等待窗口（层内所有单元共享 timeout，保证阶段有界）；
        # 串行层一次只处理一个任务，窗口等价于「单单元超时」。
        if self.config.parallel and len(futures) > 1:
            done_set, _ = wait(list(futures.keys()), timeout=self.config.timeout_s)
        else:
            done_set = set()
            for future in futures:
                done, _ = wait([future], timeout=self.config.timeout_s)
                if done:
                    done_set.add(future)

        for future, (key, _queued_at) in futures.items():
            agent = self.registry.get(key) if self.registry is not None else None
            if agent is None:
                continue
            if future not in done_set:
                future.cancel()
                output = self._timeout_output(agent)
                self.breaker.record(key, False)
            else:
                try:
                    output = future.result()
                except Exception as exc:  # noqa: BLE001 - 线程池异常兜底
                    output = AgentOutput(
                        key=agent.key,
                        label=agent.label,
                        dimension=agent.dimension,
                        status=AGENT_STATUS_ERROR,
                        weight=agent.weight,
                        error=str(exc)[:240],
                    )
                self.breaker.record(key, output.status in {AGENT_STATUS_OK, "insufficient"})
            outputs[key] = output

        if self.metrics is not None:
            for output in outputs.values():
                self.metrics.record_agent(
                    output.key,
                    status=output.status,
                    elapsed_ms=output.elapsed_ms,
                    queue_ms=output.queue_ms,
                    attempts=output.attempts,
                )

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        stage = {
            "name": layer_name(layer),
            "index": index,
            "keys": list(layer),
            "width": len(runnable),
            "elapsed_ms": round(elapsed_ms, 2),
            "timeout": sum(1 for item in outputs.values() if item.status == AGENT_STATUS_TIMEOUT),
            "tripped": sum(1 for item in outputs.values() if item.status == AGENT_STATUS_TRIPPED),
            "retried": sum(1 for item in outputs.values() if item.attempts > 1),
            "parallel": bool(self.config.parallel and len(runnable) > 1),
        }
        return outputs, stage
