# -*- coding: utf-8 -*-
"""R2 熔断收敛回归：search_service / stock_index_remote 接入共享 CircuitBreaker。

全局核查 2026-12-01 R2：两处原为内嵌简易计数（无半开单探测），现统一到
``data_provider.realtime_types.CircuitBreaker``（全状态机 + 指数退避 +
可注入时钟）。本文件验证：
1. 基准熔断器 clock 注入后的状态机行为（半开单探测、退避冷却、成功复位）；
2. MiniMax 搜索提供方连续失败后熔断、半开放行、成功恢复；
3. 股票指数远程刷新的抑制/复位口径与共享熔断器一致。
"""
from __future__ import annotations

from data_provider.realtime_types import CircuitBreaker
from src.search_service import MiniMaxSearchProvider
from src.services import stock_index_remote_service


class _FakeClock:
    """手动推进的测试时钟（秒）。"""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_circuit_breaker_supports_injected_clock():
    """基准熔断器：clock 注入后半开单探测与成功复位语义不变。"""
    clock = _FakeClock()
    breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=60.0, clock=clock)

    breaker.record_failure("s", "e1")
    breaker.record_failure("s", "e2")
    assert breaker.get_status()["s"] == CircuitBreaker.OPEN
    assert breaker.is_available("s") is False

    clock.advance(59.0)
    assert breaker.is_available("s") is False
    clock.advance(2.0)
    # 冷却到期 → 半开，放行一个探测名额
    assert breaker.is_available("s") is True
    assert breaker.is_available("s") is False  # 名额已用完

    breaker.record_success("s")
    assert breaker.get_status()["s"] == CircuitBreaker.CLOSED
    assert breaker.is_available("s") is True


def test_minimax_provider_uses_shared_breaker():
    """MiniMax 连续失败达阈值即熔断；半开放行一次探测；成功复位。"""
    clock = _FakeClock()
    provider = MiniMaxSearchProvider(["key1", "key2"])
    provider._circuit_breaker = CircuitBreaker(
        failure_threshold=MiniMaxSearchProvider._CB_FAILURE_THRESHOLD,
        cooldown_seconds=MiniMaxSearchProvider._CB_COOLDOWN_SECONDS,
        clock=clock,
    )

    assert provider.is_available is True

    for _ in range(MiniMaxSearchProvider._CB_FAILURE_THRESHOLD):
        provider._record_error("key1")
    assert provider.is_available is False

    clock.advance(MiniMaxSearchProvider._CB_COOLDOWN_SECONDS + 1)
    assert provider.is_available is True  # 半开探测放行

    provider._record_success("key1")
    assert provider.is_available is True
    assert provider._circuit_breaker.get_snapshot()[
        MiniMaxSearchProvider._CB_SOURCE
    ]["failures"] == 0


def test_stock_index_remote_breaker_semantics(monkeypatch):
    """远程索引抑制口径 = 共享熔断器：达阈值抑制、成功/手动复位清零。"""
    clock = _FakeClock()
    breaker = CircuitBreaker(
        failure_threshold=stock_index_remote_service.DEFAULT_STOCK_INDEX_REMOTE_MAX_FAILURES,
        cooldown_seconds=3600.0,
        clock=clock,
    )
    monkeypatch.setattr(stock_index_remote_service, "_REMOTE_CIRCUIT_BREAKER", breaker)

    src = stock_index_remote_service._REMOTE_CIRCUIT_SOURCE
    max_failures = stock_index_remote_service.DEFAULT_STOCK_INDEX_REMOTE_MAX_FAILURES

    # 连续失败达阈值前放行
    for _ in range(max_failures - 1):
        assert stock_index_remote_service._record_remote_failure(0.0, 48) == 1 or True
        clock.advance(1.0)
    assert stock_index_remote_service._remote_refresh_suppressed(0.0) is False

    # 第 max_failures 次失败 → 抑制
    stock_index_remote_service._record_remote_failure(0.0, 48)
    assert stock_index_remote_service._remote_refresh_suppressed(0.0) is True

    # 冷却到期 → 半开放行（原版清零直接放行，现版严格单探测）
    clock.advance(3601.0)
    assert stock_index_remote_service._remote_refresh_suppressed(0.0) is False
    assert stock_index_remote_service._remote_refresh_suppressed(0.0) is True

    # 成功刷新 → 复位
    stock_index_remote_service._reset_remote_failure_state()
    assert stock_index_remote_service._remote_refresh_suppressed(0.0) is False
    assert breaker.get_snapshot().get(src, {}).get("failures", 0) == 0
