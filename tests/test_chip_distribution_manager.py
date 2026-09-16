# -*- coding: utf-8 -*-
"""Regression tests for chip distribution provider fallback."""

from types import SimpleNamespace
from unittest.mock import patch

from data_provider.base import DataFetcherManager
from data_provider.realtime_types import ChipDistribution, get_chip_circuit_breaker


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


def test_manager_skips_local_kline_record_when_estimate_unavailable():
    """本地K线不足导致估算失败时不得伪造 fallback 记录，仍然返回 None。"""
    get_chip_circuit_breaker().reset()
    failing_fetcher = _FailingChipFetcher("AkshareFetcher", 0, RuntimeError("RemoteDisconnected"))
    manager = DataFetcherManager(fetchers=[failing_fetcher])

    with patch.object(manager, "_estimate_chip_from_local_kline", return_value=None):
        chip, diagnostics, flow_events = _run_with_chip_diagnostics(manager)

    assert chip is None
    provider_runs = diagnostics["provider_runs"]
    assert [run["provider"] for run in provider_runs] == ["AkshareFetcher"]
    assert provider_runs[0]["success"] is False


def test_akshare_chip_call_returns_quickly_when_upstream_hangs():
    """BUG 回归：上游挂死时筹码调用必须在硬超时内返回。

    历史故障是 ThreadPoolExecutor 的 with 退出时 shutdown(wait=True) 阻塞在卡死线程上，
    导致单次调用实际阻塞 2758 秒。
    """
    import sys
    import time as _time
    import types

    import data_provider.akshare_fetcher as ak_module
    from data_provider.akshare_fetcher import AkshareFetcher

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


def test_akshare_chip_call_maps_stock_cyq_em_columns_and_units():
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
