# -*- coding: utf-8 -*-
"""P6 真实 T+1 回填与证据判定测试。"""

from __future__ import annotations

import tempfile
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.v1.endpoints.global_strategy as strategy_endpoint
from src.services.quant.global_strategy import MonitorSignal
from src.services.quant.global_strategy_dispatch import StrategyAlertDispatcher
from src.services.quant.global_strategy_runtime import StrategyRuntime
from src.services.quant.global_strategy_schedule import GlobalStrategyScheduleTask
from src.services.quant.global_strategy_settlement import (
    evaluate_exit_evidence,
    evaluate_signal_evidence,
    normalize_bar,
    settle_due_cycles,
)
from src.services.quant.global_strategy_shadow import (
    record_shadow,
    replay_and_review,
    settle_outcome,
)


class _FakeAlertService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def _normalize_rule_payload(self, payload: dict, source: str = "api") -> dict:
        return dict(payload)

    def create_rule(self, payload: dict) -> dict:
        self.calls.append(payload)
        return {"id": len(self.calls)}


def _dispatcher_factory(authorized: bool, target_date: str | None) -> StrategyAlertDispatcher:
    del authorized, target_date
    return StrategyAlertDispatcher(lambda: _FakeAlertService(), authorized=False, target_date=None)


def _runtime() -> StrategyRuntime:
    return StrategyRuntime(
        data_dir=tempfile.mkdtemp(),
        dispatcher_factory=_dispatcher_factory,
        dispatch_enabled=False,
        clock=lambda: 1765700000.0,
    )


def _bar() -> dict:
    return {
        "open": 10.4,
        "high": 10.9,
        "low": 10.1,
        "close": 10.85,
        "prev_close": 10.0,
        "volume_ratio": 2.6,
        "ma5": 11.0,
        "ma20": 10.5,
    }


def _cycle(runtime: StrategyRuntime, target_date: str) -> str:
    result = runtime.run_cycle(
        positions=[{
            "stock_code": "600000",
            "avg_cost": 10.0,
            "last_price": 10.5,
            "quantity": 1000,
            "data_timestamp": 1765700000,
        }],
        quotes={
            "600000": {
                "last_price": 10.5,
                "high": 10.8,
                "low": 10.2,
                "change_pct": 6.0,
                "volume_ratio": 2.5,
                "data_timestamp": 1765700000,
            }
        },
        features={
            "600000": {
                "ma_fast": 10.6,
                "ma_slow": 10.2,
                "prev_ma_fast": 10.0,
                "prev_ma_slow": 10.1,
                "predicted_high": 10.8,
                "predicted_low": 10.2,
            }
        },
        predicted_by_code={"600000": {"open": 10.4, "high": 10.8, "low": 10.2, "close": 10.7}},
        target_date=target_date,
        note="p6-test",
    )
    return result.cycle_id


def test_normalize_bar_rejects_invalid_ohlc() -> None:
    assert normalize_bar(None) is None
    assert normalize_bar({"open": 10, "high": 9, "low": 9.5, "close": 10}) is None
    bar = normalize_bar({"open": 10, "high": 11, "low": 9.5, "close": 10.5, "pct_chg": 5.0})
    assert bar is not None
    assert bar["prev_close"] == pytest.approx(10.0)


def test_evidence_marks_unknown_as_unverified_not_false_alarm() -> None:
    record = record_shadow(
        "600000",
        signals=[
            MonitorSignal("600000", "price_move", "warning", 8.2, 8.0, "up", "up move"),
            MonitorSignal("600000", "unrecognized", "info", 1.0, None, "flat", "unknown"),
        ],
        prev_close=10.0,
        target_date="2026-12-13",
    )
    evidence = evaluate_signal_evidence(record, _bar())
    assert len(evidence.hits) == 1
    assert len(evidence.unverified) == 1
    assert "600000|price_move|up|warning" in evidence.hits

    settled = settle_outcome(
        record,
        _bar(),
        hit_signals=evidence.hits,
        unverified_signals=evidence.unverified,
    )
    review = replay_and_review([settled])
    assert review["signals"]["triggered"] == 2
    assert review["signals"]["evaluable"] == 1
    assert review["signals"]["unverified"] == 1
    assert review["signals"]["false_alarm"] == 0
    assert review["signals"]["hit_rate"] == 1.0


