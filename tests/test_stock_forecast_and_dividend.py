# -*- coding: utf-8 -*-
"""
==========================================================
涨幅预测、分红红利机会与统一评估引擎 单元与集成测试
==========================================================
"""

import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from src.auth import refresh_auth_state
from src.config import Config
from src.services.dividend_opportunity_service import (
    DividendOpportunityService,
)
from src.services.trend_forecast_service import (
    TrendForecastService,
)
from src.services.unified_stock_engine_service import (
    UnifiedStockEngineService,
)
from src.storage import DatabaseManager


@pytest.fixture
def client():
    temp_dir = tempfile.TemporaryDirectory()
    temp_path = Path(temp_dir.name)
    db_path = temp_path / "test.db"
    env_path = temp_path / ".env"
    env_path.write_text(
        "\n".join([
            "STOCK_LIST=600519,000063",
            "ADMIN_AUTH_ENABLED=false",
            f"DATABASE_PATH={db_path}",
        ]) + "\n",
        encoding="utf-8",
    )
    os.environ["ENV_FILE"] = str(env_path)
    os.environ["DATABASE_PATH"] = str(db_path)
    os.environ["ADMIN_AUTH_ENABLED"] = "false"
    Config.reset_instance()
    DatabaseManager.reset_instance()
    refresh_auth_state()

    app = create_app(static_dir=temp_path / "static")
    test_client = TestClient(app)

    yield test_client

    DatabaseManager.reset_instance()
    Config.reset_instance()
    os.environ.pop("ENV_FILE", None)
    os.environ.pop("DATABASE_PATH", None)
    os.environ.pop("ADMIN_AUTH_ENABLED", None)
    refresh_auth_state()
    temp_dir.cleanup()


@pytest.fixture
def mock_kline_df():
    """生成 60 根模拟日线行情。"""
    dates = pd.date_range("2026-01-01", periods=60, freq="B")
    prices = [100.0 + i * 0.5 for i in range(60)]
    return pd.DataFrame({
        "open": prices,
        "high": [p + 2.0 for p in prices],
        "low": [p - 1.0 for p in prices],
        "close": prices,
        "volume": [1000000 + i * 10000 for i in range(60)],
        "amount": [100000000 for _ in range(60)],
    }, index=dates)


def test_trend_forecast_service(mock_kline_df):
    """测试未来 3 天上涨趋势与期望涨幅预测（涵盖交易范式、波动率区间与背离特征）。"""
    service = TrendForecastService(cache_ttl=60)
    with patch.object(service, "_fetch_daily_df", return_value=(mock_kline_df, "mock")):
        res = service.get_forecast("600519")
        assert res["available"] is True
        assert res["stock_code"] == "600519"
        assert isinstance(res["predicted_change_pct_3d"], float)
        assert 0.0 <= res["up_probability"] <= 100.0
        assert res["forecast_trend"] in ("强烈看多", "看多", "震荡", "看空", "强烈看空")
        assert res["trade_mode"] in ("right_trend", "left_reversal", "range_bound", "breakdown_bear")
        assert isinstance(res["price_range_3d"], list) and len(res["price_range_3d"]) == 2
        assert res["price_range_3d"][0] <= res["price_range_3d"][1]
        assert isinstance(res["reasons"], list)
        assert len(res["reasons"]) > 0
        assert 0 <= res["confidence"] <= 100
        assert res["confidence_components"]["evidence_score"] >= 0
        assert set(res["horizon_forecasts"]).issubset({"1d", "3d"})
        assert res["bull_bear_ratio"] is not None
        assert "data_freshness" in res
        assert res["as_of_date"]

        # 测试批量与缓存
        batch_res = service.get_forecasts(["600519"])
        assert len(batch_res) == 1
        assert batch_res[0]["stock_code"] == "600519"
        assert batch_res[0]["available"] is True


def test_dividend_opportunity_service():
    """测试分红红利机会与权益获取条件。"""
    service = DividendOpportunityService(cache_ttl=60)

    # 1. 模拟高股息标的
    mock_fund = {
        "earnings": {
            "dividend": {
                "ttm_cash_dividend_per_share": 5.20,
                "ttm_dividend_yield_pct": 5.8,
                "events": [
                    {
                        "record_date": "2026-08-20",
                        "ex_dividend_date": "2026-08-21",
                        "cash_dividend_per_share": 0.52,
                        "plan_text": "10派5.20元",
                    }
                ],
            }
        }
    }
    # 行情 mock 必须是真实类型：get_realtime_quote 返回 UnifiedRealtimeQuote
    # （data_provider/realtime_types.py 的 dataclass），下游按 quote.name / quote.price
    # 属性取值。原先用 {"stock_name":..., "current_price":...} 这种 dict 固化了
    # 「行情是 dict」的过时假设，会让被测代码抛 AttributeError 并被兜底分支吞掉，
    # 断言便长期看不住真实的失败。
    from data_provider.realtime_types import UnifiedRealtimeQuote
    mock_quote = UnifiedRealtimeQuote(code="600519", name="贵州茅台", price=100.0)

    with patch.object(service, "_fetch_stock_dividend_data", return_value=mock_fund), \
         patch.object(service, "_fetch_stock_quote", return_value=mock_quote):
        opp = service.get_opportunity("600519")
        assert opp["has_dividend_opportunity"] is True
        assert "10派" in opp["dividend_amount_text"] or "股息率" in opp["dividend_amount_text"]
        assert opp["dividend_yield_pct"] > 0
        assert len(opp["harvest_condition"]) > 0

        # 批量
        batch_opps = service.get_opportunities(["600519"])
        assert len(batch_opps) == 1
        assert batch_opps[0]["has_dividend_opportunity"] is True


