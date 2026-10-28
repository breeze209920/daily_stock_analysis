# -*- coding: utf-8 -*-
"""盯盘 Agent 可观测指标：单元耗时 / 成功率 / 排队等待 / 整链吞吐与告警。

指标为进程内环形窗口（默认最近 50 次），不落库、不引入外部依赖，
满足调试台与运维面板的实时观测需求；重启后自动清零。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Mapping, Optional

from src.services.monitor_agents.base import (
    AGENT_STATUS_ERROR,
    AGENT_STATUS_INSUFFICIENT,
    AGENT_STATUS_OK,
    AGENT_STATUS_TIMEOUT,
)
from src.services.monitor_agents.policy import SchedulerConfig

# 计入执行次数（attempts）的状态；skipped / tripped 属于调度决策，不计入成功率分母。
_ATTEMPT_STATUSES = (
    AGENT_STATUS_OK,
    AGENT_STATUS_INSUFFICIENT,
    AGENT_STATUS_ERROR,
    AGENT_STATUS_TIMEOUT,
)

_LOW_SUCCESS_RATE = 0.8
_CONFLICT_RATIO_WARN = 0.35
_LATENCY_BUDGET_RATIO = 0.8


def _percentile(values: List[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * ratio))
    return round(ordered[max(0, min(len(ordered) - 1, index))], 2)


class AgentMetrics:
    """线程安全的指标收集器；``window`` 控制每个单元的耗时样本量。"""

    def __init__(self, window: int = 50, max_runs: int = 50) -> None:
        self.window = max(5, int(window))
        self._lock = threading.RLock()
        self._agents: Dict[str, Dict[str, Any]] = {}
        self._latencies: Dict[str, Deque[float]] = {}
        self._runs: Deque[Dict[str, Any]] = deque(maxlen=max(5, int(max_runs)))

    def _bucket(self, key: str) -> Dict[str, Any]:
        bucket = self._agents.get(key)
        if bucket is None:
            bucket = {
                "runs": 0,
                "ok": 0,
                "insufficient": 0,
                "error": 0,
                "timeout": 0,
                "skipped": 0,
                "tripped": 0,
                "retries": 0,
                "last_status": "",
                "last_elapsed_ms": 0.0,
                "last_at": "",
            }
            self._agents[key] = bucket
            self._latencies[key] = deque(maxlen=self.window)
        return bucket

    def record_agent(
        self,
        key: str,
        *,
        status: str,
        elapsed_ms: float = 0.0,
        queue_ms: float = 0.0,
        attempts: int = 1,
    ) -> None:
        with self._lock:
            bucket = self._bucket(key)
            if status == AGENT_STATUS_OK:
                bucket["ok"] += 1
            elif status == AGENT_STATUS_INSUFFICIENT:
                bucket["insufficient"] += 1
            elif status == AGENT_STATUS_ERROR:
                bucket["error"] += 1
            elif status == AGENT_STATUS_TIMEOUT:
                bucket["timeout"] += 1
            elif status == "skipped":
                bucket["skipped"] += 1
            elif status == "tripped":
                bucket["tripped"] += 1
            if status in _ATTEMPT_STATUSES:
                bucket["runs"] += 1
                bucket["retries"] += max(0, int(attempts) - 1)
                self._latencies[key].append(round(float(elapsed_ms), 2))
            bucket["last_status"] = status
            bucket["last_elapsed_ms"] = round(float(elapsed_ms), 2)
            bucket["last_at"] = time.strftime("%Y-%m-%d %H:%M:%S")

    def record_run(
        self,
        *,
        elapsed_ms: float,
        stages: Mapping[str, Mapping[str, Any]],
        summary: Mapping[str, Any],
        consistency: Optional[Mapping[str, Any]] = None,
    ) -> None:
        with self._lock:
            self._runs.append({
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "elapsed_ms": round(float(elapsed_ms), 2),
                "stage_ms": {
                    name: round(float(item.get("elapsed_ms") or 0.0), 2)
                    for name, item in (stages or {}).items()
                },
                "overall": summary.get("overall"),
                "ok": int(summary.get("ok") or 0),
                "error": int(summary.get("error") or 0),
                "timeout": int(summary.get("timeout") or 0),
                "tripped": int(summary.get("tripped") or 0),
                "conflict_ratio": round(
                    float((consistency or {}).get("conflict_ratio") or 0.0), 4
                ),
            })

    def stats(self, key: str) -> Dict[str, Any]:
        """返回单个单元的成功率口径统计；``runs`` 为实际执行次数。"""
        with self._lock:
            bucket = self._agents.get(key)
            if bucket is None:
                return {"runs": 0, "ok": 0, "error": 0, "timeout": 0, "success_rate": 0.0}
            runs = int(bucket["runs"])
            return {
                "runs": runs,
                "ok": int(bucket["ok"]),
                "error": int(bucket["error"]),
                "timeout": int(bucket["timeout"]),
                "success_rate": (bucket["ok"] / runs) if runs else 0.0,
            }

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            agents: Dict[str, Any] = {}
            for key, bucket in self._agents.items():
                latencies = list(self._latencies.get(key, ()))
                runs = int(bucket["runs"])
                agents[key] = {
                    **{name: int(bucket[name]) for name in (
                        "runs", "ok", "insufficient", "error", "timeout",
                        "skipped", "tripped", "retries",
                    )},
                    "success_rate": round((bucket["ok"] / runs) if runs else 0.0, 4),
                    "avg_elapsed_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
                    "p50_elapsed_ms": _percentile(latencies, 0.5),
                    "p95_elapsed_ms": _percentile(latencies, 0.95),
                    "max_elapsed_ms": round(max(latencies), 2) if latencies else 0.0,
                    "last_status": bucket["last_status"],
                    "last_elapsed_ms": bucket["last_elapsed_ms"],
                    "last_at": bucket["last_at"],
                }
            runs = list(self._runs)
            totals = [float(item["elapsed_ms"]) for item in runs]
            stage_names = {name for item in runs for name in (item.get("stage_ms") or {})}
            stage_avg = {}
            for name in sorted(stage_names):
                samples = [float((item.get("stage_ms") or {}).get(name) or 0.0) for item in runs]
                stage_avg[name] = round(sum(samples) / len(samples), 2) if samples else 0.0
            last = runs[-1] if runs else None
            return {
                "window": self.window,
                "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "agents": agents,
                "pipeline": {
                    "runs": len(runs),
                    "avg_elapsed_ms": round(sum(totals) / len(totals), 2) if totals else 0.0,
                    "p50_elapsed_ms": _percentile(totals, 0.5),
                    "p95_elapsed_ms": _percentile(totals, 0.95),
                    "max_elapsed_ms": round(max(totals), 2) if totals else 0.0,
                    "avg_stage_ms": stage_avg,
                    "last": dict(last) if last else None,
                },
            }

    def evaluate_alerts(
        self,
        snapshot: Optional[Mapping[str, Any]] = None,
        *,
        config: Optional[SchedulerConfig] = None,
        breaker_states: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """按指标快照与熔断状态生成告警列表；无异常时返回空列表。"""
        snap = snapshot if snapshot is not None else self.snapshot()
        alerts: List[Dict[str, Any]] = []

        for key, state in (breaker_states or {}).items():
            if str(state.get("state")) == "open":
                alerts.append({
                    "level": "critical",
                    "code": "agent_circuit_open",
                    "key": key,
                    "message": f"单元 {key} 已熔断，剩余冷却 {state.get('open_until_s', 0)}s",
                })

        for key, item in (snap.get("agents") or {}).items():
            runs = int(item.get("runs") or 0)
            if runs >= 5 and float(item.get("success_rate") or 0.0) < _LOW_SUCCESS_RATE:
                alerts.append({
                    "level": "warn",
                    "code": "agent_low_success_rate",
                    "key": key,
                    "message": (
                        f"单元 {key} 成功率 {float(item['success_rate']) * 100:.0f}% "
                        f"低于 {_LOW_SUCCESS_RATE * 100:.0f}%（近 {runs} 次）"
                    ),
                })
            if config is not None and runs >= 5:
                budget = config.timeout_ms * _LATENCY_BUDGET_RATIO
                if float(item.get("p95_elapsed_ms") or 0.0) > budget:
                    alerts.append({
                        "level": "warn",
                        "code": "agent_latency_high",
                        "key": key,
                        "message": (
                            f"单元 {key} P95 {item['p95_elapsed_ms']}ms "
                            f"超过预算 {budget:.0f}ms"
                        ),
                    })

        pipeline = snap.get("pipeline") or {}
        last = pipeline.get("last") or {}
        if config is not None and int(pipeline.get("runs") or 0) >= 5:
            if float(pipeline.get("p95_elapsed_ms") or 0.0) > config.pipeline_budget_ms:
                alerts.append({
                    "level": "warn",
                    "code": "pipeline_latency_high",
                    "key": "pipeline",
                    "message": (
                        f"整链 P95 {pipeline['p95_elapsed_ms']}ms "
                        f"超过预算 {config.pipeline_budget_ms:.0f}ms"
                    ),
                })
        if float(last.get("conflict_ratio") or 0.0) > _CONFLICT_RATIO_WARN:
            alerts.append({
                "level": "warn",
                "code": "consistency_conflict",
                "key": "consensus",
                "message": (
                    f"最近一次链路分歧占比 {float(last['conflict_ratio']) * 100:.0f}% "
                    f"超过 {_CONFLICT_RATIO_WARN * 100:.0f}%"
                ),
            })
        return alerts

    def reset(self) -> None:
        with self._lock:
            self._agents.clear()
            self._latencies.clear()
            self._runs.clear()


# 进程级指标实例：与全局 REGISTRY 同生命周期。
METRICS = AgentMetrics()
