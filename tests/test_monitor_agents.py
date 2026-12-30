# -*- coding: utf-8 -*-
"""模块化盯盘 Agent 的离线单测：单元隔离、启停、共识汇入与 OHLC 优化。"""

from __future__ import annotations

import math
from typing import Any, Mapping

import pytest

from src.services.monitor_agents import service
from src.services.monitor_agents.base import (
    AGENT_STATUS_ERROR,
    AGENT_STATUS_SKIPPED,
    AgentContext,
    MonitorAgent,
)
from src.services.monitor_agents.pipeline import MonitorAgentPipeline
from src.services.monitor_agents.registry import AGENT_RUN_ORDER, REGISTRY, AgentRegistry


def _bars(count: int = 120, start: float = 3200.0) -> list:
    bars = []
    price = start
    for index in range(count):
        open_ = price
        close = open_ * (1 + 0.004 * math.sin(index / 6) + 0.0012)
        high = max(open_, close) * 1.006
        low = min(open_, close) * 0.994
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": 1_000_000 + index * 5000,
        })
        price = close
    return bars


class _BoomAgent(MonitorAgent):
    key = "boom"
    label = "故障单元"
    dimension = "debug"
    weight = 0.2

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        raise RuntimeError("boom")


class TestAgentRegistry:
    def test_registers_exactly_ten_units(self) -> None:
        keys = REGISTRY.keys()
        assert keys == list(AGENT_RUN_ORDER)
        assert len(keys) == 10
        labels = {item["key"]: item["label"] for item in REGISTRY.descriptors()}
        assert labels["market"] == "大盘"
        assert labels["validator"] == "校验"
        assert labels["ohlc"] == "OHLC"

    def test_toggle_is_independent_and_reversible(self) -> None:
        original = REGISTRY.is_enabled("factor")
        try:
            assert service.toggle("factor", False) is False
            assert REGISTRY.is_enabled("factor") is False
            assert REGISTRY.is_enabled("market") is True
            assert service.toggle("factor", True) is True
        finally:
            REGISTRY.set_enabled("factor", original)

    def test_toggle_unknown_key_raises(self) -> None:
        with pytest.raises(KeyError):
            REGISTRY.set_enabled("nope", True)