def test_dividend_bundle_cache_reused(monkeypatch):
    """分红原始 bundle 应命中缓存：TTL 内重复请求不得再次外呼东财。"""
    from src.services import dividend_opportunity_service as mod

    calls = {"count": 0}

    class FakeAdapter:
        def get_dividend_bundle(self, code):
            calls["count"] += 1
            return {
                "earnings": {
                    "dividend": {
                        "ttm_cash_dividend_per_share": 1.25,
                        "ttm_dividend_yield_pct": 2.0,
                        "events": [],
                    }
                }
            }

    monkeypatch.setattr(
        "data_provider.fundamental_adapter.AkshareFundamentalAdapter", FakeAdapter
    )
    mod._bundle_cache.clear()
    try:
        first = mod.DividendOpportunityService._fetch_stock_dividend_data("600519")
        second = mod.DividendOpportunityService._fetch_stock_dividend_data("600519")
    finally:
        mod._bundle_cache.clear()

    assert calls["count"] == 1
    assert second == first
    assert first["earnings"]["dividend"]["ttm_cash_dividend_per_share"] == 1.25


def test_dividend_opportunity_single_flight_per_code():
    """同一代码的并发请求只触发一次底层分红抓取。"""
    import concurrent.futures
    import threading
    import time

    service = DividendOpportunityService(cache_ttl=60)
    calls = {"count": 0}
    lock = threading.Lock()
    started = threading.Event()
    release = threading.Event()

    def slow_fetch(_code: str):
        with lock:
            calls["count"] += 1
        started.set()
        release.wait(timeout=2.0)
        return {"earnings": {"dividend": {"ttm_cash_dividend_per_share": 0.3, "events": []}}}

    with patch.object(service, "_fetch_stock_dividend_data", side_effect=slow_fetch), \
         patch.object(service, "_fetch_stock_quote", return_value=None):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(service.get_opportunity, "600519")
            assert started.wait(timeout=1.0)
            second = executor.submit(service.get_opportunity, "600519")
            time.sleep(0.05)
            release.set()
            result_one = first.result(timeout=2.0)
            result_two = second.result(timeout=2.0)

    assert calls["count"] == 1
    assert result_one["stock_code"] == "600519"
    assert result_two["stock_code"] == "600519"


def test_unified_stock_engine_service(mock_kline_df):
    """测试统一高效个股评估预测系统调度。"""
    service = UnifiedStockEngineService()

    # 模拟单只评估
    with patch("src.services.engine_signal_service.EngineSignalService._fetch_daily_df", return_value=(mock_kline_df, "mock")), \
         patch("src.services.trend_forecast_service.TrendForecastService._fetch_daily_df", return_value=(mock_kline_df, "mock")):
        start_res = service.start_evaluation(codes=["600519", "00700"], force=True)
        assert start_res["status"] == "started"
        assert start_res["total"] == 2

        # 等待后台多线程运行完毕
        time.sleep(1.0)
        status = service.get_status()
        assert status["progress"]["total"] == 2


def test_api_forecast_and_dividend_endpoints(client, mock_kline_df):
    """测试 FastAPI 路由端点集成。"""
    with patch("src.services.trend_forecast_service.TrendForecastService._fetch_daily_df", return_value=(mock_kline_df, "mock")):
        # 1. 3日预测端点
        fc_res = client.get("/api/v1/stocks/trend-forecasts?codes=600519,00700")
        assert fc_res.status_code == 200
        fc_data = fc_res.json()
        assert "items" in fc_data
        assert len(fc_data["items"]) == 2

        # 2. 分红红利机会端点
        div_res = client.get("/api/v1/stocks/dividend-opportunities?codes=600519")
        assert div_res.status_code == 200
        div_data = div_res.json()
        assert "items" in div_data
        assert len(div_data["items"]) == 1

        # 3. 启动评估端点
        eval_res = client.post("/api/v1/stocks/engine-evaluation/start", json={"codes": ["600519"]})
        assert eval_res.status_code == 200
        eval_data = eval_res.json()
        assert eval_data["status"] in ("started", "already_running")

        # 4. 查询评估状态
        st_res = client.get("/api/v1/stocks/engine-evaluation/status")
        assert st_res.status_code == 200
        st_data = st_res.json()
        assert "progress" in st_data
