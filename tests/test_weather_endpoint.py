# -*- coding: utf-8 -*-
"""天气端点与全球方向打通单元测试。"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.weather import clear_weather_cache, router


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/weather")
    clear_weather_cache()
    return TestClient(app)


def test_get_current_weather_with_global_context(client, monkeypatch):
    """测试天气端点成功融合全球研判数据并输出 global_context。"""
    from src.services.pre_market_service import PreMarketAnalysisService

    mock_pm = [{
        "record_date": "2026-08-19",
        "global_score": 1.25,
        "risk_posture": "risk_on",
        "posture_label": "外围偏多",
        "index_groups": [
            {
                "region": "us",
                "label": "隔夜美股",
                "indices": [
                    {"code": "IXIC", "name": "纳斯达克", "change_pct": 1.52},
                    {"code": "SPX", "name": "标普500", "change_pct": 0.85},
                ]
            }
        ],
        "transmission_channels": [
            {
                "channel_id": "tech_growth",
                "name": "科技成长通道",
                "intensity": "极强",
                "transmission_logic": "纳指强劲上行提振A股半导体与AI"
            }
        ]
    }]

    monkeypatch.setattr(PreMarketAnalysisService, "get_latest", lambda self, limit=1: mock_pm)
    clear_weather_cache()

    response = client.get("/api/v1/weather/current")
    assert response.status_code == 200
    data = response.json()

    assert "status" in data
    assert "temperature" in data
    assert "global_context" in data
    gc = data["global_context"]
    assert gc is not None
    assert gc["global_score"] == 1.25
    assert gc["risk_posture"] == "risk_on"
    assert gc["posture_label"] == "外围偏多"
    assert len(gc["drivers"]) >= 2
    assert gc["drivers"][0]["code"] == "IXIC"


def test_get_current_weather_fallback_without_global_data(client, monkeypatch):
    """测试全球研判数据缺失时，天气端点平滑降级（仍能输出基础天气）。"""
    from src.services.pre_market_service import PreMarketAnalysisService

    monkeypatch.setattr(PreMarketAnalysisService, "get_latest", lambda self, limit=1: [])
    clear_weather_cache()

    response = client.get("/api/v1/weather/current")
    assert response.status_code == 200
    data = response.json()

    assert "status" in data
    assert "temperature" in data
    assert data["global_context"] is None
