# -*- coding: utf-8 -*-
"""大盘天气 / 次日预报**公共池**的契约回归（不触网、不起服务）。

用户 2026-10-16 的要求：天气与预报不要每个用户各自刷新一遍，要一份全站共用的池子——
后台自动更新、用户刷新也写回、所有人看到同一份。这里锁住五条契约：
① 新鲜快照直接回（零计算）；② 没有/过期就单飞重算并写回；③ 用户刷新写回、别人立刻读到；
④ 多名用户同时命空档只算一次（单飞）；⑤ 池子坏掉/关掉时 fail-open，行为回到旧版。
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List

import pytest

from api.v1.endpoints import weather as weather_ep
from src.services import weather_pool


@pytest.fixture(autouse=True)
def _isolated_pool(tmp_path, monkeypatch):
    """每个用例一个独立池文件 + 默认配置（TTL/宽限都显式给定，避免受 .env 影响）。

    另外屏蔽 `source="scheduler"` 的后台写入：其它用例通过 `TestClient(app)` 触发的
    lifespan 会启动全局天气池调度线程，该线程跨用例存活并按当前 `WEATHER_POOL_PATH`
    写快照，若恰好落在本文件用例执行期间，会让首次读拿到 refreshed 快照而少算一次。
    """
    monkeypatch.setenv("WEATHER_POOL_PATH", str(tmp_path / "weather_pool.db"))
    monkeypatch.setenv("WEATHER_POOL_ENABLED", "1")
    monkeypatch.setenv("WEATHER_POOL_CURRENT_TTL", "60")
    monkeypatch.setenv("WEATHER_POOL_FORECAST_TTL", "900")
    monkeypatch.setenv("WEATHER_POOL_STALE_GRACE", "1800")

    real_compute_and_store = weather_pool.compute_and_store

    def _ignore_scheduler_writes(key, compute, *, source="refresh", **kwargs):
        if source == "scheduler":
            return None
        return real_compute_and_store(key, compute, source=source, **kwargs)

    monkeypatch.setattr(weather_pool, "compute_and_store", _ignore_scheduler_writes)
    weather_pool.invalidate(*weather_pool.DEFAULT_KEYS)
    yield


def _counter(payload: Dict[str, Any]) -> "tuple[List[int], Any]":
    calls: List[int] = []

    def compute() -> Dict[str, Any]:
        calls.append(1)
        return dict(payload, seq=len(calls))

    return calls, compute


class TestPoolCore:
    def test_fresh_snapshot_is_served_without_recomputing(self):
        calls, compute = _counter({"status": "sunny"})

        first, meta_first = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)
        second, meta_second = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)

        assert first["seq"] == 1
        assert second["seq"] == 1              # 第二个读者拿到的是同一份
        assert len(calls) == 1                 # 只算了一次
        assert meta_first["hit"] == "refreshed"
        assert meta_second["hit"] == "fresh"
        assert meta_second["age_seconds"] is not None

    def test_expired_snapshot_is_served_stale_and_refreshed_in_background(self, monkeypatch):
        monkeypatch.setenv("WEATHER_POOL_CURRENT_TTL", "0")
        calls, compute = _counter({"status": "cloudy"})
        weather_pool.write_snapshot(weather_pool.KEY_CURRENT, {"status": "storm", "seq": 0}, source="seed")

        payload, meta = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)

        assert payload["status"] == "storm"    # 先回旧值，用户不等
        assert meta["hit"] == "stale"
        for _ in range(50):                    # 后台线程很快算完
            if weather_pool.read_snapshot(weather_pool.KEY_CURRENT)["payload"].get("seq") == 1:
                break
            threading.Event().wait(0.05)
        assert weather_pool.read_snapshot(weather_pool.KEY_CURRENT)["payload"]["status"] == "cloudy"
        assert len(calls) == 1

    def test_user_refresh_writes_into_the_pool_for_everyone(self):
        calls, compute = _counter({"status": "sunny"})
        weather_pool.get_snapshot(weather_pool.KEY_FORECAST, compute)

        # 用户点刷新：重算 + 写回，别人下一次读直接拿到这一份
        payload, meta = weather_pool.refresh_snapshot(weather_pool.KEY_FORECAST, compute)
        other_payload, other_meta = weather_pool.get_snapshot(weather_pool.KEY_FORECAST, compute)

        assert payload["seq"] == 2
        assert meta["hit"] == "refreshed" and meta["refreshed"] is True
        assert other_payload["seq"] == 2
        assert other_meta["hit"] == "fresh"
        assert len(calls) == 2

    def test_concurrent_misses_compute_once(self):
        # 用独立 key：单飞锁是进程级（按 key 全局共享）的，若复用 KEY_CURRENT，
        # 同进程内别的用例遗留的后台刷新线程可能正握着这把锁（全仓运行时表现为
        # 6 个线程全堵在锁上、一次都没算）。
        key = "weather.test.concurrent"
        calls: List[int] = []
        entered = threading.Event()            # 第一个线程已进入 compute
        release = threading.Event()            # 放行 compute，让其余线程继续等锁
        start = threading.Barrier(6, timeout=10)

        def compute() -> Dict[str, Any]:
            calls.append(1)
            entered.set()
            release.wait(5)
            return {"status": "rain", "seq": len(calls)}

        results: List[Dict[str, Any]] = []
        errors: List[BaseException] = []

        def worker() -> None:
            try:
                start.wait()                   # 6 个读者同时起跑，保证真的并发
                payload, _ = weather_pool.get_snapshot(key, compute)
                results.append(payload)
            except BaseException as exc:  # noqa: BLE001 - 线程内的失败要回传给主线程
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        assert entered.wait(5)                 # 确定第一次计算已开始
        release.set()
        for thread in threads:
            thread.join(timeout=10)

        assert errors == []
        assert len(calls) == 1                 # 单飞：只算一次
        assert len(results) == 6
        assert {r["seq"] for r in results} == {1}

    def test_compute_failure_falls_back_to_stale_snapshot(self, monkeypatch):
        monkeypatch.setenv("WEATHER_POOL_CURRENT_TTL", "0")
        monkeypatch.setenv("WEATHER_POOL_STALE_GRACE", "0")
        weather_pool.write_snapshot(weather_pool.KEY_CURRENT, {"status": "sunny", "seq": 0}, source="seed")

        def boom() -> Dict[str, Any]:
            raise RuntimeError("upstream down")

        payload, meta = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, boom)

        assert payload["status"] == "sunny"    # 算不出来时退回旧值，不把接口打挂
        assert meta["hit"] == "stale_failed"

    def test_no_snapshot_and_failed_compute_raises(self):
        def boom() -> Dict[str, Any]:
            raise RuntimeError("upstream down")

        with pytest.raises(RuntimeError):
            weather_pool.get_snapshot(weather_pool.KEY_CURRENT, boom)

    def test_invalidate_forces_next_read_to_recompute(self):
        calls, compute = _counter({"status": "sunny"})
        weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)

        assert weather_pool.invalidate(weather_pool.KEY_CURRENT) == 1
        payload, meta = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)

        assert payload["seq"] == 2
        assert meta["hit"] == "refreshed"
        assert len(calls) == 2

    def test_disabled_pool_degrades_to_compute_every_time(self, monkeypatch):
        monkeypatch.setenv("WEATHER_POOL_ENABLED", "0")
        calls, compute = _counter({"status": "sunny"})

        first, _ = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)
        second, _ = weather_pool.get_snapshot(weather_pool.KEY_CURRENT, compute)

        assert first["seq"] == 1 and second["seq"] == 2   # 旧行为：每次都算
        assert weather_pool.read_snapshot(weather_pool.KEY_CURRENT) is None


class _FakeConfigService:
    def get_config(self, include_schema: bool = False) -> Dict[str, Any]:  # noqa: ARG002
        return {"items": [{"key": "STOCK_LIST", "value": "601318,000858"}]}


class TestEndpointContract:
    def test_current_weather_serves_pool_and_per_user_selection(self, monkeypatch):
        calls, compute = _counter({"status": "storm", "description": "国内外共振承压"})
        monkeypatch.setattr(weather_ep, "_compute_market_weather", compute)
        monkeypatch.setattr(weather_ep, "_compute_selected_stocks", lambda _svc: [{"code": "601318"}])

        first = weather_ep.get_current_weather(config_service=_FakeConfigService())
        second = weather_ep.get_current_weather(config_service=_FakeConfigService())

        assert first["status"] == "storm"
        assert first["pool"]["hit"] == "refreshed" and first["pool"]["refreshed"] is True
        assert first["selected_stocks"] == [{"code": "601318"}]   # 自选不进池子
        assert second["pool"]["hit"] == "fresh"
        assert second["selected_stocks"] == [{"code": "601318"}]
        assert len(calls) == 1
        # 池里存的是市场级那份，不含任何用户数据
        assert "selected_stocks" not in weather_pool.read_snapshot(weather_pool.KEY_CURRENT)["payload"]

    def test_forecast_refresh_flag_recomputes_and_stores(self, monkeypatch):
        calls, compute = _counter({"status": "ok", "direction": {"label": "up"}})
        monkeypatch.setattr(weather_ep, "_compute_forecast", compute)

        first = weather_ep.get_next_day_forecast(refresh=False)
        second = weather_ep.get_next_day_forecast(refresh=False)
        forced = weather_ep.get_next_day_forecast(refresh=True)
        third = weather_ep.get_next_day_forecast(refresh=False)

        assert first["pool"]["hit"] == "refreshed"
        assert second["pool"]["hit"] == "fresh"
        assert forced["pool"]["hit"] == "refreshed" and forced["pool"]["source"] == "user"
        assert third["pool"]["hit"] == "fresh" and third["direction"]["label"] == "up"
        assert len(calls) == 2                     # 只有 refresh=true 那一次重算了

    def test_weather_pool_jobs_expose_both_keys(self):
        jobs = weather_ep.weather_pool_jobs()
        assert set(jobs) == {weather_pool.KEY_CURRENT, weather_pool.KEY_FORECAST}
        assert all(callable(fn) for fn in jobs.values())

    def test_clear_weather_cache_only_drops_snapshots(self, monkeypatch):
        calls, compute = _counter({"status": "sunny"})
        monkeypatch.setattr(weather_ep, "_compute_market_weather", compute)
        monkeypatch.setattr(weather_ep, "_compute_selected_stocks", lambda _svc: [])
        weather_ep.get_current_weather(config_service=_FakeConfigService())

        weather_ep.clear_weather_cache()

        assert weather_pool.read_snapshot(weather_pool.KEY_CURRENT) is None
        weather_ep.get_current_weather(config_service=_FakeConfigService())
        assert len(calls) == 2                     # 刷新 = 重算并写回（而不是让全站重算）
