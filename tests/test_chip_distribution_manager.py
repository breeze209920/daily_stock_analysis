# -*- coding: utf-8 -*-
"""Regression tests for chip distribution provider fallback."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from data_provider.base import DataFetcherManager
from data_provider.realtime_types import ChipDistribution, get_chip_circuit_breaker


@pytest.fixture
def enable_remote_chip(monkeypatch):
    """真实 stock_cyq_em 远程路径默认禁用（mini_racer/V8 原生崩溃治理），测试显式开启。"""
    monkeypatch.setenv("AKSHARE_CHIP_REMOTE_ENABLED", "1")


class _ChipFetcher:
    def __init__(self, name: str, priority: int, result):
        self.name = name
        self.priority = priority
        self._result = result
        self.calls = 0

    def get_chip_distribution(self, stock_code: str):
        self.calls += 1
        return self._result


class _FailingChipFetcher(_ChipFetcher):
    def __init__(self, name: str, priority: int, error: Exception):
        super().__init__(name, priority, None)
        self._error = error

    def get_chip_distribution(self, stock_code: str):
        self.calls += 1
        raise self._error


def _run_with_chip_diagnostics(manager: DataFetcherManager):
    from src.services.run_diagnostics import (
        activate_run_diagnostic_context,
        current_diagnostic_snapshot,
        reset_run_diagnostic_context,
    )

    flow_events = []
    token = activate_run_diagnostic_context(
        trace_id="trace-chip",
        task_id="task-chip",
        query_id="query-chip",
        stock_code="600519",
        trigger_source="api",
        event_sink=flow_events.append,
    )
    try:
        with patch("src.config.get_config", return_value=SimpleNamespace(enable_chip_distribution=True)):
            chip = manager.get_chip_distribution("600519")
        diagnostics = current_diagnostic_snapshot()
    finally:
        reset_run_diagnostic_context(token)
    return chip, diagnostics, flow_events


def test_manager_skips_placeholder_chip_distribution_and_tries_next_fetcher():
    get_chip_circuit_breaker().reset()
    empty_chip = ChipDistribution(code="600519")
    valid_chip = ChipDistribution(
        code="600519",
        profit_ratio=0.61,
        avg_cost=12.3,
        concentration_90=0.13,
    )
    manager = DataFetcherManager(
        fetchers=[
            _ChipFetcher("EmptyFetcher", 0, empty_chip),
            _ChipFetcher("ValidFetcher", 1, valid_chip),
        ]
    )

    chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is valid_chip
    assert diagnostics is not None
    provider_runs = diagnostics["provider_runs"]
    assert [run["data_type"] for run in provider_runs] == ["chip", "chip"]
    assert [run["success"] for run in provider_runs] == [False, True]
    assert provider_runs[0]["fallback_to"] == "ValidFetcher"
    assert provider_runs[0]["record_count"] == 0
    assert provider_runs[1]["record_count"] == 1
    assert [event["type"] for event in flow_events] == [
        "provider_run_started",
        "provider_run",
        "provider_run_started",
        "provider_run",
    ]
    assert flow_events[0]["node_id"] == flow_events[1]["node_id"]
    assert flow_events[2]["node_id"] == flow_events[3]["node_id"]
    assert flow_events[0]["node_id"] == "provider_chip_emptyfetcher_1"
    assert flow_events[2]["node_id"] == "provider_chip_validfetcher_2"


def test_manager_accepts_zero_concentration_chip_distribution():
    get_chip_circuit_breaker().reset()
    zero_concentration_chip = ChipDistribution(
        code="600519",
        profit_ratio=0.61,
        avg_cost=12.3,
        concentration_90=0.0,
        concentration_70=0.0,
    )
    fallback_chip = ChipDistribution(
        code="600519",
        profit_ratio=0.62,
        avg_cost=12.5,
        concentration_90=0.13,
    )
    zero_fetcher = _ChipFetcher("ZeroConcentrationFetcher", 0, zero_concentration_chip)
    fallback_fetcher = _ChipFetcher("FallbackFetcher", 1, fallback_chip)
    manager = DataFetcherManager(fetchers=[zero_fetcher, fallback_fetcher])

    chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is zero_concentration_chip
    assert zero_fetcher.calls == 1
    assert fallback_fetcher.calls == 0
    assert diagnostics is not None
    assert len(diagnostics["provider_runs"]) == 1
    assert diagnostics["provider_runs"][0]["data_type"] == "chip"
    assert diagnostics["provider_runs"][0]["success"] is True
    assert [event["type"] for event in flow_events] == ["provider_run_started", "provider_run"]
    assert flow_events[0]["node_id"] == flow_events[1]["node_id"]


def test_manager_records_failed_chip_attempt_and_falls_back_to_next_fetcher():
    get_chip_circuit_breaker().reset()
    valid_chip = ChipDistribution(
        code="600519",
        profit_ratio=0.61,
        avg_cost=12.3,
        concentration_90=0.13,
    )
    failing_fetcher = _FailingChipFetcher("FailingFetcher", 0, RuntimeError("temporary chip failure"))
    fallback_fetcher = _ChipFetcher("FallbackFetcher", 1, valid_chip)
    manager = DataFetcherManager(fetchers=[failing_fetcher, fallback_fetcher])

    chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is valid_chip
    assert failing_fetcher.calls == 1
    assert fallback_fetcher.calls == 1
    assert diagnostics is not None
    provider_runs = diagnostics["provider_runs"]
    assert [run["provider"] for run in provider_runs] == ["FailingFetcher", "FallbackFetcher"]
    assert provider_runs[0]["success"] is False
    assert provider_runs[0]["error_type"] == "RuntimeError"
    assert provider_runs[0]["fallback_to"] == "FallbackFetcher"
    assert provider_runs[1]["success"] is True
    assert [event["type"] for event in flow_events] == [
        "provider_run_started",
        "provider_run",
        "provider_run_started",
        "provider_run",
    ]




def test_manager_records_local_kline_fallback_when_all_chip_sources_fail():
    """所有远端筹码源失败后走本地K线估算兜底时，必须补一条 fallback 诊断记录。

    否则运行诊断面板只显示远端源“失败”，与实际已拿到估算筹码不一致。
    """
    get_chip_circuit_breaker().reset()
    estimated_chip = ChipDistribution(
        code="600519",
        profit_ratio=0.484,
        avg_cost=90.05,
        concentration_90=0.096,
        source="estimated_from_kline",
    )
    failing_fetcher = _FailingChipFetcher("AkshareFetcher", 0, RuntimeError("RemoteDisconnected"))
    manager = DataFetcherManager(fetchers=[failing_fetcher])

    with patch.object(manager, "_estimate_chip_from_local_kline", return_value=estimated_chip) as estimate:
        chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is estimated_chip
    assert estimate.call_count == 1
    provider_runs = diagnostics["provider_runs"]
    assert [run["provider"] for run in provider_runs] == ["AkshareFetcher", "LocalKlineEstimate"]
    assert [run["success"] for run in provider_runs] == [False, True]
    assert provider_runs[1]["data_type"] == "chip"
    assert provider_runs[1]["fallback_from"] == "AkshareFetcher"
    assert provider_runs[1]["record_count"] == 1
    # 本地兜底是同步且极快的，只上报结果，因此没有配套的 provider_run_started
    assert [event["type"] for event in flow_events] == [
        "provider_run_started",
        "provider_run",
        "provider_run",
    ]
    assert flow_events[0]["node_id"] == flow_events[1]["node_id"] == "provider_chip_aksharefetcher_1"
    assert flow_events[2]["node_id"] == "provider_chip_localklineestimate_2"


def test_manager_records_estimate_failure_without_faking_success():
    """本地K线不足导致估算失败时：如实记录一条估算失败，绝不伪造成功/降级记录。

    兜底失败同样要可见，否则运行拓扑里只剩「远端失败」，看不出估算为何也没产出。
    """
    get_chip_circuit_breaker().reset()
    failing_fetcher = _FailingChipFetcher("AkshareFetcher", 0, RuntimeError("RemoteDisconnected"))
    manager = DataFetcherManager(fetchers=[failing_fetcher])

    with patch.object(manager, "_estimate_chip_from_local_kline", return_value=None):
        chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is None
    provider_runs = diagnostics["provider_runs"]
    assert [run["provider"] for run in provider_runs] == ["AkshareFetcher", "LocalKlineEstimate"]
    assert provider_runs[0]["success"] is False
    assert provider_runs[1]["success"] is False
    assert provider_runs[1]["error_type"] == "estimate_failed"
    assert provider_runs[1]["fallback_from"] == "AkshareFetcher"


def test_akshare_chip_call_returns_quickly_when_upstream_hangs(enable_remote_chip):
    """BUG 回归：上游挂死时筹码调用必须在硬超时内返回。

    历史故障是 ThreadPoolExecutor 的 with 退出时 shutdown(wait=True) 阻塞在卡死线程上，
    导致单次调用实际阻塞 2758 秒。
    """
    import sys
    import time as _time
    import types

    import data_provider.akshare_fetcher as ak_module
    from data_provider.akshare_fetcher import AkshareFetcher
    from data_provider.realtime_types import get_chip_circuit_breaker

    # 硬超时会被上报为一次传输层失败，先重置，避免污染同文件/后续文件的熔断状态
    get_chip_circuit_breaker().reset()

    def _hanging_cyq(symbol: str, **kwargs):
        _time.sleep(3)
        raise RuntimeError("upstream finally responded")

    stub_akshare = types.ModuleType("akshare")
    stub_akshare.stock_cyq_em = _hanging_cyq

    fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
    with patch.dict(sys.modules, {"akshare": stub_akshare}), patch.object(
        ak_module, "_AKSHARE_CHIP_CALL_TIMEOUT", 0.3
    ):
        started = _time.time()
        chip = fetcher.get_chip_distribution("600519")
        elapsed = _time.time() - started

    assert chip is None
    assert elapsed < 1.5, f"筹码调用未被硬超时约束，实际耗时 {elapsed:.2f}s"
    get_chip_circuit_breaker().reset()


def test_akshare_chip_transport_failure_trips_chip_circuit_breaker(enable_remote_chip):
    """回归：筹码接口的传输层失败必须计入筹码熔断器。

    历史故障：ak.stock_cyq_em 的风控异常（RemoteDisconnected / 硬超时）被
    get_chip_distribution 吞成 None 返回，DataFetcherManager 拿不到异常，只能调用
    record_inconclusive——而它在 CLOSED 态是空操作，于是熔断器永远触发不了，
    每次筹码请求都要白等一整个硬超时（约 3.1s）才降级回本地估算。
    """
    import sys
    import types

    from data_provider.akshare_fetcher import AkshareFetcher
    from data_provider.realtime_types import get_chip_circuit_breaker

    breaker = get_chip_circuit_breaker()
    breaker.reset()
    try:
        def _reject(symbol: str, **kwargs):
            raise RuntimeError("RemoteDisconnected: Remote end closed connection without response")

        stub_akshare = types.ModuleType("akshare")
        stub_akshare.stock_cyq_em = _reject

        fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
        with patch.dict(sys.modules, {"akshare": stub_akshare}), patch(
            "data_provider.akshare_fetcher.time.sleep", lambda *_: None
        ):
            assert fetcher.get_chip_distribution("600519") is None
            assert fetcher.get_chip_distribution("600520") is None

        # 筹码熔断器默认 failure_threshold=2：连续两次传输层失败后应熔断该数据源
        assert breaker.is_available("akshare_chip") is False
    finally:
        breaker.reset()


def test_manager_skips_remote_chip_source_when_breaker_open():
    """熔断开启后应直接走本地K线估算，不再触碰远端筹码源（保证快速降级）。"""
    from data_provider.realtime_types import get_chip_circuit_breaker

    breaker = get_chip_circuit_breaker()
    breaker.reset()
    try:
        breaker.record_failure("akshare_chip", "RemoteDisconnected")
        breaker.record_failure("akshare_chip", "RemoteDisconnected")
        assert breaker.is_available("akshare_chip") is False

        remote = _ChipFetcher("AkshareFetcher", 0, result=None)
        manager = DataFetcherManager(fetchers=[remote])
        estimated_chip = ChipDistribution(
            code="600519",
            profit_ratio=0.484,
            avg_cost=90.05,
            concentration_90=0.096,
            source="estimated_from_kline",
        )

        with patch.object(manager, "_estimate_chip_from_local_kline", return_value=estimated_chip):
            chip, diagnostics, _flow_events = _run_with_chip_diagnostics(manager)

        # 远端数据源被熔断跳过：一次都没有被调用
        assert remote.calls == 0
        assert chip is estimated_chip
        assert [run["provider"] for run in diagnostics["provider_runs"]] == ["LocalKlineEstimate"]
        assert diagnostics["provider_runs"][0]["success"] is True
    finally:
        breaker.reset()


def test_local_estimate_reason_reports_actual_bar_count_for_new_listings():
    """新股（本地日线仅 4 根）必须报出真实根数，而不是笼统的「0 根」。"""
    manager = DataFetcherManager(fetchers=[_ChipFetcher("StubFetcher", 0, None)])
    four = ([1.0, 1.1, 1.2, 1.3], [1.0, 1.1, 1.2, 1.3], [1.0, 1.1, 1.2, 1.3], [1.0, 1.1, 1.2, 1.3], [1.0] * 4, [None] * 4)

    with patch.object(DataFetcherManager, "_load_local_daily_bars", return_value=four):
        reason: dict = {}
        chip = manager._estimate_chip_from_local_kline("920201", reason_out=reason)

    assert chip is None
    assert "4 根" in reason["reason"]
    assert "≥5" in reason["reason"]


def test_local_estimate_reason_distinguishes_missing_data_from_short_history():
    """仓库完全没有该股时，原因文案应与「有数据但太少」区分开。"""
    manager = DataFetcherManager(fetchers=[_ChipFetcher("StubFetcher", 0, None)])

    with patch.object(DataFetcherManager, "_load_local_daily_bars", return_value=None):
        reason: dict = {}
        chip = manager._estimate_chip_from_local_kline("999999", reason_out=reason)

    assert chip is None
    assert "无该股数据" in reason["reason"]


def _synthetic_daily_bars(count: int):
    """构造一段单调上行的日线，保证 CYQ 估算可用。"""
    closes = [10.0 + i * 0.05 for i in range(count)]
    return (
        [c - 0.02 for c in closes],
        closes,
        [c + 0.06 for c in closes],
        [c - 0.06 for c in closes],
        [10000.0 + i for i in range(count)],
        [0.02] * count,
    )


def test_local_estimate_flags_low_sample_in_description():
    """日线不足 60 根时，估算描述必须带样本量提示（前端据此显示「⚠样本少」）。"""
    manager = DataFetcherManager(fetchers=[_ChipFetcher("StubFetcher", 0, None)])

    with patch.object(DataFetcherManager, "_load_local_daily_bars", return_value=_synthetic_daily_bars(10)):
        chip = manager._estimate_chip_from_local_kline("600519")

    assert chip is not None
    assert "样本偏少" in chip.main_force_desc
    assert "仅 10 根日线" in chip.main_force_desc


def test_local_estimate_omits_sample_flag_once_history_is_sufficient():
    """日线达到 60 根后不再追加样本量提示（阈值边界 60）。"""
    manager = DataFetcherManager(fetchers=[_ChipFetcher("StubFetcher", 0, None)])

    with patch.object(DataFetcherManager, "_load_local_daily_bars", return_value=_synthetic_daily_bars(60)):
        chip = manager._estimate_chip_from_local_kline("600519")

    assert chip is not None
    assert "样本偏少" not in chip.main_force_desc
    assert chip.main_force_desc.endswith("动向中性")


def test_akshare_chip_call_maps_stock_cyq_em_columns_and_units(enable_remote_chip):
    """对齐校验：ak.stock_cyq_em 中文列名 -> ChipDistribution 字段及量纲。

    akshare 的 benefitPart / concentration 均为 0~1 占比（源自东财 CYQCalculator
    的 below/totalChips 与 (高-低)/(高+低)），因此获利比例不能按百分数二次换算。
    """
    import sys
    import types

    import pandas as pd

    from data_provider.akshare_fetcher import AkshareFetcher

    frame = pd.DataFrame(
        [
            {
                "日期": "2026-09-11",
                "获利比例": 0.400,
                "平均成本": 88.00,
                "90成本-低": 80.00,
                "90成本-高": 96.00,
                "90集中度": 0.091,
                "70成本-低": 83.00,
                "70成本-高": 93.00,
                "70集中度": 0.061,
            },
            {
                "日期": "2026-09-12",
                "获利比例": 0.484,
                "平均成本": 87.40,
                "90成本-低": 79.50,
                "90成本-高": 95.20,
                "90集中度": 0.096,
                "70成本-低": 82.60,
                "70成本-高": 92.40,
                "70集中度": 0.064,
            },
        ]
    )

    stub_akshare = types.ModuleType("akshare")
    stub_akshare.stock_cyq_em = lambda symbol, **kwargs: frame

    fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
    with patch.dict(sys.modules, {"akshare": stub_akshare}):
        chip = fetcher.get_chip_distribution("600519")

    assert chip is not None
    assert chip.code == "600519"
    assert chip.date == "2026-09-12"
    assert chip.profit_ratio == 0.484
    assert chip.avg_cost == 87.40
    assert chip.concentration_90 == 0.096
    assert chip.concentration_70 == 0.064
    # 成本下移 0.68% + 获利扩大 8.4pct -> 应判为吸筹
    # （此前 _safe_ratio 误把 0~1 占比再除 100，该分支永远不可达）
    assert chip.main_force_trend == "accumulating"


def test_akshare_chip_calls_are_serialized_across_threads(enable_remote_chip):
    """回归：ak.stock_cyq_em 内部初始化 py_mini_racer(V8)，并发调用会 SIGSEGV。

    2026-11-17 20:47:49 线上 full-cycle 进程两个线程同时进入该接口，
    直接在 py_mini_racer.py:__init__ 段错误退出。这里用并发计数验证：
    4 个线程同时请求筹码时，任一时刻进入真实接口的线程数必须恒为 1，
    且 4 次调用都真正走到了接口（否则断言会退化成空转）。
    """
    import sys
    import threading
    import time as _time
    import types

    from data_provider.akshare_fetcher import AkshareFetcher
    from data_provider.realtime_types import get_chip_circuit_breaker

    breaker = get_chip_circuit_breaker()
    breaker.reset()

    active = 0
    max_active = 0
    calls = 0
    guard = threading.Lock()

    def _slow_cyq(symbol: str, **kwargs):
        nonlocal active, max_active, calls
        with guard:
            active += 1
            calls += 1
            max_active = max(max_active, active)
        _time.sleep(0.15)
        with guard:
            active -= 1
        raise RuntimeError("stub: no chip data")

    stub_akshare = types.ModuleType("akshare")
    stub_akshare.stock_cyq_em = _slow_cyq

    fetcher = AkshareFetcher(sleep_min=0.0, sleep_max=0.0)
    codes = ["600519", "600520", "600521", "600522"]
    barrier = threading.Barrier(len(codes))

    def _request(code: str) -> None:
        barrier.wait(timeout=5)
        fetcher.get_chip_distribution(code)

    threads = [threading.Thread(target=_request, args=(c,)) for c in codes]
    try:
        with patch.dict(sys.modules, {"akshare": stub_akshare}):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
    finally:
        breaker.reset()

    assert calls == len(codes), f"并非所有请求都走到了真实接口，calls={calls}"
    assert max_active == 1, f"stock_cyq_em 被并发调用，最大并发 {max_active}"
