# -*- coding: utf-8 -*-
"""BatchSingleFlight 行为测试：合并同批次并发请求，同时保留失败/超时的独立执行语义。"""

import threading
import time

from src.services.batch_singleflight import BatchSingleFlight


def test_same_key_runs_loader_once():
    """相同 key 的并发调用只执行一次 loader，其余等待并复用结果。"""
    flight = BatchSingleFlight("Test")
    calls = []
    started = threading.Event()
    release = threading.Event()

    def loader():
        calls.append(1)
        started.set()
        release.wait(timeout=5)
        return {"value": "ok"}

    results = []

    def run_owner():
        results.append(flight.run(("A", "B"), loader))

    def run_waiter():
        results.append(flight.run(("A", "B"), loader))

    owner = threading.Thread(target=run_owner)
    owner.start()
    assert started.wait(timeout=5), "loader 未启动"

    waiter = threading.Thread(target=run_waiter)
    waiter.start()
    time.sleep(0.1)  # 让 waiter 进入等待
    release.set()

    owner.join(timeout=5)
    waiter.join(timeout=5)

    assert len(calls) == 1
    assert results == [{"value": "ok"}, {"value": "ok"}]


def test_different_keys_run_independently():
    """不同批次互不合并。"""
    flight = BatchSingleFlight("Test")
    calls = [[] for _ in range(2)]

    def make_loader(index):
        def loader():
            calls[index].append(1)
            return index

        return loader

    results = []
    threads = [
        threading.Thread(target=lambda i=i: results.append(flight.run((i,), make_loader(i))))
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert [len(c) for c in calls] == [1, 1]
    assert sorted(results) == [0, 1]


def test_loader_error_propagates_and_waiter_recomputes():
    """owner 异常原样抛出，等待者退化为自行执行而不是共享异常。"""
    flight = BatchSingleFlight("Test")
    owner_started = threading.Event()
    release = threading.Event()
    calls = []

    def failing_loader():
        calls.append("owner")
        owner_started.set()
        release.wait(timeout=5)
        raise RuntimeError("boom")

    owner_error = []

    def run_owner():
        try:
            flight.run(("X",), failing_loader)
        except RuntimeError as exc:
            owner_error.append(str(exc))

    def waiter_loader():
        calls.append("waiter")
        return {"value": "ok"}

    waiter_result = []

    owner = threading.Thread(target=run_owner)
    owner.start()
    assert owner_started.wait(timeout=5), "owner loader 未启动"

    waiter = threading.Thread(target=lambda: waiter_result.append(flight.run(("X",), waiter_loader)))
    waiter.start()
    time.sleep(0.1)  # 让 waiter 进入等待
    release.set()

    owner.join(timeout=5)
    waiter.join(timeout=5)

    assert owner_error == ["boom"]
    assert waiter_result == [{"value": "ok"}]
    assert calls == ["owner", "waiter"]


def test_waiter_timeout_runs_loader_independently():
    """等待超过 timeout 时退化为自行执行，不阻塞到 owner 结束。"""
    flight = BatchSingleFlight("Test")
    owner_started = threading.Event()
    release = threading.Event()

    def slow_loader():
        owner_started.set()
        release.wait(timeout=5)
        return "owner"

    owner_result = []
    owner = threading.Thread(target=lambda: owner_result.append(flight.run(("Y",), slow_loader)))
    owner.start()
    assert owner_started.wait(timeout=5), "owner loader 未启动"

    waiter_result = [flight.run(("Y",), lambda: "waiter", timeout=0.05)]
    release.set()
    owner.join(timeout=5)

    assert waiter_result == ["waiter"]
    assert owner_result == ["owner"]


def test_stats_track_coalesced_and_fallbacks():
    """观测计数准确反映合并、超时退化与容量退化，且返回只读拷贝。"""
    flight = BatchSingleFlight("Stats", max_entries=1)
    started = threading.Event()
    release = threading.Event()

    def slow_loader():
        started.set()
        release.wait(timeout=5)
        return "owner"

    owner = threading.Thread(target=lambda: flight.run(("K",), slow_loader))
    owner.start()
    assert started.wait(timeout=5)

    # 后台等待者正常合并，同时主线程制造 1 次超时退化 + 1 次容量满退化
    coalesced = []
    waiter = threading.Thread(target=lambda: coalesced.append(flight.run(("K",), lambda: "recompute", timeout=5)))
    waiter.start()
    time.sleep(0.05)
    assert flight.run(("K",), lambda: "timeout", timeout=0.05) == "timeout"
    assert flight.run(("OTHER",), lambda: "capacity") == "capacity"
    release.set()
    owner.join(timeout=5)
    waiter.join(timeout=5)

    assert coalesced == ["owner"]
    snap = flight.stats()
    assert snap["name"] == "Stats"
    assert snap["owner_runs"] == 1  # 仅 ("K",) 占合并槽；("OTHER",) 容量满直接退化
    assert snap["coalesced"] == 1
    assert snap["timeout_fallback"] == 1
    assert snap["capacity_fallback"] == 1
    assert snap["inflight"] == 0
    # 返回拷贝，外部修改不影响内部计数
    snap["owner_runs"] = 999
    assert flight.stats()["owner_runs"] == 1


def test_stats_track_error_fallback():
    """owner 异常时等待者退化为独立执行，计入 error_fallback。"""
    flight = BatchSingleFlight("ErrStats")
    started = threading.Event()
    release = threading.Event()

    def failing():
        started.set()
        release.wait(timeout=5)
        raise RuntimeError("boom")

    owner_err = []
    owner = threading.Thread(target=lambda: _swallow(lambda: flight.run(("E",), failing), owner_err))
    owner.start()
    assert started.wait(timeout=5)

    waiter = []
    t = threading.Thread(target=lambda: waiter.append(flight.run(("E",), lambda: "waiter", timeout=5)))
    t.start()
    time.sleep(0.05)
    release.set()
    owner.join(timeout=5)
    t.join(timeout=5)

    assert owner_err == ["boom"]
    assert waiter == ["waiter"]
    assert flight.stats()["error_fallback"] == 1


def _swallow(fn, sink):
    try:
        fn()
    except RuntimeError as exc:
        sink.append(str(exc))
