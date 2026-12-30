# -*- coding: utf-8 -*-
"""大屏 OHLC 四价预测 / 周报 / 能力开关的纯逻辑单测（离线，不触网）。"""

from __future__ import annotations

import math

import pytest

from src.services import dashboard_features
from src.services.ohlc_forecast import (
    build_ohlc_forecast,
    price_limit_pct_for,
    summarize_deviation,
    validate_ohlc,
    verify_forecast,
)
from src.services.weekly_report import (
    build_weekly_report,
    load_weekly_report,
    normalize_daily_bars,
    resample_weekly,
    save_weekly_report,
)


def _daily(n: int = 40, step: float = 0.4) -> list:
    bars = []
    price = 100.0
    for index in range(n):
        open_ = price
        close = open_ + step
        bars.append({
            "date": f"2026-{1 + index // 28:02d}-{1 + index % 28:02d}",
            "open": open_,
            "high": max(open_, close) + 0.6,
            "low": min(open_, close) - 0.6,
            "close": close,
            "volume": 1000 + index,
        })
        price = close
    return bars


class TestOhlcForecast:
    def test_forecast_is_valid_ohlc_and_within_limit(self) -> None:
        forecast = build_ohlc_forecast(_daily(), {"score": 70, "action": "buy", "weekly_trend": "up"}, code="600519")
        assert forecast["available"] is True
        assert forecast["valid"] is True, forecast["issues"]
        assert forecast["high"] >= max(forecast["open"], forecast["close"])
        assert forecast["low"] <= min(forecast["open"], forecast["close"])
        assert forecast["low"] > 0
        assert forecast["limit_pct"] == 10.0

    def test_insufficient_bars_is_not_fabricated(self) -> None:
        forecast = build_ohlc_forecast(_daily()[:1], {"score": 80}, code="600519")
        assert forecast["available"] is False
        assert "open" not in forecast

    def test_bullish_reasoning_raises_close_vs_bearish(self) -> None:
        bars = _daily()
        bullish = build_ohlc_forecast(bars, {"score": 90, "action": "strong_buy", "weekly_trend": "up"}, code="600519")
        bearish = build_ohlc_forecast(bars, {"score": 10, "action": "strong_sell", "weekly_trend": "down"}, code="600519")
        assert bullish["close"] > bearish["close"]
        assert bullish["confidence"]["level"] in ("高", "中", "低")

    def test_model_reference_blends_close_drift(self) -> None:
        bars = _daily()
        solo = build_ohlc_forecast(bars, {"score": 50}, code="600519")
        assert solo["model_reference"]["applied"] is False
        bullish = build_ohlc_forecast(
            bars, {"score": 50}, code="600519",
            reference_change_pct=4.0, reference_weight=0.25,
        )
        assert bullish["model_reference"]["applied"] is True
        assert bullish["model_reference"]["change_pct"] == 4.0
        # 漂移 = 0.75 × 集成漂移 + 0.25 × 4%
        expected = 0.75 * solo["inputs"]["drift_pct"] + 0.25 * 4.0
        assert bullish["inputs"]["drift_pct"] == pytest.approx(expected, abs=0.01)
        assert bullish["close"] > solo["close"]
        assert bullish["valid"] is True

    def test_model_reference_weight_zero_keeps_legacy_behavior(self) -> None:
        bars = _daily()
        solo = build_ohlc_forecast(bars, {"score": 50}, code="600519")
        reference = build_ohlc_forecast(
            bars, {"score": 50}, code="600519",
            reference_change_pct=4.0, reference_weight=0.0,
        )
        assert reference["model_reference"]["applied"] is False
        assert reference["close"] == solo["close"]

    def test_price_limit_by_board(self) -> None:
        assert price_limit_pct_for("600519") == 10.0
        assert price_limit_pct_for("300750") == 20.0
        assert price_limit_pct_for("688981") == 20.0
        assert price_limit_pct_for("830799") == 30.0

    def test_price_limit_delegates_market_suffix_and_st_rules(self) -> None:
        assert price_limit_pct_for("600519.SH", name="*ST 示例") == 5.0
        assert price_limit_pct_for("300750.SZ", name="ST 示例") == 20.0
        assert price_limit_pct_for("HK00700") is None
        assert price_limit_pct_for("AAPL") is None

    def test_unknown_forecast_target_does_not_guess_next_session(self) -> None:
        from src.services.ohlc_forecast import _forecast_limit_date

        assert _forecast_limit_date(_daily(), "unknown-target") is None

    def test_forecast_leaves_non_cn_and_no_limit_window_uncapped(self, monkeypatch) -> None:
        from datetime import date

        import src.core.price_limit as core_price_limit
        import src.services.ohlc_forecast as forecast_module

        target_date = date(2026, 12, 21)
        monkeypatch.setattr(
            forecast_module, "_forecast_limit_date", lambda bars, target: target_date
        )
        seen = {}

        def in_window(code, as_of=None):
            seen["code"] = code
            seen["as_of"] = as_of
            return code == "301686"

        monkeypatch.setattr(core_price_limit, "in_no_limit_window", in_window)
        ipo = build_ohlc_forecast(_daily(), {"score": 90}, code="301686")
        overseas = build_ohlc_forecast(_daily(), {"score": 90}, code="AAPL")

        assert seen == {"code": "301686", "as_of": target_date}
        assert ipo["limit_pct"] is None
        assert ipo["band"] is None
        assert ipo["valid"] is True
        assert overseas["limit_pct"] is None
        assert overseas["band"] is None
        assert overseas["valid"] is True

    def test_validate_rejects_broken_ohlc(self) -> None:
        issues = validate_ohlc({"open": 10, "high": 9, "low": 11, "close": 10, "prev_close": 10})
        assert issues

    def test_verify_grades_and_deviation(self) -> None:
        forecast = {"prev_close": 100.0, "open": 100.2, "high": 102.0, "low": 99.5, "close": 101.5}
        actual = {"open": 100.3, "high": 101.8, "low": 99.6, "close": 101.2}
        result = verify_forecast(forecast, actual)
        assert result["available"] is True
        assert result["direction_ok"] is True
        assert result["grade"] in ("精准", "标准")

        wrong = verify_forecast(forecast, {"open": 100.0, "high": 100.1, "low": 96.0, "close": 96.5})
        assert wrong["grade"] == "错误"

    def test_market_index_is_the_core_anchor(self) -> None:
        """大盘指数 OHLC 是个股四价的波动 / 动量锚：接入后 ATR 向指数收敛且四价仍自洽。"""
        stock = _daily(step=0.1)
        market = _daily(step=2.0)

        solo = build_ohlc_forecast(stock, {"score": 50}, code="600519")
        anchored = build_ohlc_forecast(
            stock,
            {"score": 50},
            code="600519",
            market_bars=market,
            market_code="SH000001",
        )

        assert solo["market"] == {"available": False, "code": None}
        assert anchored["market"]["available"] is True
        assert anchored["market"]["code"] == "SH000001"
        assert anchored["market"]["weight"] == 0.35
        assert anchored["inputs"]["atr_pct"] > solo["inputs"]["atr_pct"]
        assert anchored["valid"] is True, anchored["issues"]

    def test_market_anchor_falls_back_to_stock_only(self) -> None:
        """指数缺数据时完全按个股口径计算，数值与未接入大盘锚时逐字段一致。"""
        stock = _daily()
        solo = build_ohlc_forecast(stock, {"score": 60}, code="600519")
        empty = build_ohlc_forecast(
            stock,
            {"score": 60},
            code="600519",
            market_bars=[],
            market_code="SH000001",
        )

        assert empty["market"]["available"] is False
        assert empty["close"] == solo["close"]
        assert empty["inputs"] == solo["inputs"]

    def test_market_index_code_mapping(self) -> None:
        """A 股个股用上证指数当锚；指数自身与港美股不注入。"""
        from api.v1.endpoints.dashboard import _market_index_code

        assert _market_index_code("600519") == "SH000001"
        assert _market_index_code("000001") == "SH000001"
        assert _market_index_code("SZ000001") == "SH000001"
        assert _market_index_code("SH000001") == ""
        assert _market_index_code("hk00700") == ""
        assert _market_index_code("AAPL") == ""

    def test_summarize_deviation(self) -> None:
        rows = [
            verify_forecast({"prev_close": 100, "open": 100, "high": 101, "low": 99, "close": 100.5},
                            {"open": 100, "high": 101, "low": 99, "close": 100.6}),
            verify_forecast({"prev_close": 100, "open": 100, "high": 101, "low": 99, "close": 100.5},
                            {"open": 100, "high": 101, "low": 99, "close": 100.4}),
        ]
        summary = summarize_deviation(rows)
        assert summary["verified"] == 2
        assert summary["mape_mean_pct"] is not None
        assert summary["fields"]["close"]["hit_1pct_rate"] == 100.0


