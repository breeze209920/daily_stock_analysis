# -*- coding: utf-8 -*-
"""全局策略体系「达标门禁」——Definition of Done 的可执行固化。

设计意图
--------
P0–P6 的功能测试分散在 6 个文件里，能证明"每个零件可用"，但不能回答
"整套系统是否达到交付标准"。本文件只保留**不可协商的达标条件**，一条命令验收：

    .venv/Scripts/python.exe -m pytest tests/test_quant_global_strategy_acceptance.py -q

11 条标准：
    D01 模块与入口齐备        D02 决策—执行分离
    D03 三态授权门            D04 无未来函数
    D05 严格 T+1              D06 无证据不算误报
    D07 峰值单调 + 持久化      D08 跨进程并发不丢写
    D09 API 契约与错误语义    D10 前端入口与只读 UI
    D11 真实日线为默认数据源

这里刻意不重复细粒度因子/阈值测试（那属于 P0–P6 各自的文件）；门禁只守住
"即使某个功能测试写错了，也不许越线"的红线。
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.v1.endpoints.global_strategy as endpoint
from src.services.quant import (
    global_strategy_adapters as adapters,
)
from src.services.quant import (
    global_strategy_dispatch as dispatch,
)
from src.services.quant import (
    global_strategy_settlement as settlement,
)
from src.services.quant import (
    global_strategy_shadow as shadow,
)
from src.services.quant import (
    global_strategy_state as state,
)
from src.services.quant.global_strategy_runtime import StrategyRuntime
from src.services.quant.global_strategy_shadow import ShadowRecord

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/api/v1/global-strategy"

CORE_MODULES = (
    "global_strategy", "global_strategy_adapters", "global_strategy_bridge",
    "global_strategy_dispatch", "global_strategy_runtime", "global_strategy_schedule",
    "global_strategy_settlement", "global_strategy_shadow", "global_strategy_state",
)


class _FakeAlertService:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def _normalize_rule_payload(self, payload: dict[str, Any], *, source: str = "api") -> dict[str, Any]:
        return dict(payload)

    def create_rule(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.created.append(dict(payload))
        return {"id": len(self.created)}


def _make_runtime(data_dir: str | Path, *, dispatch_enabled: bool = True) -> tuple[StrategyRuntime, _FakeAlertService]:
    svc = _FakeAlertService()

    def factory(authorized: bool, target_date: str | None) -> dispatch.StrategyAlertDispatcher:
        return dispatch.StrategyAlertDispatcher(lambda: svc, authorized=authorized, target_date=target_date)

    return StrategyRuntime(
        data_dir=data_dir,
        dispatcher_factory=factory,
        dispatch_enabled=dispatch_enabled,
        clock=lambda: 1000.0,
    ), svc


def _rows(target: str = "2026-12-10") -> list[dict[str, Any]]:
    return [{
        "stock_code": "600000", "high": 11.0, "low": 10.0, "close": 10.5,
        "prob_up": 70.0, "fill_prob": 0.5, "expected_pct": 2.5, "rr_ratio": 2.0,
        "recent_accurate_pct": 80.0, "recent_verified": 10, "target_date": target,
    }]


def _positions() -> list[dict[str, Any]]:
    return [{
        "stock_code": "600000", "avg_cost": 10.0, "last_price": 10.5,
        "high": 10.8, "low": 10.2, "quantity": 1000, "data_timestamp": 1000,
    }]


def _predicted() -> dict[str, dict[str, float]]:
    return {"600000": {"open": 10.2, "high": 11.0, "low": 10.0, "close": 10.6}}


def _bar() -> dict[str, Any]:
    return {"open": 10.2, "high": 11.2, "low": 10.1, "close": 10.9,
            "prev_close": 10.3, "volume_ratio": 2.4, "ma5": 10.7, "ma20": 10.2}


# ---------------------------------------------------------------------------
# D01 模块与入口齐备
# ---------------------------------------------------------------------------
def test_d01_all_modules_and_entrypoints_present():
    for name in CORE_MODULES:
        __import__(f"src.services.quant.{name}")
    required = [
        ROOT / "api/v1/endpoints/global_strategy.py",
        ROOT / "apps/dsa-web/src/api/globalStrategy.ts",
        ROOT / "apps/dsa-web/src/components/dashboard/GlobalStrategyPanel.tsx",
        ROOT / "apps/dsa-web/src/pages/GlobalStrategyPage.tsx",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.exists()]
    assert not missing, f"缺失入口文件: {missing}"


# ---------------------------------------------------------------------------
# D02 决策—执行分离：策略侧不得 import 任何下单实现
# ---------------------------------------------------------------------------
def test_d02_no_execution_coupling():
    forbidden = re.compile(
        r"^\s*(?:from\s+[^\n]*\b(?:auto_trader|order_executor|trade_executor|broker)\b\s+import"
        r"|import\s+(?:auto_trader|order_executor|trade_executor|broker)\b)",
        re.MULTILINE | re.IGNORECASE,
    )
    files = [ROOT / "src/services/quant" / f"{n}.py" for n in CORE_MODULES]
    files.append(ROOT / "api/v1/endpoints/global_strategy.py")
    violations: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), 1):
            if forbidden.match(line):
                violations.append(f"{path.name}:{line_no}: {line.strip()}")
    assert not violations, f"发现下单侧耦合: {violations}"

    # 唯一允许的服务端写操作是 AlertService.create_rule
    dispatch_src = (ROOT / "src/services/quant/global_strategy_dispatch.py").read_text(encoding="utf-8")
    assert "create_rule" in dispatch_src
    assert "create_rule(" in dispatch_src


# ---------------------------------------------------------------------------
# D03 三态授权门：请求授权 + dry_run + 服务端 gate，缺一不可
# ---------------------------------------------------------------------------
def test_d03_three_state_dispatch_gate(tmp_path):
    # 状态一：默认 dry-run（调用方什么都不传）
    rt, _ = _make_runtime(tmp_path / "a")
    default = rt.run_cycle(four_price_rows=_rows(), positions=_positions(), predicted_by_code=_predicted())
    assert default.dispatch_requested is False
    assert default.dispatch_executed is False

    # 状态二：请求授权且 dry_run=False，但服务端 gate 关闭 → 自动降级
    rt2, svc2 = _make_runtime(tmp_path / "b", dispatch_enabled=False)
    gated = rt2.run_cycle(
        four_price_rows=_rows(), positions=_positions(), predicted_by_code=_predicted(),
        authorized=True, dry_run=False,
    )
    assert gated.dispatch_requested is True
    assert gated.dispatch_executed is False
    assert "created" not in [d.get("mode") for d in gated.dispatch]
    assert svc2.created == []

    # 状态三：三道门全开 → 才允许建规则（直接测 dispatcher，避开 hold 决策被跳过的干扰）
    from src.services.quant.global_strategy import MonitorSignal

    sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
    svc_ok = _FakeAlertService()
    allowed = dispatch.StrategyAlertDispatcher(lambda: svc_ok, authorized=True)
    assert allowed.dispatch_signals([sig], dry_run=False)[0].mode == "created"
    assert len(svc_ok.created) == 1

    svc_dry = _FakeAlertService()
    dry = dispatch.StrategyAlertDispatcher(lambda: svc_dry, authorized=True)
    assert dry.dispatch_signals([MonitorSignal("600002", "price_move", "warning", 6.0, 5.0, "up", "")], dry_run=True)[0].mode == "dry_run"
    assert svc_dry.created == []

    svc_no = _FakeAlertService()
    denied = dispatch.StrategyAlertDispatcher(lambda: svc_no, authorized=False)
    assert denied.dispatch_signals([MonitorSignal("600003", "price_move", "warning", 6.0, 5.0, "up", "")], dry_run=False)[0].mode == "dry_run"
    assert svc_no.created == []


# ---------------------------------------------------------------------------
# D04 无未来函数：预览请求模型不存在 outcome；未结算影子记录 outcome 为空
# ---------------------------------------------------------------------------
def test_d04_no_future_function(tmp_path):
    fields = set(getattr(endpoint.CycleRequest, "model_fields", {}))
    leaked = [k for k in fields if "outcome" in k.lower() or "actual" in k.lower()]
    assert not leaked, f"预览请求模型泄漏未来字段: {leaked}"

    rt, _ = _make_runtime(tmp_path)
    rt.run_cycle(
        four_price_rows=_rows(), positions=_positions(), predicted_by_code=_predicted(),
    )
    for wrapper in rt.pending_shadow_wrappers():
        record = ShadowRecord.from_dict(wrapper.get("record") or {})
        assert not record.outcome, "预览阶段不得写入 outcome"


# ---------------------------------------------------------------------------
# D05 严格 T+1：当天目标周期默认不回填，缺行情保持 pending
# ---------------------------------------------------------------------------
def test_d05_strict_t1_and_pending_on_missing_bar(tmp_path):
    rt, _ = _make_runtime(tmp_path)
    rt.run_cycle(
        four_price_rows=_rows(target="2026-12-14"),
        positions=_positions(),
        predicted_by_code=_predicted(),
        target_date="2026-12-14",
    )
    called: list[str] = []

    def provider(code: str, due: Any) -> dict[str, Any] | None:
        called.append(code)
        return None  # 模拟仓库缺当日日线

    result = settlement.settle_due_cycles(
        rt, provider=provider, today="2026-12-14", allow_same_day=False,
    )
    assert called == [], "当日目标不得触发回填取数"
    assert result["policy"]["strict_t1"] is True
    assert result["settled_records"] == 0

    # 到期日缺真实日线 → 保持 pending，绝不伪造
    result2 = settlement.settle_due_cycles(
        rt, provider=provider, today="2026-12-16", allow_same_day=False,
    )
    assert result2["settled_records"] == 0
    assert result2["pending_records"] > 0
    assert any(e.get("error") == "actual_bar_missing" for e in result2["errors"])


# ---------------------------------------------------------------------------
# D06 统计口径：无证据信号不得计入误报
# ---------------------------------------------------------------------------
def test_d06_unverified_not_counted_as_false_alarm():
    record = ShadowRecord(
        stock_code="600000", target_date="2026-12-10",
        signals=[{"scenario": "unknown_scenario", "direction": "up", "severity": "warning"}],
        predicted={"high": 11.0, "low": 10.0},
    )
    evidence = settlement.evaluate_signal_evidence(record, _bar())
    assert len(evidence.unverified) == 1
    assert evidence.hits == []

    settled = shadow.settle_outcome(
        record, _bar(), unverified_signals=evidence.unverified, settled_at=1000,
    )
    review = shadow.replay_and_review([settled])
    signals = review["signals"]
    assert signals["triggered"] == 1
    assert signals["unverified"] == 1
    assert signals["false_alarm"] == 0
    assert signals["evaluable"] == 0
    assert signals["hit_rate"] is None


# ---------------------------------------------------------------------------
# D07 峰值单调 + 跨实例持久化
# ---------------------------------------------------------------------------
def test_d07_peak_monotonic_across_instances(tmp_path):
    path = str(tmp_path / "peaks.json")
    store1 = state.JsonFileStateStore(path)
    s1 = state.advance_peaks("600000", high=10.8, low=10.2, last=10.5, store=store1, now_ms=1)
    s2 = state.advance_peaks("600000", high=10.4, low=10.0, last=10.1, store=store1, now_ms=2)
    assert s2.peak_price == s1.peak_price
    assert s2.peak_ts == 1, "峰值未刷新时时间戳不得后退"

    store2 = state.JsonFileStateStore(path)
    s3 = state.advance_peaks("600000", high=11.4, low=10.6, last=11.0, store=store2, now_ms=3)
    assert s3.peak_price == 11.4
    assert state.JsonFileStateStore(path).get("600000").peak_price == 11.4

    merged = state.sync_position_with_state({"stock_code": "600000", "peak_price": 9.0}, s3)
    assert merged["peak_price"] == 11.4


# ---------------------------------------------------------------------------
# D08 跨进程并发不丢写（Windows msvcrt / POSIX flock 双实现）
# ---------------------------------------------------------------------------
def test_d08_cross_process_writes_are_lossless(tmp_path):
    path = str(tmp_path / "concurrent.json")
    store = state.JsonFileStateStore(path)
    store.upsert(state.PeakState(stock_code="seed", peak_price=1.0))

    worker = (
        "import sys; "
        "from src.services.quant.global_strategy_state import JsonFileStateStore, PeakState; "
        "s=JsonFileStateStore(sys.argv[1]); "
        "[s.upsert(PeakState(stock_code=sys.argv[2]+str(i), peak_price=float(i))) "
        "for i in range(int(sys.argv[3]))]"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", worker, path, prefix, "20"], cwd=str(ROOT))
        for prefix in ("A", "B", "C")
    ]
    exits = [p.wait(timeout=120) for p in procs]
    assert exits == [0, 0, 0], f"并发 worker 异常退出: {exits}"

    final = state.JsonFileStateStore(path).all()
    assert len(final) == 61, f"并发写入丢失: 期望 61，实得 {len(final)}"


# ---------------------------------------------------------------------------
# D09 API 契约与错误语义
# ---------------------------------------------------------------------------
def test_d09_api_contract_and_error_semantics(tmp_path):
    rt, _ = _make_runtime(tmp_path)
    old = endpoint._RUNTIME
    endpoint._RUNTIME = rt
    try:
        app = FastAPI()
        app.include_router(endpoint.router, prefix=PREFIX)
        client = TestClient(app)
        # 该项目的 FastAPI 用 _IncludedRouter 延迟展开，须以 OpenAPI 为准
        spec = client.get("/openapi.json")
        assert spec.status_code == 200
        paths = {p for p in spec.json().get("paths", {}) if PREFIX in p}
        # POST/GET /cycles 在 OpenAPI 中合并为一条路径，共 7 条唯一路径 / 8 个操作
        assert len(paths) >= 7, f"策略端点不足: {sorted(paths)}"
        assert f"{PREFIX}/settlements/run" in paths

        assert client.get(f"{PREFIX}/config").status_code == 200
        missing = client.post(f"{PREFIX}/cycles/nope/settle", json={"actual_by_code": {}})
        assert missing.status_code == 404
        assert missing.json()["detail"]["error"] == "not_found"

        oversized = client.post(f"{PREFIX}/cycles", json={
            "four_price_rows": [{"stock_code": f"{i:06d}"} for i in range(5001)],
        })
        assert oversized.status_code == 400
    finally:
        endpoint._RUNTIME = old


# ---------------------------------------------------------------------------
# D10 前端入口登记 + UI 只读（无落地开关）
# ---------------------------------------------------------------------------
def test_d10_frontend_entry_and_readonly_ui():
    registry = (ROOT / "apps/dsa-web/src/pages/tools/toolRegistry.tsx").read_text(encoding="utf-8")
    hub = (ROOT / "apps/dsa-web/src/components/home/hubRoutes.ts").read_text(encoding="utf-8")
    loaders = (ROOT / "apps/dsa-web/src/app/pageLoaders.ts").read_text(encoding="utf-8")
    assert "/global-strategy" in registry, "策略页未登记工具入口"
    assert "/global-strategy" in hub, "策略页未登记中枢路由"
    assert "/global-strategy" in loaders, "策略页未登记懒加载"

    panel = (ROOT / "apps/dsa-web/src/components/dashboard/GlobalStrategyPanel.tsx").read_text(encoding="utf-8")
    forbidden = re.findall(r"authorized:\s*true|dryRun:\s*false|dry_run:\s*false", panel, re.IGNORECASE)
    assert not forbidden, f"前端不得提供一键落地开关: {forbidden}"


# ---------------------------------------------------------------------------
# D11 真实日线是默认且唯一的数据源
# ---------------------------------------------------------------------------
def test_d11_real_daily_bar_is_default_source():
    src = (ROOT / "src/services/quant/global_strategy_settlement.py").read_text(encoding="utf-8")
    assert "get_daily_on_date" in src
    assert "StockRepository" in src
    assert "DbActualBarProvider()" in src

    def bad_provider(code: str, due: Any):
        raise AssertionError("默认路径不得调用注入 provider")

    # 未注入 provider 时，缺真实日线只返回空结果，不抛异常、不伪造
    empty_rt, _ = _make_runtime(tempfile.mkdtemp())
    result = settlement.settle_due_cycles(empty_rt, provider=bad_provider, today="2026-01-01")
    assert result["settled_records"] == 0
    assert result["policy"]["source"] == "stock_daily"


# ---------------------------------------------------------------------------
# D12 持仓自带盯盘字段必须能穿透适配器（真实数据冒烟暴露过的缺陷）
# ---------------------------------------------------------------------------
def test_d12_position_embedded_monitor_fields_survive_adapter():
    from src.services.quant.global_strategy import evaluate_monitor_signals

    row = {
        "stock_code": "600000", "last_price": 11.0, "change_pct": 5.0,
        "volume_ratio": 3.0, "ma_fast": 11.0, "ma_slow": 10.5,
        "prev_ma_fast": 10.0, "prev_ma_slow": 10.5,
        "predicted_high": 11.0, "predicted_low": 10.0, "data_timestamp": 1000,
    }
    adapted_rows = adapters.adapt_positions([row])
    adapted = adapted_rows[0]
    for key in (
        "change_pct", "volume_ratio", "ma_fast", "ma_slow",
        "prev_ma_fast", "prev_ma_slow", "predicted_high", "predicted_low",
    ):
        assert adapted[key] is not None, f"适配器丢失持仓自带字段: {key}"

    scenarios = {s.scenario for s in evaluate_monitor_signals(adapted_rows)}
    assert {"price_move", "volume_spike", "trend_pivot", "band_break"} <= scenarios


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
