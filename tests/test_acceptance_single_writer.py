# -*- coding: utf-8 -*-
"""P2-2 验收单一写者（跨进程互斥）与 API 只读预计算快照测试。"""

from __future__ import annotations

from datetime import datetime

import pytest

from src.services import acceptance
from src.services.acceptance import checks as checks_mod
from src.services.acceptance import runner as runner_mod
from src.services.acceptance import worker
from src.utils.single_instance import SingleInstanceLock


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(tmp_path / "four_price.json"))
    monkeypatch.setenv("ACCEPTANCE_DATA_DIR", str(tmp_path / "acceptance_data"))
    monkeypatch.setattr(runner_mod, "_STATUS_CACHE", {})
    monkeypatch.setattr(runner_mod, "_LAST_RUN_AT", {})
    monkeypatch.setattr(checks_mod, "_batch_job_running", lambda: None)
    monkeypatch.delenv("ACCEPTANCE_COHORT_GRACE_UNTIL", raising=False)
    monkeypatch.setattr(checks_mod, "_now", lambda: datetime(2026, 10, 28, 20, 0, 0))
    yield
    runner_mod._RUNNING.clear()


def test_single_writer_lock_skips_concurrent_writer_without_side_effects(monkeypatch):
    """另一进程持有模块写者锁时：本轮跳过、不体检、不修复、不写审计。"""
    lock = SingleInstanceLock("acceptance_market_ledger", lock_dir=runner_mod._lock_dir())
    assert lock.acquire()
    try:
        def _forbid_check(module):
            raise AssertionError("writer_busy 时不允许调用 check_module")

        monkeypatch.setattr(runner_mod, "check_module", _forbid_check)
        res = acceptance.run_acceptance("market_ledger", trigger="test")
        assert res["skipped"] is True
        assert res["skip_reason"] == "writer_busy"
        assert res["repairs"] == []
        # 未写任何审计文件
        assert acceptance.list_audit(limit=10) == []
    finally:
        lock.release()
        # 还原真实 check_module（monkeypatch 默认到函数结束才失效）
        monkeypatch.setattr(runner_mod, "check_module", checks_mod.check_module)

    # 锁释放后恢复正常执行（不触碰 check_module 依赖真实台账状态，仅验证写者锁可再获取）
    res2 = acceptance.run_acceptance("market_ledger", trigger="test", allow_repair=False)
    assert "skipped" not in res2
    assert res2["module"] == "market_ledger"


def test_get_status_reads_precomputed_snapshot_without_running_checks(monkeypatch):
    """API get_status() 只读预计算快照：快照存在时不触发任何 check_module。"""
    monkeypatch.setattr(
        runner_mod,
        "check_module",
        lambda module: {
            "module": module,
            "label": "全市场台账" if module == "market_ledger" else "下一交易日预测",
            "status": "ok",
            "summary": "precomputed",
            "total": 10,
            "checks": [],
            "metrics": {},
        },
    )
    for module in acceptance.MODULES:
        acceptance.run_acceptance(module, trigger="precompute", allow_repair=False)

    # 模拟后续运行进程（缓存已清空）且 check_module 禁止调用：get_status 应纯读快照
    monkeypatch.setattr(runner_mod, "_STATUS_CACHE", {})

    def _forbid(module):
        raise AssertionError("get_status 命中预计算快照时不应调用 check_module")

    monkeypatch.setattr(runner_mod, "check_module", _forbid)
    status = acceptance.get_status()
    assert [item["module"] for item in status["modules"]] == list(acceptance.MODULES)
    assert all(item["summary"] == "precomputed" for item in status["modules"])
    assert all(item["running"] is False for item in status["modules"])


def test_get_status_backfills_missing_module_in_snapshot(monkeypatch):
    """快照只含部分模块时：缺失模块回退体检补齐，且保持 MODULES 顺序与完整字段。"""
    target = acceptance.MODULES[0]
    monkeypatch.setattr(
        runner_mod,
        "check_module",
        lambda module: {
            "module": module,
            "label": module,
            "status": "ok",
            "summary": "from_snapshot" if module == target else "from_fallback",
            "total": 10,
            "checks": [],
            "metrics": {},
        },
    )
    acceptance.run_acceptance(target, trigger="partial", allow_repair=False)
    monkeypatch.setattr(runner_mod, "_STATUS_CACHE", {})
    status = acceptance.get_status()
    assert [item["module"] for item in status["modules"]] == list(acceptance.MODULES)
    by_mod = {item["module"]: item for item in status["modules"]}
    assert by_mod[target]["summary"] == "from_snapshot"
    other = [m for m in acceptance.MODULES if m != target][0]
    assert by_mod[other]["summary"] == "from_fallback"


def test_worker_once_respects_switch_force_and_writer_busy(monkeypatch):
    calls = []

    def _fake_run(module, *, trigger, allow_repair=True):
        calls.append(module)
        return {"module": module, "skipped": True}

    monkeypatch.setattr(worker, "run_acceptance", _fake_run)
    monkeypatch.setenv("ACCEPTANCE_ENABLED", "false")
    assert worker.run_once() == []
    assert calls == []

    out = worker.run_once(force=True)
    assert calls == list(acceptance.MODULES)
    assert all(r["skipped"] for r in out)
    # main --once 在全部被跳过时返回退出码 3
    rc = worker.main(["--once", "--force"])
    assert rc == 3
