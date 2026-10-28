# -*- coding: utf-8 -*-
"""盯盘 Agent 分层调度压测脚本。

对三种真实瓶颈做「优化前（固定顺序串行、无超时/重试/熔断）」与
「优化后（分层 DAG、超时熔断、重试、动态权重）」的对照：

1. ``pipeline-cpu``：注入固定日线，测链路吞吐与延迟，并校验两侧决策一致；
2. ``context-io``：模拟日线 / 大盘 / 台账三次取数各 40ms，测取数阶段提速；
3. ``fault-tolerance``：注入一个 400ms 的慢单元，测超时隔离、熔断止损与可用率。

用法（仓库根目录）::

    .\\.venv\\Scripts\\python.exe scripts/bench_monitor_agents.py --iterations 60
    .\\.venv\\Scripts\\python.exe scripts/bench_monitor_agents.py --out bench.json
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import threading
import time
from pathlib import Path
from time import perf_counter
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.monitor_agents import sources  # noqa: E402
from src.services.monitor_agents.agents.factor import FactorAgent  # noqa: E402
from src.services.monitor_agents.base import (  # noqa: E402
    AGENT_STATUS_SKIPPED,
    AgentOutput,
)
from src.services.monitor_agents.metrics import AgentMetrics  # noqa: E402
from src.services.monitor_agents.pipeline import MonitorAgentPipeline  # noqa: E402
from src.services.monitor_agents.policy import SchedulerConfig  # noqa: E402
from src.services.monitor_agents.registry import (  # noqa: E402
    AGENT_RUN_ORDER,
    AgentRegistry,
)


def _bars(count: int = 120, start: float = 3200.0) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    price = start
    for index in range(count):
        open_ = price
        close = open_ * (1 + 0.004 * math.sin(index / 6) + 0.0012)
        rows.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) * 1.006,
            "low": min(open_, close) * 0.994,
            "close": close,
            "volume": 1_000_000 + index * 5000,
        })
        price = close
    return rows


def _percentile(values: List[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * ratio))
    return round(ordered[max(0, min(len(ordered) - 1, index))], 2)


def _summarize(samples: List[float]) -> Dict[str, float]:
    if not samples:
        return {"avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0}
    return {
        "avg_ms": round(sum(samples) / len(samples), 2),
        "p50_ms": _percentile(samples, 0.5),
        "p95_ms": _percentile(samples, 0.95),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
    }


def baseline_run(pipeline: MonitorAgentPipeline, code: str) -> Dict[str, Any]:
    """复刻优化前的执行方式：固定顺序串行、无超时、无重试、无熔断。"""
    ctx = pipeline.build_context(code, bars=_bars(), market_bars=[], calibration={})
    outputs: Dict[str, AgentOutput] = {}
    for key in AGENT_RUN_ORDER:
        agent = pipeline.registry.get(key)
        if agent is None:
            continue
        if not pipeline.registry.is_enabled(key):
            output = AgentOutput(
                key=agent.key,
                label=agent.label,
                dimension=agent.dimension,
                status=AGENT_STATUS_SKIPPED,
                weight=agent.weight,
                notes=["disabled"],
            )
        else:
            output = agent.run(ctx)
        outputs[key] = output
        ctx.upstream[key] = output
    consensus = outputs.get("consensus")
    ohlc = outputs.get("ohlc")
    return {
        "score": consensus.score if consensus and consensus.ok else None,
        "close": (ohlc.payload or {}).get("close") if ohlc and ohlc.ok else None,
        "available": bool(ohlc and ohlc.ok),
        "errors": sum(1 for item in outputs.values() if item.status == "error"),
    }


class _HangingFactorAgent(FactorAgent):
    """模拟一个耗时 400ms 的慢单元。"""

    def evaluate(self, ctx):  # noqa: ANN001 - 与基类签名一致
        time.sleep(0.4)
        return super().evaluate(ctx)


def _scenario_pipeline_cpu(iterations: int) -> Dict[str, Any]:
    legacy = MonitorAgentPipeline(config=SchedulerConfig(parallel=False))
    config = SchedulerConfig(parallel=True, max_workers=4, timeout_ms=4000.0)
    optimized = MonitorAgentPipeline(config=config, metrics=AgentMetrics())
    legacy_samples: List[float] = []
    optimized_samples: List[float] = []
    cpu_samples: List[float] = []
    peak_threads = 0
    decision_match = True
    try:
        for _ in range(iterations):
            started = perf_counter()
            baseline = baseline_run(legacy, "SH000001")
            legacy_samples.append((perf_counter() - started) * 1000.0)

            started = perf_counter()
            cpu_started = time.process_time()
            result = optimized.run("SH000001", bars=_bars(), market_bars=[], calibration={})
            cpu_samples.append((time.process_time() - cpu_started) * 1000.0)
            optimized_samples.append((perf_counter() - started) * 1000.0)
            peak_threads = max(peak_threads, threading.active_count())

            legacy_score = baseline["score"]
            new_score = result["summary"]["score"]
            same_score = (
                legacy_score is None and new_score is None
            ) or (
                legacy_score is not None and new_score is not None
                and abs(round(float(legacy_score), 2) - round(float(new_score), 2)) < 0.01
            )
            decision_match = decision_match and same_score and (
                baseline["close"] == (result["ohlc"] or {}).get("close")
            )
    finally:
        legacy.close()
        optimized.close()

    legacy_stats = _summarize(legacy_samples)
    optimized_stats = _summarize(optimized_samples)
    return {
        "iterations": iterations,
        "baseline": {
            **legacy_stats,
            "throughput_rps": round(1000.0 / legacy_stats["avg_ms"], 2) if legacy_stats["avg_ms"] else 0.0,
        },
        "optimized": {
            **optimized_stats,
            "throughput_rps": round(1000.0 / optimized_stats["avg_ms"], 2) if optimized_stats["avg_ms"] else 0.0,
            "cpu_ms_per_run": round(sum(cpu_samples) / len(cpu_samples), 2) if cpu_samples else 0.0,
            "peak_threads": peak_threads,
        },
        "latency_reduction_pct": round(
            (1 - optimized_stats["avg_ms"] / legacy_stats["avg_ms"]) * 100.0, 1
        ) if legacy_stats["avg_ms"] else 0.0,
        "latency_delta_ms": round(optimized_stats["avg_ms"] - legacy_stats["avg_ms"], 2),
        "decision_match": decision_match,
    }


def _scenario_context_io(iterations: int, delay: float = 0.04) -> Dict[str, Any]:
    original = (
        sources.load_daily_rows,
        sources.load_market_rows,
        sources.optional_ledger_calibration,
    )

    def slow_daily(code: str, days: int = 180):
        time.sleep(delay)
        return [], "stub"

    def slow_market(code: str):
        time.sleep(delay)
        return [], ""

    def slow_calibration(code: str):
        time.sleep(delay)
        return None

    serial = MonitorAgentPipeline(config=SchedulerConfig(parallel=False))
    parallel = MonitorAgentPipeline(config=SchedulerConfig(parallel=True))
    legacy_samples: List[float] = []
    optimized_samples: List[float] = []
    try:
        sources.load_daily_rows = slow_daily  # type: ignore[assignment]
        sources.load_market_rows = slow_market  # type: ignore[assignment]
        sources.optional_ledger_calibration = slow_calibration  # type: ignore[assignment]
        for _ in range(iterations):
            started = perf_counter()
            slow_daily("SH000001")
            slow_market("SH000001")
            slow_calibration("SH000001")
            legacy_samples.append((perf_counter() - started) * 1000.0)

            started = perf_counter()
            parallel.build_context("SH000001")
            optimized_samples.append((perf_counter() - started) * 1000.0)
    finally:
        serial.close()
        parallel.close()
        (
            sources.load_daily_rows,
            sources.load_market_rows,
            sources.optional_ledger_calibration,
        ) = original  # type: ignore[assignment]

    legacy_stats = _summarize(legacy_samples)
    optimized_stats = _summarize(optimized_samples)
    return {
        "iterations": iterations,
        "per_task_ms": round(delay * 1000.0, 1),
        "baseline": legacy_stats,
        "optimized": optimized_stats,
        "latency_reduction_pct": round(
            (1 - optimized_stats["avg_ms"] / legacy_stats["avg_ms"]) * 100.0, 1
        ) if legacy_stats["avg_ms"] else 0.0,
    }


def _scenario_fault_tolerance(iterations: int) -> Dict[str, Any]:
    registry = AgentRegistry()
    registry._agents["factor"] = _HangingFactorAgent()  # noqa: SLF001 - 压测注入慢单元
    legacy_registry = AgentRegistry()
    legacy_registry._agents["factor"] = _HangingFactorAgent()  # noqa: SLF001

    legacy = MonitorAgentPipeline(legacy_registry, config=SchedulerConfig(parallel=False))
    config = SchedulerConfig(
        parallel=True, max_workers=4, timeout_ms=200.0, max_retries=0,
        breaker_threshold=3, breaker_cooldown_s=60.0,
    )
    optimized = MonitorAgentPipeline(registry, config=config, metrics=AgentMetrics())

    legacy_samples: List[float] = []
    optimized_samples: List[float] = []
    legacy_available = 0
    optimized_available = 0
    timeouts = 0
    tripped = 0
    try:
        for _ in range(iterations):
            started = perf_counter()
            baseline = baseline_run(legacy, "SH000001")
            legacy_samples.append((perf_counter() - started) * 1000.0)
            legacy_available += 1 if baseline["available"] else 0

            started = perf_counter()
            result = optimized.run("SH000001", bars=_bars(), market_bars=[], calibration={})
            optimized_samples.append((perf_counter() - started) * 1000.0)
            optimized_available += 1 if (result["ohlc"] or {}).get("available") else 0
            timeouts += int(result["summary"]["timeout"])
            tripped += int(result["summary"]["tripped"])
    finally:
        legacy.close()
        optimized.close()

    legacy_stats = _summarize(legacy_samples)
    optimized_stats = _summarize(optimized_samples)
    return {
        "iterations": iterations,
        "slow_agent_ms": 400,
        "timeout_ms": 200,
        "baseline": {
            **legacy_stats,
            "ohlc_available_rate": round(legacy_available / iterations, 4),
        },
        "optimized": {
            **optimized_stats,
            "ohlc_available_rate": round(optimized_available / iterations, 4),
            "timeout_events": timeouts,
            "tripped_events": tripped,
        },
        "latency_reduction_pct": round(
            (1 - optimized_stats["avg_ms"] / legacy_stats["avg_ms"]) * 100.0, 1
        ) if legacy_stats["avg_ms"] else 0.0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="盯盘 Agent 分层调度压测")
    parser.add_argument("--iterations", type=int, default=60, help="每个场景的迭代次数")
    parser.add_argument("--fault-iterations", type=int, default=8, help="故障场景迭代次数")
    parser.add_argument("--out", type=str, default="", help="可选：结果 JSON 落盘路径")
    args = parser.parse_args()

    started = perf_counter()
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": __import__("os").cpu_count(),
            "iterations": args.iterations,
            "fault_iterations": args.fault_iterations,
        },
        "scenarios": {
            "pipeline_cpu": _scenario_pipeline_cpu(args.iterations),
            "context_io": _scenario_context_io(max(5, args.iterations // 6)),
            "fault_tolerance": _scenario_fault_tolerance(max(4, args.fault_iterations)),
        },
    }
    report["total_elapsed_s"] = round(perf_counter() - started, 2)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.out:
        Path(args.out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
