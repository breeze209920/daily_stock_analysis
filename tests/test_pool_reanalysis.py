# -*- coding: utf-8 -*-
"""公共池全量分段重分析状态机的离线测试。"""

from __future__ import annotations

from datetime import datetime, timedelta

from src.services import pool_reanalysis as reanalysis


def _state(tmp_path) -> str:
    return str(tmp_path / "pool_reanalysis_state.db")


def test_order_oldest_report_first_and_missing_first(tmp_path):
    db_path = _state(tmp_path)
    old = datetime(2026, 1, 1, 9, 0, 0)
    new = datetime(2026, 6, 1, 9, 0, 0)
    cycle = reanalysis.start_or_resume_cycle(
        ["600002", "600003", "600001"],
        db_path=db_path,
        report_dates={"600002": new, "600001": old},
    )

    assert cycle["created"] is True
    assert cycle["appended"] == 3
    # 池里还没有报告的 600003 最前，其余按报告时间从旧到新。
    assert reanalysis.pending_codes(10, db_path=db_path) == ["600003", "600001", "600002"]


def test_resume_does_not_repeat_completed_codes(tmp_path):
    db_path = _state(tmp_path)
    base = datetime(2026, 1, 1, 9, 0, 0)
    reanalysis.start_or_resume_cycle(
        ["600001", "600002", "600003"],
        db_path=db_path,
        report_dates={
            "600001": base,
            "600002": base + timedelta(days=1),
            "600003": base + timedelta(days=2),
        },
    )
    batch = reanalysis.pending_codes(2, db_path=db_path)
    assert batch == ["600001", "600002"]

    reanalysis.mark_done("600001", db_path=db_path)
    reanalysis.mark_failed("600002", error="boom", max_attempts=3, db_path=db_path)

    # 失败项回到待处理，且已完成的不再出现；进度可断点续跑。
    next_batch = reanalysis.pending_codes(10, db_path=db_path)
    assert next_batch == ["600002", "600003"]
    stats = reanalysis.progress(db_path=db_path)
    assert stats["total"] == 3
    assert stats["done"] == 1
    assert stats["pending"] == 2
    assert stats["failed"] == 0


def test_failed_code_stops_after_max_attempts(tmp_path):
    db_path = _state(tmp_path)
    reanalysis.start_or_resume_cycle(["600001"], db_path=db_path, report_dates={})
    for _ in range(3):
        reanalysis.mark_failed("600001", error="boom", max_attempts=3, db_path=db_path)

    stats = reanalysis.progress(db_path=db_path)
    assert stats["failed"] == 1
    assert stats["pending"] == 0
    assert reanalysis.verify_integrity(db_path=db_path)["ok"] is True


def test_incremental_inserts_new_codes_once_at_front(tmp_path):
    db_path = _state(tmp_path)
    base = datetime(2026, 1, 1, 9, 0, 0)
    reanalysis.start_or_resume_cycle(
        ["600001", "600002"],
        db_path=db_path,
        report_dates={"600001": base, "600002": base + timedelta(days=1)},
    )

    added = reanalysis.insert_incremental(
        ["600003", "600002"],
        db_path=db_path,
        report_dates={"600003": base + timedelta(days=2)},
    )
    assert added == ["600003"]
    # 重复执行不会重复入队。
    assert reanalysis.insert_incremental(["600003"], db_path=db_path) == []
    assert reanalysis.pending_codes(10, db_path=db_path)[0] == "600003"
    stats = reanalysis.verify_integrity(db_path=db_path)
    assert stats["ok"] is True
    assert stats["total"] == 3


def test_cycle_completes_and_next_run_starts_new_cycle(tmp_path):
    db_path = _state(tmp_path)
    first = reanalysis.start_or_resume_cycle(
        ["600001"], db_path=db_path, report_dates={}
    )
    reanalysis.mark_done("600001", db_path=db_path)
    assert reanalysis.complete_if_done(db_path=db_path) is True
    assert reanalysis.progress(db_path=db_path)["cycle_id"] is None

    second = reanalysis.start_or_resume_cycle(
        ["600001"], db_path=db_path, report_dates={}
    )
    assert second["created"] is True
    assert second["cycle_id"] != first["cycle_id"]
    assert reanalysis.pending_codes(10, db_path=db_path) == ["600001"]


def test_concurrent_start_reuses_single_active_cycle(tmp_path):
    db_path = _state(tmp_path)
    first = reanalysis.start_or_resume_cycle(
        ["600001", "600002"], db_path=db_path, report_dates={}
    )
    second = reanalysis.start_or_resume_cycle(
        ["600001", "600002"], db_path=db_path, report_dates={}
    )

    assert second["created"] is False
    assert second["cycle_id"] == first["cycle_id"]
    stats = reanalysis.progress(db_path=db_path)
    assert stats["total"] == 2
    assert stats["pending"] == 2
    assert reanalysis.pending_codes(10, db_path=db_path) == ["600001", "600002"]


def test_run_lock_is_single_instance(tmp_path):
    db_path = _state(tmp_path)
    first = reanalysis.acquire_run_lock(db_path)
    assert first is not None
    try:
        assert reanalysis.acquire_run_lock(db_path) is None
    finally:
        reanalysis.release_run_lock(first, db_path)

    again = reanalysis.acquire_run_lock(db_path)
    assert again is not None
    reanalysis.release_run_lock(again, db_path)


def test_report_fresh_since_cycle_start(monkeypatch):
    monkeypatch.setattr(
        "src.services.pool_analysis_cache.get_pool_report",
        lambda code: {"generated_at": "2026-11-11T10:00:00"},
    )
    assert reanalysis.report_is_fresh_since("600001", "2026-11-11T09:00:00") is True
    assert reanalysis.report_is_fresh_since("600001", "2026-11-11T11:00:00") is False
    assert reanalysis.report_is_fresh_since("600001", None) is False
