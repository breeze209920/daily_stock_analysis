# -*- coding: utf-8 -*-
"""P2-2 单一写者/读模型契约：writer_id 与只读快照（readonly_snapshot）。

把「API 只读预计算产物、单一写者」的目标在任务队列层形式化：
- writer_id 标识当前写者实例（进程 PID + 随机后缀）；
- readonly_snapshot() 在锁内返回深拷贝投影，外部消费方无法持有内部可变状态。
零既有读写语义变更。
"""

from __future__ import annotations

import os

import pytest

from src.services.task_queue import AnalysisTaskQueue, TaskInfo, TaskStatus


@pytest.fixture
def queue():
    original = AnalysisTaskQueue._instance
    AnalysisTaskQueue._instance = None
    q = AnalysisTaskQueue(max_workers=1)
    try:
        yield q
    finally:
        if q._executor is not None:
            q.shutdown()
        AnalysisTaskQueue._instance = original


def test_writer_id_stable_and_scoped_to_pid(queue):
    wid = queue.writer_id
    assert wid.startswith(f"pid={os.getpid()}:")
    assert queue.writer_id == wid
    assert len(wid.split(":")[1]) == 8


def test_readonly_snapshot_reflects_state(queue):
    t1 = TaskInfo(task_id="t1", stock_code="600519", status=TaskStatus.PROCESSING)
    t2 = TaskInfo(task_id="t2", stock_code="000001", status=TaskStatus.COMPLETED)
    with queue._data_lock:
        queue._tasks["t1"] = t1
        queue._tasks["t2"] = t2
        queue._analyzing_stocks["600519"] = "t1"

    snap = queue.readonly_snapshot()
    assert snap["writer_id"] == queue.writer_id
    assert snap["analyzing_count"] == 1
    assert snap["stats"]["total"] == 2
    assert snap["stats"]["processing"] == 1
    assert snap["stats"]["completed"] == 1
    assert {t["task_id"] for t in snap["tasks"]} == {"t1", "t2"}


def test_readonly_snapshot_isolated_from_internal_state(queue):
    t1 = TaskInfo(task_id="t1", stock_code="600519", status=TaskStatus.PENDING)
    with queue._data_lock:
        queue._tasks["t1"] = t1
        queue._analyzing_stocks["600519"] = "t1"

    snap = queue.readonly_snapshot()
    # 外部修改快照不影响内部可变状态
    snap["tasks"][0]["status"] = "mutated"
    snap["stats"]["total"] = 999
    snap["tasks"].clear()
    snap["analyzing_count"] = 999

    assert queue._tasks["t1"].status == TaskStatus.PENDING
    assert queue.get_task_stats()["total"] == 1
    assert len(queue.readonly_snapshot()["tasks"]) == 1
    assert queue.readonly_snapshot()["analyzing_count"] == 1


def test_readonly_snapshot_deep_copies_nested_fields(queue):
    t1 = TaskInfo(task_id="t1", stock_code="600519", skills=["s1", "s2"])
    with queue._data_lock:
        queue._tasks["t1"] = t1

    snap = queue.readonly_snapshot()
    snap["tasks"][0]["skills"].append("mutated")
    assert queue._tasks["t1"].skills == ["s1", "s2"]
