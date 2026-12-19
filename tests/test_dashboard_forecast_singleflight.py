# -*- coding: utf-8 -*-
"""盯盘大屏四价预测缓存的 single-flight 防击穿回归测试。"""

from __future__ import annotations

import asyncio
import time

import api.v1.endpoints.dashboard as dashboard


def _run(coro):
    return asyncio.run(coro)


def test_cold_burst_shares_one_recompute(monkeypatch):
    """同一标的的并发冷请求只触发一次真正的四价重算。"""
    calls = {"n": 0}

    def slow_build(code: str) -> dict:
        calls["n"] += 1
        time.sleep(0.15)  # 模拟多次日线/大盘锚取数
        return {"available": True, "code": code, "close": 10.0 + calls["n"]}

    monkeypatch.setattr(dashboard, "_build_forecast", slow_build)
    monkeypatch.setattr(dashboard, "dashboard_features", _AllEnabled())
    dashboard._forecast_cache.clear()

    async def burst():
        return await asyncio.gather(
            *[dashboard.get_ohlc_forecast("600519", refresh=False) for _ in range(12)]
        )

    results = _run(burst())
    assert calls["n"] == 1, f"期望 1 次重算，实际 {calls['n']}"
    # 所有并发请求拿到同一份结果（同一个 dict 对象），无重复计算
    assert all(r["data"] is results[0]["data"] for r in results)
    assert results[0]["success"] is True


def test_ttl_hit_does_not_recompute(monkeypatch):
    """TTL 内的重复请求直接命中缓存，不触发重算。"""
    calls = {"n": 0}

    def slow_build(code: str) -> dict:
        calls["n"] += 1
        return {"available": True, "code": code, "close": 10.0}

    monkeypatch.setattr(dashboard, "_build_forecast", slow_build)
    monkeypatch.setattr(dashboard, "dashboard_features", _AllEnabled())
    dashboard._forecast_cache.clear()

    _run(dashboard.get_ohlc_forecast("000001", refresh=False))
    _run(dashboard.get_ohlc_forecast("000001", refresh=False))
    assert calls["n"] == 1


def test_refresh_forces_recompute(monkeypatch):
    """refresh=true 跳过 TTL 命中，强制重算并刷新缓存。"""
    calls = {"n": 0}

    def slow_build(code: str) -> dict:
        calls["n"] += 1
        return {"available": True, "code": code, "close": 10.0 + calls["n"]}

    monkeypatch.setattr(dashboard, "_build_forecast", slow_build)
    monkeypatch.setattr(dashboard, "dashboard_features", _AllEnabled())
    dashboard._forecast_cache.clear()

    first = _run(dashboard.get_ohlc_forecast("300750", refresh=False))
    forced = _run(dashboard.get_ohlc_forecast("300750", refresh=True))
    assert calls["n"] == 2
    assert forced["data"]["close"] != first["data"]["close"]


class _AllEnabled:
    """覆盖 dashboard_features 的能力开关，全部启用。"""

    def ohlc_forecast_enabled(self) -> bool:
        return True