class TestPipeline:
    def test_full_pipeline_produces_valid_ohlc(self) -> None:
        pipeline = MonitorAgentPipeline()
        payload = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        assert payload["summary"]["total"] == 10
        assert payload["summary"]["ok"] == 10
        assert payload["summary"]["overall"] in {"ok", "degraded"}
        assert payload["consensus"]["participation"] == 7
        forecast = payload["ohlc"]
        assert forecast["available"] is True
        assert forecast["valid"] is True, forecast["issues"]
        assert forecast["high"] >= max(forecast["open"], forecast["close"])
        assert forecast["low"] <= min(forecast["open"], forecast["close"])
        assert forecast["optimizer"]["consensus_bias"] in {"bullish", "bearish", "neutral"}
        assert payload["validation"]["verdict"] in {"pass", "warn"}

    def test_context_resolves_stock_name_for_st_price_limit_rules(self, monkeypatch) -> None:
        monkeypatch.setattr(
            "src.data.stock_index_loader.get_index_stock_name",
            lambda code: "*ST 示例" if code == "600000" else None,
        )
        pipeline = MonitorAgentPipeline()
        try:
            context = pipeline.build_context(
                "600000",
                bars=_bars(),
                market_bars=[],
                calibration={},
                kronos_reference={},
            )
            explicit = pipeline.build_context(
                "600000",
                bars=_bars(),
                market_bars=[],
                calibration={},
                kronos_reference={},
                name="ST 显式名称",
            )
        finally:
            pipeline.close()

        assert context.name == "*ST 示例"
        assert explicit.name == "ST 显式名称"

    def test_ohlc_optimizer_exposes_per_unit_drift_contributions(self) -> None:
        pipeline = MonitorAgentPipeline()
        payload = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        optimizer = payload["ohlc"]["optimizer"]
        contributions = optimizer["contributions"]
        assert len(contributions) == 7
        assert sum(item["weight_share"] for item in contributions) == pytest.approx(1.0, abs=1e-3)
        # 逐票贡献之和 = 评分倾向经 0.65 漂移通道后的总贡献，与 forecast.reasoning 对齐
        score_tilt = payload["ohlc"]["reasoning"]["score_tilt_pct"]
        assert sum(item["drift_pct"] for item in contributions) == pytest.approx(
            score_tilt * 0.65, abs=1e-3
        )
        for item in contributions:
            assert set(item) >= {"key", "label", "weight_share", "tilt_pct", "drift_pct"}

    def test_kronos_reference_blends_into_close_drift(self) -> None:
        pipeline = MonitorAgentPipeline()
        bars = _bars()
        baseline = pipeline.run("SH000001", bars=bars, market_bars=[], calibration={})
        anchor = bars[-1]["close"]
        reference = {
            "target_date": "2027-01-05",
            "as_of_date": bars[-1]["date"],
            "prev_close": anchor,
            "close": anchor * 1.03,
            "source": "kronos",
        }
        blended = pipeline.run(
            "SH000001", bars=bars, market_bars=[], calibration={}, kronos_reference=reference,
        )
        info = blended["ohlc"]["optimizer"]["kronos_reference"]
        assert info["applied"] is True
        assert info["change_pct"] == pytest.approx(3.0, abs=1e-3)
        assert blended["ohlc"]["model_reference"]["applied"] is True
        # 模型看多 3% → 混合后收盘漂移不小于纯集成基线
        assert blended["ohlc"]["close"] >= baseline["ohlc"]["close"]
        assert blended["ohlc"]["valid"] is True

    def test_stale_kronos_reference_is_ignored(self) -> None:
        pipeline = MonitorAgentPipeline()
        bars = _bars()
        baseline = pipeline.run("SH000001", bars=bars, market_bars=[], calibration={})
        anchor = bars[-1]["close"]
        stale = {
            "target_date": bars[-1]["date"],  # 目标日未晚于最新 K 线 → 过期
            "prev_close": anchor,
            "close": anchor * 1.03,
        }
        payload = pipeline.run(
            "SH000001", bars=bars, market_bars=[], calibration={}, kronos_reference=stale,
        )
        info = payload["ohlc"]["optimizer"]["kronos_reference"]
        assert info["applied"] is False
        assert payload["ohlc"]["model_reference"]["applied"] is False
        assert payload["ohlc"]["close"] == baseline["ohlc"]["close"]

    def test_mismatched_anchor_kronos_reference_is_ignored(self) -> None:
        pipeline = MonitorAgentPipeline()
        bars = _bars()
        anchor = bars[-1]["close"]
        reference = {
            "target_date": "2027-01-05",
            "prev_close": anchor * 0.9,  # 锚点与最新收盘差 10%，视为陈旧预测
            "close": anchor * 0.9 * 1.03,
        }
        payload = pipeline.run(
            "SH000001", bars=bars, market_bars=[], calibration={}, kronos_reference=reference,
        )
        assert payload["ohlc"]["optimizer"]["kronos_reference"]["applied"] is False
        assert payload["ohlc"]["model_reference"]["applied"] is False


    def test_disabled_agent_is_skipped_and_consensus_renormalizes(self) -> None:
        pipeline = MonitorAgentPipeline()
        original = REGISTRY.is_enabled("market")
        try:
            REGISTRY.set_enabled("market", False)
            payload = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
            market = next(item for item in payload["agents"] if item["key"] == "market")
            assert market["status"] == AGENT_STATUS_SKIPPED
            assert payload["consensus"]["participation"] == 6
            assert payload["ohlc"]["available"] is True
        finally:
            REGISTRY.set_enabled("market", original)

    def test_single_agent_debug_runs_prerequisites_only(self) -> None:
        pipeline = MonitorAgentPipeline()
        result = pipeline.run_single("factor", "SH000001", bars=_bars(), market_bars=[], calibration={})
        assert result["agent"]["key"] == "factor"
        executed = {item["key"] for item in result["trace"]}
        assert executed == {"factor"}

        consensus_debug = pipeline.run_single("consensus", "SH000001", bars=_bars(), market_bars=[], calibration={})
        executed = {item["key"] for item in consensus_debug["trace"]}
        assert "consensus" in executed
        assert {"market", "capital", "sentiment", "breadth", "factor", "scenario", "kline"} <= executed

    def test_empty_bars_degrade_without_raising(self) -> None:
        pipeline = MonitorAgentPipeline()
        payload = pipeline.run("SH000001", bars=[], market_bars=[], calibration={})
        assert payload["summary"]["overall"] == "unavailable"
        assert payload["ohlc"] is None
        assert payload["summary"]["error"] == 0

    def test_failing_agent_is_isolated(self) -> None:
        agent = _BoomAgent()
        output = agent.run(AgentContext(code="TEST", bars=_bars()))
        assert output.status == AGENT_STATUS_ERROR
        assert "boom" in (output.error or "")

    def test_ledger_damping_pulls_reasoning_back_to_neutral(self) -> None:
        pipeline = MonitorAgentPipeline()
        base = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={"damping": 1.0})
        damped = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={"damping": 0.6})
        base_tilt = abs(base["ohlc"]["inputs"]["drift_pct"])
        damped_tilt = abs(damped["ohlc"]["inputs"]["drift_pct"])
        assert damped_tilt <= base_tilt + 1e-6

    def test_custom_registry_does_not_mutate_global_state(self) -> None:
        registry = AgentRegistry()
        registry.set_enabled("ohlc", False)
        assert registry.is_enabled("ohlc") is False
        assert REGISTRY.is_enabled("ohlc") is True


