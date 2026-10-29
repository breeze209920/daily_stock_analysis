# -*- coding: utf-8 -*-
"""3 日复核脚本（scripts/recheck_3d.py）就绪门禁单元测试。

重点覆盖「无基准价记录」的处理：这类记录在结算端会被 ``base <= 0`` 永久跳过，
若计入待补，门禁会被结构性脏数据永久卡死（服务器实际出现过 301718 / 920157）。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "recheck_3d.py"
_SPEC = importlib.util.spec_from_file_location("recheck_3d", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def _row(code: str, close: float, verified: bool = True) -> SimpleNamespace:
    verify = json.dumps({"3": {"fwd_return": 0.02, "hit": True}}) if verified else None
    return SimpleNamespace(code=code, close=close, record_date=date(2026, 10, 9), verify_horizons=verify)


def test_unverifiable_rows_do_not_block_gate(monkeypatch) -> None:
    monkeypatch.setattr(_MOD, "warehouse_series", lambda svc, code: None)
    rows = [
        _row("600519", 1500.0),
        _row("301718", 0.0, verified=False),
        _row("920157", 0.0, verified=False),
    ]

    readiness = _MOD.build_readiness(None, rows)
    cohort = readiness["cohorts"]["2026-10-09"]
    assert cohort["total"] == 3
    assert cohort["ready"] == 1
    assert cohort["pending"] == 0
    assert cohort["unverifiable"] == 2
    assert cohort["codes_unverifiable"] == ["301718", "920157"]
    assert cohort["state"] == "READY"

    ready, _reason = _MOD.is_ready(readiness, "2026-10-09")
    assert ready is True


def test_pending_rows_still_block_gate(monkeypatch) -> None:
    """有基准价但缺 3 日判定的记录仍必须挡住门禁（本次改动不得放宽这一语义）。"""
    monkeypatch.setattr(_MOD, "warehouse_series", lambda svc, code: None)
    rows = [_row("600519", 1500.0, verified=False), _row("301718", 0.0, verified=False)]

    readiness = _MOD.build_readiness(None, rows)
    cohort = readiness["cohorts"]["2026-10-09"]
    assert cohort["pending"] == 1
    assert cohort["unverifiable"] == 1
    assert cohort["state"].startswith("WAITING")

    ready, reason = _MOD.is_ready(readiness, "2026-10-09")
    assert ready is False
    assert "600519" not in reason
    assert "缺 1 条" in reason
