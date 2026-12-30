# -*- coding: utf-8 -*-
"""盯盘 Agent 流水线：分层 DAG 调度、依赖编排与统一结果装配。

执行结构：7 个特征单元（同层并行）→ 共识 → OHLC 优化 → 校验质量门。
每层结束后回写上游结果并做动态权重调整；任意单元异常、超时、熔断或停用
都不阻断其他单元，下游按「可用票权」自动重归一化。
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from src.services.monitor_agents import merge, sources
from src.services.monitor_agents.base import (
    AGENT_STATUS_ERROR,
    AGENT_STATUS_OK,
    AGENT_STATUS_SKIPPED,
    AGENT_STATUS_TIMEOUT,
    AGENT_STATUS_TRIPPED,
    AgentContext,
    AgentOutput,
    normalize_bars,
)
from src.services.monitor_agents.metrics import AgentMetrics
from src.services.monitor_agents.policy import (
    SchedulerConfig,
    dynamic_weight,
    load_scheduler_config,
)
from src.services.monitor_agents.registry import (
    AGENT_PREREQUISITES,
    AGENT_RUN_ORDER,
    REGISTRY,
    AgentRegistry,
)
from src.services.monitor_agents.scheduler import DagScheduler, build_layers, layer_name

logger = logging.getLogger(__name__)


def _as_of(bars: Sequence[Mapping[str, Any]]) -> str:
    if not bars:
        return ""
    last = bars[-1]
    value = last.get("date") or last.get("trade_date") or last.get("timestamp") if isinstance(last, Mapping) else None
    return str(value or "")[:10]


def _run_tasks(tasks: Mapping[str, Callable[[], Any]], parallel: bool) -> Dict[str, Any]:
    """并行执行互不依赖的取数任务；单个任务内部已自带异常降级。"""
    if not parallel or len(tasks) <= 1:
        return {name: task() for name, task in tasks.items()}
    with ThreadPoolExecutor(
        max_workers=min(3, len(tasks)), thread_name_prefix="monitor-fetch"
    ) as pool:
        futures = {name: pool.submit(task) for name, task in tasks.items()}
        return {name: future.result() for name, future in futures.items()}


class MonitorAgentPipeline:
    def __init__(
        self,
        registry: Optional[AgentRegistry] = None,
        *,
        config: Optional[SchedulerConfig] = None,
        metrics: Optional[AgentMetrics] = None,
        scheduler: Optional[DagScheduler] = None,
    ) -> None:
        self.registry = registry or REGISTRY
        self.config = config or load_scheduler_config()
        self.metrics = metrics
        self.scheduler = scheduler or DagScheduler(
            self.registry, config=self.config, metrics=metrics
        )

    def close(self) -> None:
        self.scheduler.close()

    # ── 上下文装配 ────────────────────────────────────────────────────
    def build_context(
        self,
        code: str,
        *,
        bars: Optional[Iterable[Mapping[str, Any]]] = None,
        market_bars: Optional[Iterable[Mapping[str, Any]]] = None,
        market_code: Optional[str] = None,
        source: str = "",
        calibration: Optional[Mapping[str, Any]] = None,
        kronos_reference: Optional[Mapping[str, Any]] = None,
        name: Optional[str] = None,
    ) -> AgentContext:
        raw_bars = list(bars) if bars is not None else None
        resolved_source = source
        tasks: Dict[str, Callable[[], Any]] = {}
        if raw_bars is None:
            tasks["daily"] = lambda: sources.load_daily_rows(code)
        if market_bars is None:
            tasks["market"] = lambda: sources.load_market_rows(code)
        if calibration is None:
            tasks["calibration"] = lambda: sources.optional_ledger_calibration(code)
        if kronos_reference is None and raw_bars is None:
            # 只在真实取数链路自动读台账；显式注入 bars 的调试/测试场景保持离线确定性，
            # 需要混合时通过 kronos_reference 显式传入。
            tasks["kronos_reference"] = lambda: sources.optional_kronos_reference(code)
        loaded = _run_tasks(tasks, self.config.parallel)

        if raw_bars is None:
            raw_bars, resolved_source = loaded["daily"]
        if market_bars is None:
            loaded_market, resolved_market_code = loaded["market"]
            market_raw = loaded_market
            market_code_value = market_code if market_code is not None else resolved_market_code
        else:
            market_raw = list(market_bars)
            market_code_value = market_code or ""
        if calibration is None:
            calibration = loaded["calibration"]
        if kronos_reference is None:
            kronos_reference = loaded.get("kronos_reference")

        extras: Dict[str, Any] = {}
        if calibration:
            extras["calibration"] = dict(calibration)
        if kronos_reference:
            extras["kronos_reference"] = dict(kronos_reference)
        resolved_name = str(name).strip() if name and str(name).strip() else None
        if resolved_name is None:
            try:
                from src.data.stock_index_loader import get_index_stock_name

                resolved_name = get_index_stock_name(code)
            except Exception:  # noqa: BLE001 - 名称索引是可选元数据，不阻断预测
                resolved_name = None
        return AgentContext(
            code=code,
            bars=normalize_bars(raw_bars),
            market_bars=normalize_bars(market_raw),
            market_code=market_code_value or "",
            source=resolved_source,
            as_of=_as_of(raw_bars),
            extras=extras,
            name=resolved_name,
        )

    # ── 执行 ──────────────────────────────────────────────────────────
    def _execution_plan(self, only: Optional[str]) -> List[str]:
        if only is None:
            return list(AGENT_RUN_ORDER)
        plan: List[str] = []

        def visit(key: str) -> None:
            for dependency in AGENT_PREREQUISITES.get(key, ()):
                if dependency not in plan:
                    visit(dependency)
            if key not in plan:
                plan.append(key)

        visit(only)
        return [key for key in plan if key in AGENT_RUN_ORDER]

    def _skipped_output(self, agent: Any) -> AgentOutput:
        return AgentOutput(
            key=agent.key,
            label=agent.label,
            dimension=agent.dimension,
            status=AGENT_STATUS_SKIPPED,
            weight=agent.weight,
            notes=["该单元已在调试控制台停用"],
        )

    def _apply_dynamic_weights(self, outputs: Mapping[str, AgentOutput]) -> List[Dict[str, Any]]:
        """按近期成功率调整票权；只影响下游共识层看到的 ``weight``。"""
        adjustments: List[Dict[str, Any]] = []
        for key, output in outputs.items():
            if output.weight <= 0:
                continue
            stats = self.metrics.stats(key) if self.metrics is not None else {"runs": 0}
            decision = dynamic_weight(output.weight, stats, self.config)
            if not decision.get("applied"):
                continue
            output.weight = float(decision["effective_weight"])
            adjustments.append({
                "key": key,
                **decision,
            })
        return adjustments

    def run(
        self,
        code: str,
        *,
        bars: Optional[Iterable[Mapping[str, Any]]] = None,
        market_bars: Optional[Iterable[Mapping[str, Any]]] = None,
        market_code: Optional[str] = None,
        only: Optional[str] = None,
        calibration: Optional[Mapping[str, Any]] = None,
        kronos_reference: Optional[Mapping[str, Any]] = None,
        name: Optional[str] = None,
    ) -> Dict[str, Any]:
        started = time.perf_counter()
        ctx = self.build_context(
            code,
            bars=bars,
            market_bars=market_bars,
            market_code=market_code,
            calibration=calibration,
            kronos_reference=kronos_reference,
            name=name,
        )
        if only is not None and self.registry.get(only) is None:
            raise KeyError(only)

        plan = self._execution_plan(only)
        layers = build_layers(plan)
        outputs: Dict[str, AgentOutput] = {}
        stages: List[Dict[str, Any]] = []
        resolved_conflicts: List[Dict[str, Any]] = []

        for index, layer in enumerate(layers):
            runnable: List[str] = []
            for key in layer:
                agent = self.registry.get(key)
                if agent is None:
                    continue
                if not self.registry.is_enabled(key):
                    output = self._skipped_output(agent)
                    outputs[key] = output
                    ctx.upstream[key] = output
                    if self.metrics is not None:
                        self.metrics.record_agent(key, status=AGENT_STATUS_SKIPPED)
                else:
                    runnable.append(key)

            if runnable:
                layer_outputs, stage = self.scheduler.run_layer(runnable, ctx, index=index)
                resolved_conflicts.extend(
                    merge.resolve_vote_conflicts(layer_outputs)
                )
                adjustments = self._apply_dynamic_weights(layer_outputs)
                if adjustments:
                    stage["weight_adjustments"] = adjustments
                outputs.update(layer_outputs)
                ctx.upstream.update(layer_outputs)
            else:
                stage = {
                    "name": layer_name(layer),
                    "index": index,
                    "keys": list(layer),
                    "width": 0,
                    "elapsed_ms": 0.0,
                    "timeout": 0,
                    "tripped": 0,
                    "retried": 0,
                    "parallel": False,
                }
            stages.append(stage)

        execution = [
            outputs[key].to_dict() for key in plan if key in outputs
        ]

        consensus = outputs.get("consensus")
        ohlc = outputs.get("ohlc")
        validation = outputs.get("validator")
        verdict = (validation.payload or {}).get("verdict") if validation and validation.ok else None
        consensus_payload = consensus.payload if consensus and consensus.ok else None
        ohlc_payload = ohlc.payload if ohlc and ohlc.ok else None
        validation_payload = validation.payload if validation and validation.ok else None

        failed = [
            output for output in outputs.values()
            if output.status in {AGENT_STATUS_ERROR, AGENT_STATUS_TIMEOUT}
        ]
        tripped = [
            output for output in outputs.values() if output.status == AGENT_STATUS_TRIPPED
        ]
        if not ctx.bars:
            overall = "unavailable"
        elif verdict == "reject":
            overall = "blocked"
        elif failed or tripped:
            overall = "degraded"
        else:
            overall = "ok"

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        summary = {
            "total": len(outputs),
            "ok": sum(1 for output in outputs.values() if output.status == AGENT_STATUS_OK),
            "skipped": sum(1 for output in outputs.values() if output.status == AGENT_STATUS_SKIPPED),
            "insufficient": sum(1 for output in outputs.values() if output.status == "insufficient"),
            "error": sum(1 for output in outputs.values() if output.status == AGENT_STATUS_ERROR),
            "timeout": sum(1 for output in outputs.values() if output.status == AGENT_STATUS_TIMEOUT),
            "tripped": sum(1 for output in outputs.values() if output.status == AGENT_STATUS_TRIPPED),
            "retried": sum(1 for output in outputs.values() if output.attempts > 1),
            "verdict": verdict,
            "overall": overall,
            "bias": consensus.bias if consensus and consensus.ok else "neutral",
            "score": round(consensus.score, 2) if consensus and consensus.score is not None else None,
            "confidence": round(float(consensus.confidence), 3) if consensus and consensus.ok else 0.0,
            "elapsed_ms": round(elapsed_ms, 2),
        }

        consistency = merge.check_consistency(
            outputs,
            consensus=consensus_payload,
            ohlc=ohlc_payload,
            validation=validation_payload,
            resolved=resolved_conflicts,
        )

        payload: Dict[str, Any] = {
            "schema_version": 2,
            "code": ctx.code.upper(),
            "as_of": ctx.as_of or None,
            "source": ctx.source or "unknown",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "market_code": ctx.market_code or None,
            "agents": execution,
            "consensus": consensus_payload,
            "ohlc": ohlc_payload,
            "validation": validation_payload,
            "summary": summary,
            "stages": stages,
            "scheduler": {
                "mode": "dag" if self.config.parallel else "serial",
                "max_workers": self.config.max_workers if self.config.parallel else 1,
                "timeout_ms": self.config.timeout_ms,
                "max_retries": self.config.max_retries,
                "layers": len(layers),
            },
            "consistency": consistency,
            "registry": self.registry.descriptors(),
        }
        payload["final"] = merge.finalize(payload)

        if self.metrics is not None:
            self.metrics.record_run(
                elapsed_ms=elapsed_ms,
                stages={stage["name"]: stage for stage in stages},
                summary=summary,
                consistency=consistency,
            )
        return payload

    def run_single(self, key: str, code: str, **kwargs: Any) -> Dict[str, Any]:
        """独立调试：只执行目标单元及其上游依赖，返回目标单元结果与执行轨迹。"""
        payload = self.run(code, only=key, **kwargs)
        target = next((item for item in payload["agents"] if item["key"] == key), None)
        if target is None:
            raise KeyError(key)
        return {
            "schema_version": payload["schema_version"],
            "code": payload["code"],
            "as_of": payload["as_of"],
            "source": payload["source"],
            "generated_at": payload["generated_at"],
            "agent": target,
            "trace": payload["agents"],
            "summary": payload["summary"],
            "stages": payload["stages"],
            "consistency": payload["consistency"],
            "final": payload["final"],
            "registry": payload["registry"],
        }
