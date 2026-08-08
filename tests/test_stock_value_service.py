# -*- coding: utf-8 -*-
"""个股价值时效评估：评级分档、评估算法、信号与时效窗口。"""

from datetime import datetime

from src.services.stock_value_service import (
    assess_stock_timing,
    current_assessment_session,
    decision_from_rating,
    rating_from_score,
)


def _bars(start: float, end: float, n: int = 60) -> list:
    """生成 n 根单调日K（含 open/high/low/close/volume/pct_chg）。"""
    step = (end - start) / max(n - 1, 1)
    bars = []
    for i in range(n):
        close = round(start + step * i, 3)
        bars.append({
            "date": f"2026-01-{i + 1:02d}",
            "open": round(close - step * 0.5, 3),
            "high": round(close + 0.4, 3),
            "low": round(close - 0.4, 3),
            "close": close,
            "volume": 1000000 + i * 10000,
            "pct_chg": round(step / max(close, 0.01) * 100, 3),
        })
    return bars


class TestRatingMapping:
    def test_rating_bands(self):
        assert rating_from_score(75) == "high"
        assert rating_from_score(62) == "high"
        assert rating_from_score(55) == "medium"
        assert rating_from_score(44.9) == "low"
        assert rating_from_score(20) == "low"

    def test_decision_mapping(self):
        assert decision_from_rating("high") == "buy"
        assert decision_from_rating("medium") == "hold"
        assert decision_from_rating("low") == "avoid"
        assert decision_from_rating(None) is None


class TestAssessmentWindow:
    def test_open_window(self):
        now = datetime(2026, 8, 4, 9, 40)
        assert current_assessment_session(now) == "open"

    def test_close_window(self):
        now = datetime(2026, 8, 4, 15, 15)
        assert current_assessment_session(now) == "close"

    def test_outside_window(self):
        now = datetime(2026, 8, 4, 11, 0)
        assert current_assessment_session(now) is None


class TestAssessStockTiming:
    def test_uptrend_high_rating(self):
        result = assess_stock_timing("600519", "贵州茅台", {"volume_ratio": 1.5, "turnover_rate": 3.0}, _bars(10, 30), market_score=70)
        assert result["data_status"] == "ok"
        assert result["rating"] == "high"
        assert result["decision"] == "buy"
        assert result["decision_label"] == "值得入手"
        assert result["score"] > 62

    def test_downtrend_low_rating(self):
        result = assess_stock_timing("600000", "浦发银行", {"volume_ratio": 0.5}, _bars(30, 8), market_score=40)
        assert result["rating"] == "low"
        assert result["decision"] == "avoid"
        assert result["decision_label"] == "完全远离"
        assert result["score"] < 45

    def test_insufficient_data(self):
        result = assess_stock_timing("600000", "测试", None, [], market_score=50)
        assert result["data_status"] == "insufficient"
        assert result["rating"] is None

    def test_upgrade_direction_detected(self):
        result = assess_stock_timing("600519", "贵州茅台", {}, _bars(10, 30), market_score=70, prev_rating="low")
        assert result["changed"] is True
        assert result["change_direction"] == "upgrade"

    def test_downgrade_direction_detected(self):
        result = assess_stock_timing("600000", "浦发银行", {}, _bars(30, 8), market_score=40, prev_rating="high")
        assert result["changed"] is True
        assert result["change_direction"] == "downgrade"

    def test_sell_signal_when_below_stop(self):
        bars = _bars(10, 30)
        # 把最新价压到接近前期低点之下，触发止损信号
        bars[-1]["close"] = bars[0]["low"] - 0.5
        bars[-1]["low"] = bars[0]["low"] - 0.5
        result = assess_stock_timing("600519", "贵州茅台", {}, bars, market_score=60, prev_rating="high")
        assert "止损" in result["sell_signal"] or "远离" in result["sell_signal"]

    def test_deterministic(self):
        a = assess_stock_timing("600519", "贵州茅台", {"volume_ratio": 1.2}, _bars(10, 25), market_score=65)
        b = assess_stock_timing("600519", "贵州茅台", {"volume_ratio": 1.2}, _bars(10, 25), market_score=65)
        assert a["score"] == b["score"]
        assert a["rating"] == b["rating"]

    def test_factors_present(self):
        result = assess_stock_timing("600519", "贵州茅台", {}, _bars(10, 30), market_score=70)
        assert set(result["factors"]) == {"trend", "momentum", "position", "volume", "market"}
        assert result["support_price"] > 0
        assert result["resistance_price"] >= result["support_price"]
