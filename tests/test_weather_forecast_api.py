# -*- coding: utf-8 -*-
"""大盘天气·次日预报接口契约与降级行为测试（采集层全部打桩）。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.weather import clear_weather_cache, router
from src.services import market_weather_forecast_service as forecast_mod
from src.services.market_weather_forecast_service import (
    CapitalSnapshot,
    ForecastInputs,
    GlobalSnapshot,
    IndexSnapshot,
    MarketProxyPoint,
    SentimentSnapshot,
)


@pytest.fixture
def client():
    forecast_mod.reset_service_for_tests()
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/weather")
    clear_weather_cache()
    yield TestClient(app)
    forecast_mod.reset_service_for_tests()


def _stub_inputs(now: datetime | None = None) -> ForecastInputs:
    moment = now or datetime(2026, 10, 15, 9, 30)
    history = tuple(
        MarketProxyPoint(
            trade_date=(moment.date() - timedelta(days=20 - offset)).isoformat(),
            stock_count=5000,
            avg_pct=0.4,
            up_count=3100,
            down_count=1800,
            limit_up_count=70,
            limit_down_count=8,
            total_amount_yi=15000.0 + offset * 50,
        )
        for offset in range(20)
    )
    return ForecastInputs(
        as_of=moment,
        anchor_trade_date=history[-1].trade_date,
        target_trade_date=(moment.date() + timedelta(days=1)).isoformat(),
        market_history=history,
        market_history_source="stub",
        index=IndexSnapshot(
            symbol="sh000001",
            name="上证指数",
            close=3800.0,
            change_pct=0.5,
            trend="UP",
            signal_score=66.0,
            ma20=3740.0,
            volume_ratio_5d=1.15,
            as_of=history[-1].trade_date,
        ),
        regime={"features": {"amplitude_pct20": 1.1}},
        review_stats={"up_count": 3100, "down_count": 1800, "limit_up_count": 70, "limit_down_count": 8},
        capital=CapitalSnapshot(northbound_net_yi=60.0, margin_change_yi=30.0),
        sentiment=SentimentSnapshot(profit_effect_score=7.0, fry_board_rate_pct=15.0),
        global_snapshot=GlobalSnapshot(global_score=0.8, risk_posture="risk_on"),
    )


def test_forecast_endpoint_contract(client, monkeypatch):
    calls = {"n": 0}

    class _StubService(forecast_mod.MarketWeatherForecastService):
        def collect_inputs(self, *, now=None):
            calls["n"] += 1
            return _stub_inputs(now)

    monkeypatch.setattr(
        forecast_mod, "MarketWeatherForecastService", _StubService
    )
    forecast_mod.reset_service_for_tests()
    clear_weather_cache()

    response = client.get("/api/v1/weather/forecast?refresh=true")
    assert response.status_code == 200
    data = response.json()

    assert data["schema_version"] == "market-weather-forecast-v1"
    assert data["status"] in {"ok", "partial"}
    assert data["target_trade_date"]
    assert data["target_status"] in {"upcoming", "in_progress", "past"}
    assert data["direction"]["label"] in {"up", "down", "sideways"}
    assert 0.0 <= data["direction"]["probabilities"]["up"] <= 1.0
    assert data["volatility"]["points"]["pred_low"] < data["volatility"]["points"]["pred_high"]
    assert data["volume"]["status"] in {"ok", "partial"}
    assert data["capital_flow"]["label"] in {"净流入", "净流出", "中性", "数据不足"}
    assert data["sentiment"]["label"] in {"情绪偏暖", "情绪偏冷", "情绪中性", "数据不足"}
    assert len(data["dimensions"]) == len(forecast_mod.DIMENSION_WEIGHTS)
    assert data["data_support"]["available_dimensions"] >= 5
    assert data["data_support"]["missing_keys"] == []
    assert data["explain"]["summary"]
    assert "不构成投资建议" in data["disclaimer"]
    assert calls["n"] == 1


def test_forecast_endpoint_caches_until_refresh(client, monkeypatch):
    calls = {"n": 0}

    class _StubService(forecast_mod.MarketWeatherForecastService):
        def collect_inputs(self, *, now=None):
            calls["n"] += 1
            return _stub_inputs(now)

    monkeypatch.setattr(forecast_mod, "MarketWeatherForecastService", _StubService)
    forecast_mod.reset_service_for_tests()
    clear_weather_cache()

    assert client.get("/api/v1/weather/forecast").status_code == 200
    assert client.get("/api/v1/weather/forecast").status_code == 200
    assert calls["n"] == 1

    assert client.get("/api/v1/weather/forecast?refresh=true").status_code == 200
    assert calls["n"] == 2

    clear_weather_cache()
    assert client.get("/api/v1/weather/forecast").status_code == 200
    assert calls["n"] == 3


def test_forecast_endpoint_degrades_without_raising(client, monkeypatch):
    class _EmptyService(forecast_mod.MarketWeatherForecastService):
        def collect_market_history(self):
            return [], "", ["日线仓库不存在"]

        def collect_review(self):
            return {
                "index": None,
                "regime": {},
                "review_stats": {},
                "capital": None,
                "global_snapshot": None,
                "as_of": None,
                "missing": ["大盘复盘记录"],
                "notes": ["尚无大盘复盘落库记录"],
            }

        def collect_sentiment(self):
            return None, ["短复盘情绪读取失败"]

        def collect_dragon_tiger(self):
            return None, None, None

        def collect_inputs(self, *, now=None):
            history, source, notes = self.collect_market_history()
            review = self.collect_review()
            sentiment, sentiment_notes = self.collect_sentiment()
            return ForecastInputs(
                as_of=now or datetime(2026, 10, 15, 9, 30),
                anchor_trade_date=None,
                target_trade_date=None,
                market_history=tuple(history),
                market_history_source=source,
                index=review.get("index"),
                regime={},
                review_stats={},
                capital=None,
                sentiment=sentiment,
                global_snapshot=None,
                notes=tuple(notes + sentiment_notes),
                missing=("全部上游不可用",),
            )

    monkeypatch.setattr(forecast_mod, "MarketWeatherForecastService", _EmptyService)
    forecast_mod.reset_service_for_tests()
    clear_weather_cache()

    response = client.get("/api/v1/weather/forecast?refresh=true")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "insufficient_data"
    assert data["direction"]["label"] == "unknown"
    assert data["direction"]["probabilities"] == {"up": None, "flat": None, "down": None}
    assert data["data_support"]["completeness"] == 0.0
    assert data["data_support"]["missing_dimensions"]
    assert data["explain"]["risks"], "降级原因必须可解释"


def test_forecast_endpoint_survives_collector_exception(client, monkeypatch):
    class _BoomService(forecast_mod.MarketWeatherForecastService):
        def collect_inputs(self, *, now=None):
            raise RuntimeError("warehouse locked")

    monkeypatch.setattr(forecast_mod, "MarketWeatherForecastService", _BoomService)
    forecast_mod.reset_service_for_tests()
    clear_weather_cache()

    response = client.get("/api/v1/weather/forecast?refresh=true")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "insufficient_data"
    assert "warehouse locked" in " ".join(data["data_support"]["notes"])
