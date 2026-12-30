# -*- coding: utf-8 -*-
"""Dynamic forecast routing contract tests (offline)."""
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import src.services.forecast_router as forecast_router_module
from api.v1.endpoints import analysis as analysis_endpoint
from api.v1.endpoints.analysis import forecast_klines
from api.v1.schemas.analysis import ForecastRequest
from src.services.forecast_router import (
    CAPACITY,
    COOLDOWN_SECONDS,
    MODE_ENGINE,
    MODE_KRONOS,
    MODE_RANDOM,
    ForecastRouter,
)


@pytest.fixture
def fresh_router() -> ForecastRouter:
    return ForecastRouter()


def test_strict_default_and_role_regime_policy(fresh_router, monkeypatch):
    monkeypatch.delenv("FORECAST_AUTO_ROUTE", raising=False)
    assert fresh_router.enabled() is False
    viewer = fresh_router.select(MODE_KRONOS, regime="trend_up", role="viewer", allow_kronos=False)
    assert viewer.mode == MODE_ENGINE
    assert MODE_KRONOS not in viewer.candidates
    admin = fresh_router.select(MODE_KRONOS, regime="trend_up", role="admin")
    assert admin.mode in (MODE_KRONOS, MODE_ENGINE)
    bear = fresh_router.select(MODE_KRONOS, regime="trend_down", role="manager")
    assert bear.mode in (MODE_ENGINE, MODE_RANDOM)


def test_load_awareness_skips_saturated_backend(fresh_router):
    for _ in range(4):
        assert fresh_router.acquire(MODE_ENGINE)
    try:
        decision = fresh_router.select(MODE_ENGINE, regime="range", role="viewer")
        assert decision.mode == MODE_RANDOM
    finally:
        for _ in range(4):
            fresh_router.release(MODE_ENGINE, True)


def test_circuit_breaker_excludes_failing_backend(fresh_router):
    for _ in range(3):
        assert fresh_router.acquire(MODE_KRONOS)
        fresh_router.release(MODE_KRONOS, False)
    decision = fresh_router.select(MODE_KRONOS, regime="trend_up", role="admin")
    assert decision.mode != MODE_KRONOS
    assert decision.probe is False
    assert fresh_router.stats()[MODE_KRONOS]["circuit_open"] is True
    assert fresh_router.acquire(MODE_KRONOS) is False

    for mode in (MODE_ENGINE, MODE_RANDOM):
        for _ in range(3):
            assert fresh_router.acquire(mode)
            fresh_router.release(mode, False)
    unavailable = fresh_router.select(MODE_KRONOS, regime="trend_up", role="admin")
    assert unavailable.probe is False
    assert "all_backends_unavailable" in unavailable.reasons
    assert all(not fresh_router.acquire(mode) for mode in (MODE_ENGINE, MODE_RANDOM, MODE_KRONOS))


def test_half_open_probe_waits_for_cooldown_and_limits_concurrency(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(
        forecast_router_module,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0]),
    )
    routed = ForecastRouter()
    for _ in range(3):
        assert routed.acquire(MODE_ENGINE)
        routed.release(MODE_ENGINE, False)

    assert routed.acquire(MODE_ENGINE) is False
    assert routed.select(MODE_ENGINE, regime=None).probe is False

    clock[0] += COOLDOWN_SECONDS + 0.01
    decision = routed.select(MODE_ENGINE, regime=None)
    assert decision.mode == MODE_ENGINE
    assert decision.probe is True
    assert routed.acquire(MODE_ENGINE) is True
    assert routed.acquire(MODE_ENGINE) is False
    routed.release(MODE_ENGINE, True)
    assert routed.stats()[MODE_ENGINE]["circuit_open"] is False
    assert routed.stats()[MODE_ENGINE]["failures"] == 0