# ── 优化后：分层调度 / 熔断 / 重试 / 一致性 / 可观测 ──────────────────────

import time
from time import perf_counter

from src.services.monitor_agents import merge
from src.services.monitor_agents import sources as sources_module
from src.services.monitor_agents.base import (
    AGENT_STATUS_OK,
    AGENT_STATUS_TIMEOUT,
    AGENT_STATUS_TRIPPED,
    AgentOutput,
)
from src.services.monitor_agents.metrics import AgentMetrics
from src.services.monitor_agents.policy import (
    CircuitBreaker,
    SchedulerConfig,
    dynamic_weight,
)
from src.services.monitor_agents.scheduler import build_layers


class _SlowFactorAgent(MonitorAgent):
    key = "factor"
    label = "因子"
    dimension = "factor"
    weight = 0.14

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        time.sleep(0.25)
        return {"score": 55.0, "confidence": 0.6}


class _FlakyFactorAgent(MonitorAgent):
    key = "factor"
    label = "因子"
    dimension = "factor"
    weight = 0.14

    def __init__(self) -> None:
        self.calls = 0

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("first attempt fails")
        return {"score": 58.0, "confidence": 0.6}


class _BoomFactorAgent(MonitorAgent):
    key = "factor"
    label = "因子"
    dimension = "factor"
    weight = 0.14

    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        raise RuntimeError("always fails")


def _registry_with(key: str, agent: MonitorAgent) -> AgentRegistry:
    registry = AgentRegistry()
    registry._agents[key] = agent  # noqa: SLF001 - 测试注入故障单元
    return registry


def _vote(key: str, score: float, bias: str, *, weight: float = 0.14, confidence: float = 1.0) -> AgentOutput:
    return AgentOutput(
        key=key,
        label=key,
        dimension=key,
        status=AGENT_STATUS_OK,
        score=score,
        bias=bias,
        confidence=confidence,
        weight=weight,
    )


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


class TestLayeredPlan:
    def test_full_plan_splits_into_four_layers(self) -> None:
        layers = build_layers(AGENT_RUN_ORDER)
        assert [sorted(layer) for layer in layers] == [
            sorted(["market", "capital", "sentiment", "breadth", "factor", "scenario", "kline"]),
            ["consensus"],
            ["ohlc"],
            ["validator"],
        ]

    def test_single_unit_plan_has_one_layer(self) -> None:
        layers = build_layers(["factor"])
        assert layers == [["factor"]]

    def test_ohlc_debug_plan_pulls_full_upstream_chain(self) -> None:
        layers = build_layers(["market", "capital", "sentiment", "breadth", "factor",
                               "scenario", "kline", "consensus", "ohlc"])
        assert len(layers) == 3
        assert layers[1] == ["consensus"]
        assert layers[2] == ["ohlc"]

    def test_parallel_and_serial_yield_same_decision(self) -> None:
        serial = MonitorAgentPipeline(config=SchedulerConfig(parallel=False))
        parallel = MonitorAgentPipeline(config=SchedulerConfig(parallel=True))
        try:
            serial_payload = serial.run("SH000001", bars=_bars(), market_bars=[], calibration={})
            parallel_payload = parallel.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        finally:
            serial.close()
            parallel.close()
        assert serial_payload["summary"]["score"] == parallel_payload["summary"]["score"]
        assert serial_payload["ohlc"]["open"] == parallel_payload["ohlc"]["open"]
        assert serial_payload["ohlc"]["close"] == parallel_payload["ohlc"]["close"]
        assert serial_payload["scheduler"]["mode"] == "serial"
        assert parallel_payload["scheduler"]["mode"] == "dag"


