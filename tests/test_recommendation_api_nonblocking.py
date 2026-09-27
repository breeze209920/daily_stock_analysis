# -*- coding: utf-8 -*-
"""Regression test for the legacy recommendation endpoint event-loop contract."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import patch

from api.v1.endpoints import recommendation


class _SlowRecommendationService:
    def generate_daily_recommendation(self) -> dict:
        time.sleep(0.2)
        return {
            "stocks": [
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "current_price": 1500.0,
                    "is_top_pick": True,
                    "predicted_3d_up_prob": 0.7,
                    "predicted_3d_increase": "+2.0%",
                    "predicted_5d_up_prob": 0.75,
                    "predicted_5d_increase": "+3.0%",
                    "confidence_interval": "90%",
                    "accuracy_rate": 0.7,
                    "reason": "测试",
                }
            ],
            "market_overview": "测试",
            "source": "dynamic",
            "risk_warning": "测试",
            "candidate_pool_size": 1,
        }


def test_single_stock_fetch_failure_does_not_break_recommendation() -> None:
    """单只标的全部数据源失败时跳过该标的，其余推荐照常返回（不再整单 500）。"""
    import pandas as pd

    from data_provider.base import DataFetchError
    from src.services.recommendation_service import RecommendationService

    candidates = [
        {"code": "603116", "name": "红蜻蜓", "is_holding": False},
        {"code": "603937", "name": "丽岛新材", "is_holding": False},
        {"code": "600519", "name": "贵州茅台", "is_holding": False},
    ]

    class _Screening:
        def _evaluate_stock_4d(self, code: str) -> dict:
            return {
                "code": code,
                "name": code,
                "composite_score": 80.0,
                "price": 10.0,
                "reason": "测试",
            }

    class _Manager:
        def __init__(self) -> None:
            self.failed: list[str] = []

        def get_daily_data(self, code: str, days: int = 60, **kwargs):
            if code == "603116":
                self.failed.append(code)
                raise DataFetchError(f"所有数据源获取 {code} 失败:\nstub")
            return pd.DataFrame({"close": [10.0, 10.5, 11.0]}), "stub"

    service = RecommendationService()
    service.screening_service = _Screening()
    service.data_manager = _Manager()

    with (
        patch(
            "src.services.recommendation_service._build_candidate_pool",
            return_value=candidates,
        ),
        patch("src.services.recommendation_service.persist_recommendations"),
        patch("src.services.pre_market_playbook_service.PreMarketPlaybookService") as pb,
        patch("src.services.stock_value_service.StockValueService") as value_svc,
        patch(
            "src.services.prediction_verification_service.PredictionVerificationService"
        ) as pv,
    ):
        pb.return_value.get_latest_playbook.return_value = {}
        value_svc.get_latest_market_sentiment.return_value = None
        pv.return_value.get_stock_hit_rate.return_value = None
        result = service.generate_daily_recommendation()

    codes = [s["code"] for s in result["stocks"]]
    assert service.data_manager.failed == ["603116"]
    assert "603116" not in codes  # 取数失败的标的被跳过
    assert set(codes) == {"603937", "600519"}  # 其余推荐照常返回


def test_daily_recommendation_offloads_blocking_service_from_event_loop() -> None:
    async def scenario() -> None:
        with (
            patch(
                "src.services.market_scan_service.get_cached_picks",
                return_value={},
            ),
            patch(
                "src.services.recommendation_service.RecommendationService",
                _SlowRecommendationService,
            ),
        ):
            recommendation._cached_legacy = None
            recommendation._cached_legacy_date = None
            task = asyncio.create_task(
                recommendation.get_daily_recommendation(use_cache=False)
            )
            await asyncio.sleep(0.02)
            assert task.done() is False
            result = await task
            assert result.source == "dynamic"
            assert result.stocks[0].code == "600519"

    asyncio.run(scenario())
