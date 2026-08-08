# -*- coding: utf-8 -*-
"""清系统缓存：统一清理服务与天气缓存清理测试。"""

from api.v1.endpoints.weather import _weather_cache, clear_weather_cache
from src.services.system_cache_service import clear_system_caches


def test_clear_weather_cache_resets_cache():
    _weather_cache["data"] = {"status": "sunny", "temperature": 25}
    _weather_cache["timestamp"] = 1234.5

    clear_weather_cache()

    assert _weather_cache["data"] is None
    assert _weather_cache["timestamp"] == 0


def test_clear_system_caches_clears_weather():
    _weather_cache["data"] = {"status": "rain", "temperature": 10}
    _weather_cache["timestamp"] = 999.0

    result = clear_system_caches()

    assert "weather" in result["cleared"]
    assert "stock_index_loader" in result["cleared"]
    assert _weather_cache["data"] is None
    assert _weather_cache["timestamp"] == 0
    assert result["timestamp"] > 0
