# -*- coding: utf-8 -*-
"""清系统缓存：统一清理服务与天气缓存清理测试。

天气这块 2026-10-16 起改成**公共池**（`src/services/weather_pool.py`）：
「清缓存」不再是清进程内字典，而是**删掉池内快照**，下一次读会重算并写回（用户刷新 =
把最新结果写进全站共用的那一份）。
"""

import pytest

from api.v1.endpoints.weather import clear_weather_cache
from src.services import weather_pool
from src.services.system_cache_service import clear_system_caches


@pytest.fixture(autouse=True)
def _isolated_pool(tmp_path, monkeypatch):
    monkeypatch.setenv("WEATHER_POOL_PATH", str(tmp_path / "weather_pool.db"))
    monkeypatch.setenv("WEATHER_POOL_ENABLED", "1")
    yield


def test_clear_weather_cache_drops_pool_snapshots():
    weather_pool.write_snapshot(weather_pool.KEY_CURRENT, {"status": "sunny"}, source="test")
    weather_pool.write_snapshot(weather_pool.KEY_FORECAST, {"status": "ok"}, source="test")

    clear_weather_cache()

    assert weather_pool.read_snapshot(weather_pool.KEY_CURRENT) is None
    assert weather_pool.read_snapshot(weather_pool.KEY_FORECAST) is None


def test_clear_system_caches_clears_weather():
    weather_pool.write_snapshot(weather_pool.KEY_CURRENT, {"status": "rain"}, source="test")

    result = clear_system_caches()

    assert "weather" in result["cleared"]
    assert "stock_index_loader" in result["cleared"]
    assert weather_pool.read_snapshot(weather_pool.KEY_CURRENT) is None
    assert result["timestamp"] > 0