class TestWeeklyReport:
    def test_normalize_drops_broken_rows(self) -> None:
        rows = normalize_daily_bars([
            {"date": "2026-01-05", "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 1},
            {"date": "bad-date", "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 1},
            {"date": "2026-01-06", "open": 10, "high": 9, "low": 11, "close": 10.5, "volume": 1},
        ])
        assert len(rows) == 1

    def test_resample_weekly_aggregates_friday(self) -> None:
        rows = normalize_daily_bars(_daily(60))
        weekly = resample_weekly(rows)
        assert weekly
        assert all({"date", "open", "high", "low", "close", "volume"} <= set(bar) for bar in weekly)
        # 周线最高 >= 开盘/收盘，最低 <= 开盘/收盘
        assert all(bar["high"] >= max(bar["open"], bar["close"]) for bar in weekly)
        assert all(bar["low"] <= min(bar["open"], bar["close"]) for bar in weekly)

    def test_build_report_metrics(self) -> None:
        report = build_weekly_report(_daily(300), code="600519", name="贵州茅台", source="unit")
        assert report["available"] is True
        assert report["metrics"]["available"] is True
        assert report["metrics"]["weeks"] >= 8
        assert report["metrics"]["trend"] in ("up", "down", "flat")
        assert report["as_of"] == report["bars"][-1]["date"]

    def test_store_roundtrip(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("DSA_WEEKLY_REPORT_DIR", str(tmp_path))
        report = build_weekly_report(_daily(120), code="600519", source="unit")
        save_weekly_report(report)
        loaded = load_weekly_report("600519")
        assert loaded is not None
        assert loaded["schema_version"] == 1
        assert math.isclose(loaded["metrics"]["last_close"], report["metrics"]["last_close"])


class TestCapabilities:
    def test_defaults_all_enabled(self, monkeypatch) -> None:
        for key in ("DSA_WEATHER_ENABLED", "DSA_WEEKLY_REPORT_ENABLED", "DSA_OHLC_FORECAST_ENABLED"):
            monkeypatch.delenv(key, raising=False)
        caps = dashboard_features.capabilities()
        assert caps["weather_enabled"] is True
        assert caps["weekly_report_enabled"] is True
        assert caps["ohlc_forecast_enabled"] is True

    def test_flags_can_disable_weather(self, monkeypatch) -> None:
        monkeypatch.setenv("DSA_WEATHER_ENABLED", "false")
        assert dashboard_features.weather_enabled() is False
        assert "weather_enabled" in dashboard_features.capabilities()
