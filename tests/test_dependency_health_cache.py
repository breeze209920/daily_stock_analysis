# -*- coding: utf-8 -*-
"""依赖健康探针缓存（P1-2）与精度汇总缓存（P1-1）的单元测试。"""

import asyncio

import pytest

from src.agent.compat import managers


def test_health_check_all_coalesces_probes_within_ttl(monkeypatch):
    calls = {"n": 0}

    async def _fake_probe():
        calls["n"] += 1
        return {"redis": False, "mongo": True}

    monkeypatch.setattr(managers, "_probe_all_managers", _fake_probe)
    monkeypatch.setattr(managers, "_HEALTH_CACHE_TTL_SEC", 60.0)
    managers._health_cache["components"] = None
    managers._health_cache["expires"] = 0.0

    async def _run():
        return await asyncio.gather(*(managers.health_check_all() for _ in range(8)))

    results = asyncio.run(_run())
    assert calls["n"] == 1
    assert all(r == {"redis": False, "mongo": True} for r in results)
    # 返回副本，调用方修改不应污染缓存
    results[0]["mongo"] = False
    assert asyncio.run(managers.health_check_all())["mongo"] is True


def test_health_check_all_bypass_cache_on_explicit_flag(monkeypatch):
    calls = {"n": 0}

    async def _fake_probe():
        calls["n"] += 1
        return {"redis": True}

    monkeypatch.setattr(managers, "_probe_all_managers", _fake_probe)
    managers._health_cache["components"] = {"redis": False}
    managers._health_cache["expires"] = 9999999999.0

    assert asyncio.run(managers.health_check_all(use_cache=False)) == {"redis": True}
    assert calls["n"] == 1
    # use_cache=False 不应覆写缓存
    assert asyncio.run(managers.health_check_all()) == {"redis": False}


def test_health_check_all_error_not_cached(monkeypatch):
    calls = {"n": 0}

    async def _flaky_probe():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("mongo down")
        return {"mongo": True}

    monkeypatch.setattr(managers, "_probe_all_managers", _flaky_probe)
    monkeypatch.setattr(managers, "_HEALTH_CACHE_TTL_SEC", 60.0)
    managers._health_cache["components"] = None
    managers._health_cache["expires"] = 0.0

    with pytest.raises(RuntimeError, match="mongo down"):
        asyncio.run(managers.health_check_all())
    assert asyncio.run(managers.health_check_all()) == {"mongo": True}
    assert calls["n"] == 2


def test_probe_all_managers_runs_concurrently_with_per_probe_timeout(monkeypatch):
    """6 路依赖并发探测，单路超时不拖垮整体（P1-2 冷启动提速）。"""
    import time

    slow_names = ("redis", "mongo", "data_source", "llm", "milvus", "notification")
    for name in slow_names:
        mgr = getattr(managers, f"{name}_manager")

        async def _slow_probe():
            await asyncio.sleep(0.25)
            return True

        monkeypatch.setattr(mgr, "health_check", _slow_probe)

    monkeypatch.setattr(managers, "_HEALTH_PROBE_TIMEOUT_SEC", 1.5)
    start = time.monotonic()
    result = asyncio.run(managers.health_check_all(use_cache=False))
    elapsed = time.monotonic() - start
    assert all(result.values())
    # 串行需 ~1.5s，并发应 < 0.6s
    assert elapsed < 0.6, f"并发探测耗时 {elapsed:.2f}s"


def test_probe_one_timeout_degrades_to_false(monkeypatch):
    """单路依赖挂起超时后收敛为 False，不影响其他路。"""
    monkeypatch.setattr(managers.redis_manager, "health_check", _never_returns)
    monkeypatch.setattr(managers, "_HEALTH_PROBE_TIMEOUT_SEC", 0.05)
    assert asyncio.run(managers._probe_one("redis")) == ("redis", False)


async def _never_returns():
    await asyncio.sleep(10)
    return True