def test_pre_breaker_success_does_not_cancel_active_cooldown(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(
        forecast_router_module,
        "time",
        SimpleNamespace(monotonic=lambda: clock[0]),
    )
    routed = ForecastRouter()
    assert routed.acquire(MODE_ENGINE)  # request remains in flight across breaker opening
    for _ in range(3):
        assert routed.acquire(MODE_ENGINE)
        routed.release(MODE_ENGINE, False)

    assert routed.stats()[MODE_ENGINE]["circuit_open"] is True
    routed.release(MODE_ENGINE, True)
    assert routed.stats()[MODE_ENGINE]["circuit_open"] is True
    assert routed.acquire(MODE_ENGINE) is False


def test_concurrent_acquire_never_exceeds_capacity(fresh_router):
    ready = threading.Barrier(12)
    decided = threading.Barrier(13)
    release_now = threading.Event()
    successes = []
    lock = threading.Lock()

    def worker():
        ready.wait()
        ok = fresh_router.acquire(MODE_ENGINE)
        with lock:
            successes.append(ok)
        decided.wait()
        release_now.wait()
        if ok:
            fresh_router.release(MODE_ENGINE, True)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for thread in threads:
        thread.start()
    decided.wait()
    release_now.set()
    for thread in threads:
        thread.join()
    assert sum(successes) == CAPACITY[MODE_ENGINE]


def test_auto_route_fails_over_and_exposes_decision(monkeypatch):
    monkeypatch.setenv("FORECAST_AUTO_ROUTE", "true")
    monkeypatch.setenv("FORECAST_ENGINE_MODE", MODE_ENGINE)
    from src.services import forecast_router as fr

    monkeypatch.setattr(fr.router, "select", lambda *a, **k: fr.RouteDecision(
        MODE_ENGINE, [MODE_ENGINE, MODE_RANDOM], role="viewer", regime="range"))
    monkeypatch.setattr(fr, "resolve_route_regime", lambda code: "range")
    success = {"success": True, "stock_code": "600519", "model_type": "engine-v3"}
    monkeypatch.setattr("api.v1.endpoints.analysis._sync_forecast_to_pool", lambda *a, **k: None)
    http_request = SimpleNamespace(state=SimpleNamespace(platform_user=SimpleNamespace(role="viewer")))
    payload = ForecastRequest(stock_code="600519", fast_only=True)
    with patch("src.services.kronos.deterministic.deterministic_forecast",
               side_effect=RuntimeError("engine down")), \
         patch("src.services.kronos.deterministic.fallback_forecast", return_value=success):
        response = asyncio.run(forecast_klines(http_request=http_request, request=payload))
    assert response.success is True
    assert response.routing["failover"] is True
    assert [a["mode"] for a in response.routing["attempts"]] == [MODE_ENGINE, MODE_RANDOM]


@pytest.mark.parametrize("cancel_request", [False, True])
def test_timed_out_or_cancelled_forecast_keeps_capacity_until_executor_finishes(
    monkeypatch, cancel_request: bool,
):
    from src.services import forecast_router as fr
    from src.services.kronos import deterministic

    active_router = ForecastRouter()
    monkeypatch.setattr(fr, "router", active_router)
    monkeypatch.setenv("FORECAST_AUTO_ROUTE", "true")
    monkeypatch.setenv("FORECAST_ENGINE_MODE", MODE_ENGINE)
    monkeypatch.setattr(fr, "resolve_route_regime", lambda _code: "range")
    monkeypatch.setattr(
        active_router,
        "select",
        lambda *_args, **_kwargs: fr.RouteDecision(MODE_ENGINE, [MODE_ENGINE], regime="range"),
    )
    monkeypatch.setattr(analysis_endpoint, "_FORECAST_TIMEOUT_S", 0.2)

    slow_started = threading.Event()
    release_slow = threading.Event()
    slow_finished = threading.Event()
    capacity_released = threading.Event()
    original_release = active_router.release

    def observed_release(mode: str, success: bool) -> None:
        original_release(mode, success)
        capacity_released.set()

    def slow_forecast(**_kwargs):
        slow_started.set()
        release_slow.wait(timeout=5)
        slow_finished.set()
        return {"success": True, "stock_code": "600519", "model_type": "engine-v3"}

    monkeypatch.setattr(active_router, "release", observed_release)
    monkeypatch.setattr(deterministic, "deterministic_forecast", slow_forecast)
    request = SimpleNamespace(
        state=SimpleNamespace(platform_user=SimpleNamespace(role="admin")),
    )
    payload = ForecastRequest(stock_code="600519", fast_only=True)

    async def scenario():
        forecast_task = asyncio.create_task(forecast_klines(http_request=request, request=payload))
        started = await asyncio.to_thread(slow_started.wait, 5)
        if cancel_request:
            forecast_task.cancel()
            try:
                await forecast_task
            except asyncio.CancelledError:
                cancelled = True
            else:
                cancelled = False
            response = None
        else:
            cancelled = False
            response = await asyncio.wait_for(forecast_task, timeout=3)
        in_flight_at_exit = active_router.stats()[MODE_ENGINE]["in_flight"]
        released_before_worker_exit = capacity_released.is_set() and not slow_finished.is_set()
        release_slow.set()
        worker_exited = await asyncio.to_thread(slow_finished.wait, 3)
        release_seen = await asyncio.to_thread(capacity_released.wait, 3)
        final_in_flight = active_router.stats()[MODE_ENGINE]["in_flight"]
        return (
            started,
            cancelled,
            response,
            in_flight_at_exit,
            released_before_worker_exit,
            worker_exited,
            release_seen,
            final_in_flight,
        )

    try:
        (
            started,
            cancelled,
            response,
            in_flight_at_exit,
            released_before_worker_exit,
            worker_exited,
            release_seen,
            final_in_flight,
        ) = asyncio.run(scenario())
    finally:
        release_slow.set()

    assert started
    assert cancelled is cancel_request
    if cancel_request:
        assert response is None
    else:
        assert response is not None and response.success is False
        assert "超时" in (response.error or "")
    assert in_flight_at_exit == 1
    assert not released_before_worker_exit
    assert worker_exited and release_seen
    assert final_in_flight == 0