class TestTimeoutAndRetry:
    def test_timeout_is_isolated_and_downstream_continues(self) -> None:
        registry = _registry_with("factor", _SlowFactorAgent())
        config = SchedulerConfig(timeout_ms=120, max_retries=0, breaker_threshold=10)
        pipeline = MonitorAgentPipeline(registry, config=config, metrics=AgentMetrics())
        try:
            payload = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        finally:
            pipeline.close()
        factor = next(item for item in payload["agents"] if item["key"] == "factor")
        assert factor["status"] == AGENT_STATUS_TIMEOUT
        assert payload["summary"]["timeout"] == 1
        assert payload["summary"]["overall"] == "degraded"
        assert payload["consensus"]["participation"] == 6
        assert payload["ohlc"]["available"] is True

    def test_error_is_retried_and_recovers(self) -> None:
        agent = _FlakyFactorAgent()
        registry = _registry_with("factor", agent)
        config = SchedulerConfig(max_retries=1, retry_backoff_ms=0.0, breaker_threshold=10)
        pipeline = MonitorAgentPipeline(registry, config=config)
        try:
            payload = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        finally:
            pipeline.close()
        factor = next(item for item in payload["agents"] if item["key"] == "factor")
        assert factor["status"] == AGENT_STATUS_OK
        assert factor["attempts"] == 2
        assert payload["summary"]["retried"] == 1
        assert payload["summary"]["overall"] == "ok"

    def test_circuit_breaker_opens_and_half_open_recovers(self) -> None:
        clock = _Clock()
        breaker = CircuitBreaker(2, 10.0, clock=clock)
        assert breaker.allow("factor") is True
        assert breaker.record("factor", False) == "closed"
        assert breaker.record("factor", False) == "open"
        assert breaker.allow("factor") is False
        clock.value = 10.0
        assert breaker.state("factor") == "half_open"
        assert breaker.allow("factor") is True
        assert breaker.allow("factor") is False  # 半开只放行一个探测
        assert breaker.record("factor", True) == "closed"
        assert breaker.snapshot(["factor"])["factor"]["failures"] == 0

    def test_repeated_failure_trips_unit_on_next_run(self) -> None:
        registry = _registry_with("factor", _BoomFactorAgent())
        config = SchedulerConfig(max_retries=0, breaker_threshold=1, breaker_cooldown_s=60.0)
        pipeline = MonitorAgentPipeline(registry, config=config)
        try:
            first = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
            second = pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        finally:
            pipeline.close()
        assert first["summary"]["error"] == 1
        factor = next(item for item in second["agents"] if item["key"] == "factor")
        assert factor["status"] == AGENT_STATUS_TRIPPED
        assert second["summary"]["tripped"] == 1
        assert second["summary"]["overall"] == "degraded"


class TestDynamicWeight:
    def test_weight_shrinks_on_low_success_rate(self) -> None:
        config = SchedulerConfig()
        stats = {"runs": 10, "ok": 5, "error": 5, "timeout": 0, "success_rate": 0.5}
        decision = dynamic_weight(0.14, stats, config)
        assert decision["applied"] is True
        assert decision["effective_weight"] < decision["base_weight"]
        assert decision["effective_weight"] >= 0.14 * config.weight_floor

    def test_weight_kept_when_samples_insufficient(self) -> None:
        decision = dynamic_weight(0.14, {"runs": 2, "success_rate": 0.0}, SchedulerConfig())
        assert decision["applied"] is False
        assert decision["effective_weight"] == 0.14

    def test_non_voting_unit_is_untouched(self) -> None:
        stats = {"runs": 10, "ok": 2, "error": 8, "timeout": 0, "success_rate": 0.2}
        decision = dynamic_weight(0.0, stats, SchedulerConfig())
        assert decision["applied"] is False


