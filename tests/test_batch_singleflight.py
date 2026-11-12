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