def test_exit_evidence_uses_high_low_touch_only() -> None:
    target = {"action": "reduce", "condition": "pred_target_take_profit",
              "dynamic_stop": 9.5, "dynamic_target": 10.8}
    assert evaluate_exit_evidence(target, _bar())["verified"] is True
    assert evaluate_exit_evidence(
        target, {**_bar(), "high": 10.7, "close": 10.6}
    )["verified"] is False

    stop = {"action": "exit", "condition": "stop_loss", "dynamic_stop": 10.2, "dynamic_target": None}
    assert evaluate_exit_evidence(stop, _bar())["verified"] is True
    assert evaluate_exit_evidence({"action": "hold", "condition": "none"}, _bar())["verified"] is None


def test_strict_t1_blocks_same_day_and_missing_bar_stays_pending() -> None:
    runtime = _runtime()
    cycle_id = _cycle(runtime, "2026-12-14")

    blocked = settle_due_cycles(
        runtime,
        provider=lambda code, day: _bar(),
        today=date(2026, 12, 14),
    )
    assert blocked["processed_cycles"] == 0
    assert len(runtime.pending_shadow_wrappers()) == 1

    allowed = settle_due_cycles(
        runtime,
        provider=lambda code, day: _bar(),
        today=date(2026, 12, 14),
        allow_same_day=True,
    )
    assert allowed["processed_cycles"] == 1
    assert allowed["settled_records"] == 1
    assert runtime.pending_shadow_wrappers() == []

    old_id = _cycle(runtime, "2026-12-13")
    missing = settle_due_cycles(
        runtime,
        provider=lambda code, day: None,
        today=date(2026, 12, 14),
    )
    assert missing["settled_records"] == 0
    assert any(e.get("error") == "actual_bar_missing" for e in missing["errors"])
    assert any(w.get("cycle_id") == old_id for w in runtime.pending_shadow_wrappers())
    assert cycle_id != old_id


def test_future_date_is_never_settled() -> None:
    runtime = _runtime()
    _cycle(runtime, "2026-12-15")
    result = settle_due_cycles(
        runtime,
        provider=lambda code, day: _bar(),
        today=date(2026, 12, 14),
        allow_same_day=True,
    )
    assert result["processed_cycles"] == 0
    assert len(runtime.pending_shadow_wrappers()) == 1


def test_schedule_settlement_gate() -> None:
    runtime = _runtime()
    _cycle(runtime, "2026-12-13")

    disabled = GlobalStrategyScheduleTask(
        runtime=runtime,
        input_provider=lambda: {"four_price_rows": [], "positions": []},
    )
    assert "settlement" not in disabled.run_once()

    enabled = GlobalStrategyScheduleTask(
        runtime=runtime,
        input_provider=lambda: {"four_price_rows": [], "positions": []},
        settlement_enabled=True,
    )
    # 注入固定 provider：调度内部默认 provider 会访问 DB，测试不依赖真实仓库。
    import src.services.quant.global_strategy_schedule as schedule_module

    original = schedule_module.DbActualBarProvider
    schedule_module.DbActualBarProvider = lambda: (lambda code, day: _bar())  # type: ignore[assignment]
    try:
        summary = enabled.run_once()
    finally:
        schedule_module.DbActualBarProvider = original
    assert summary["settlement"]["status"] == "ok"
    assert summary["settlement"]["settled_records"] >= 1


def test_api_settlements_run_endpoint() -> None:
    runtime = _runtime()
    _cycle(runtime, "2026-12-13")

    old_runtime = strategy_endpoint._RUNTIME
    old_provider = strategy_endpoint._BAR_PROVIDER
    strategy_endpoint._RUNTIME = runtime
    strategy_endpoint._BAR_PROVIDER = lambda code, day: _bar()  # type: ignore[assignment]
    try:
        app = FastAPI()
        app.include_router(strategy_endpoint.router, prefix="/api/v1/global-strategy")
        client = TestClient(app)
        response = client.post("/api/v1/global-strategy/settlements/run", json={})
        assert response.status_code == 200
        data = response.json()
        # 服务端保持 snake_case；前端 globalStrategy.ts 负责转 camelCase。
        assert data["settled_records"] == 1
        assert data["policy"]["strict_t1"] is True
        config = client.get("/api/v1/global-strategy/config").json()
        assert config["settlement"]["source"] == "stock_daily"
        assert config["settlement"]["unverified_not_counted_as_false_alarm"] is True
    finally:
        strategy_endpoint._RUNTIME = old_runtime
        strategy_endpoint._BAR_PROVIDER = old_provider
