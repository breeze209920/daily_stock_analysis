# -*- coding: utf-8 -*-
"""``Config`` 单例构造的并发（单飞）语义。"""

import threading
import time

from src.config import Config


def test_concurrent_first_access_builds_instance_once(monkeypatch):
    """并发首次访问只应构造一次（``_load_from_env`` 有副作用，不得重复执行）。"""
    Config.reset_instance()
    built = []
    lock = threading.Lock()

    def _fake_load(cls):
        with lock:
            built.append(threading.get_ident())
        time.sleep(0.05)
        return object.__new__(Config)

    monkeypatch.setattr(Config, "_load_from_env", classmethod(_fake_load))

    results = []
    barrier = threading.Barrier(8)
    results_lock = threading.Lock()

    def _worker():
        barrier.wait()
        instance = Config.get_instance()
        with results_lock:
            results.append(instance)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    try:
        assert len(built) == 1, f"并发下构造了 {len(built)} 次"
        assert len({id(item) for item in results}) == 1, "并发下返回了不同实例"
    finally:
        Config.reset_instance()


def test_reset_instance_returns_fresh_instance(monkeypatch):
    """``reset_instance()`` 之后再次访问应重新构造。"""
    Config.reset_instance()
    built = []

    def _fake_load(cls):
        instance = object.__new__(Config)
        built.append(id(instance))
        return instance

    monkeypatch.setattr(Config, "_load_from_env", classmethod(_fake_load))

    try:
        first = Config.get_instance()
        assert Config.get_instance() is first
        assert len(built) == 1

        Config.reset_instance()
        second = Config.get_instance()

        assert second is not first
        assert len(built) == 2
    finally:
        Config.reset_instance()