class TestConsistencyAndMerge:
    def test_bias_score_mismatch_is_rebased_on_score(self) -> None:
        mismatched = _vote("market", 78.0, "bearish")
        resolved = merge.resolve_vote_conflicts({"market": mismatched})
        assert mismatched.bias == "bullish"
        assert resolved[0]["type"] == "bias_score_mismatch"

    def test_outlier_score_is_pulled_toward_median(self) -> None:
        outputs = {
            "market": _vote("market", 50.0, "neutral"),
            "capital": _vote("capital", 52.0, "neutral"),
            "factor": _vote("factor", 95.0, "bullish"),
        }
        resolved = merge.resolve_vote_conflicts(outputs)
        pulled = next(item for item in resolved if item["type"] == "outlier_score_pulled")
        assert outputs["factor"].score == pulled["to"]
        assert outputs["factor"].score < 95.0

    def test_direction_split_is_reported(self) -> None:
        outputs = {
            "market": _vote("market", 70.0, "bullish", weight=0.14, confidence=0.6),
            "capital": _vote("capital", 72.0, "bullish", weight=0.14, confidence=0.6),
            "factor": _vote("factor", 20.0, "bearish", weight=0.14, confidence=1.0),
        }
        consistency = merge.check_consistency(
            outputs, consensus={"bias": "bullish", "agreement": 0.5}
        )
        types = {item["type"] for item in consistency["conflicts"]}
        assert "direction_split" in types
        assert consistency["conflict_ratio"] > 0.35

    def test_consensus_ohlc_divergence_and_reject_are_flagged(self) -> None:
        outputs = {"market": _vote("market", 70.0, "bullish")}
        consistency = merge.check_consistency(
            outputs,
            consensus={"bias": "bullish", "agreement": 0.8},
            ohlc={"change_pct": -0.6},
            validation={"verdict": "reject"},
        )
        types = {item["type"] for item in consistency["conflicts"]}
        assert "consensus_ohlc_divergence" in types
        assert "validator_reject" in types
        severities = {item["type"]: item["severity"] for item in consistency["conflicts"]}
        assert severities["validator_reject"] == "critical"

    def test_finalize_standardizes_payload(self) -> None:
        result = merge.finalize({
            "summary": {"overall": "ok", "confidence": 0.71},
            "consensus": {"bias": "bullish", "score": 61.2, "confidence": 0.66},
            "ohlc": {"prev_close": 10.0, "open": 10.1, "high": 10.4, "low": 10.0,
                     "close": 10.3, "change_pct": 3.0, "valid": True, "extra": "ignored"},
            "validation": {"verdict": "warn", "issues": [], "warnings": ["x"]},
            "consistency": {"conflict_ratio": 0.1, "conflict_count": 1, "resolved_count": 2},
        })
        assert result["algorithm_version"] == 2
        assert result["status"] == "ok"
        assert result["bias"] == "bullish"
        assert result["score"] == 61.2
        assert result["ohlc"]["close"] == 10.3
        assert "extra" not in result["ohlc"]
        assert result["quality"]["verdict"] == "warn"
        assert result["consistency"]["resolved_count"] == 2


class TestObservability:
    def test_pipeline_run_records_agent_and_stage_metrics(self) -> None:
        metrics = AgentMetrics()
        pipeline = MonitorAgentPipeline(metrics=metrics)
        try:
            pipeline.run("SH000001", bars=_bars(), market_bars=[], calibration={})
        finally:
            pipeline.close()
        snapshot = metrics.snapshot()
        assert snapshot["pipeline"]["runs"] == 1
        assert "features" in snapshot["pipeline"]["avg_stage_ms"]
        market = snapshot["agents"]["market"]
        assert market["runs"] == 1
        assert market["success_rate"] == 1.0
        assert market["p95_elapsed_ms"] >= 0.0

    def test_alerts_fire_on_low_success_and_open_breaker(self) -> None:
        metrics = AgentMetrics()
        for _ in range(5):
            metrics.record_agent("factor", status="error", elapsed_ms=12.0)
        snapshot = metrics.snapshot()
        alerts = metrics.evaluate_alerts(
            snapshot,
            config=SchedulerConfig(timeout_ms=100.0),
            breaker_states={"factor": {"state": "open", "failures": 3, "open_until_s": 42.0}},
        )
        codes = {item["code"] for item in alerts}
        assert "agent_low_success_rate" in codes
        assert "agent_circuit_open" in codes

    def test_service_metrics_snapshot_has_expected_shape(self) -> None:
        snapshot = service.metrics_snapshot()
        assert {"metrics", "breaker", "alerts", "config"} <= set(snapshot)
        assert snapshot["config"]["mode"] in {"dag", "serial"}

    def test_context_fetch_runs_concurrently(self, monkeypatch) -> None:
        def _slow_daily(code: str, days: int = 180):
            time.sleep(0.05)
            return [], "stub"

        def _slow_market(code: str):
            time.sleep(0.05)
            return [], ""

        def _slow_calibration(code: str):
            time.sleep(0.05)
            return None

        monkeypatch.setattr(sources_module, "load_daily_rows", _slow_daily)
        monkeypatch.setattr(sources_module, "load_market_rows", _slow_market)
        monkeypatch.setattr(sources_module, "optional_ledger_calibration", _slow_calibration)

        serial = MonitorAgentPipeline(config=SchedulerConfig(parallel=False))
        parallel = MonitorAgentPipeline(config=SchedulerConfig(parallel=True))
        try:
            started = perf_counter()
            serial.build_context("SH000001")
            serial_ms = (perf_counter() - started) * 1000.0
            started = perf_counter()
            parallel.build_context("SH000001")
            parallel_ms = (perf_counter() - started) * 1000.0
        finally:
            serial.close()
            parallel.close()
        # 三个取数任务各 50ms：串行约 150ms，并行应在 50~80ms 量级。
        assert parallel_ms < serial_ms * 0.75
