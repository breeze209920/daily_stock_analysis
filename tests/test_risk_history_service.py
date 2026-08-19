# -*- coding: utf-8 -*-
"""风险简报服务单测：历史案例对比 / 市场趋势评级 / 行业归属。"""

from typing import List

from src.services.risk_history_service import (
    _classify_board,
    _industry_candidates,
    analyze_market_trend,
    analyze_risk_history,
    get_stock_industry,
    industry_match_key,
)


def make_bars(daily_pct_changes: List[float]) -> List[dict]:
    """构造日 K：base 100，随后每日涨跌幅序列（与前端 TS 测试构造一致）。"""
    close = 100.0
    bars = [{"date": "2026-01-01", "open": 100.0, "close": close, "pct_chg": 0.0}]
    for idx, p in enumerate(daily_pct_changes, start=1):
        prev = close
        close = round(close * (1 + p / 100), 3)
        bars.append({
            "date": f"2026-01-{idx + 1:02d}",
            "open": prev,
            "high": max(prev, close),
            "low": min(prev, close),
            "close": close,
            "pct_chg": float(p),
        })
    return bars


class TestAnalyzeRiskHistory:
    def test_panic_day_stats(self):
        pcts: List[float] = []
        for i in range(28):
            pcts.append(-3 if i % 5 == 0 else 1)
        pcts += [-9, -10, -8, 3, 4, 2, 1, 1.5, -1, 1, 2, 3]
        result = analyze_risk_history(make_bars(pcts), -8)
        assert result["sample_count"] >= 3
        assert result["forward_win_rate"] is not None
        assert result["forward_avg_pct"] is not None
        assert result["forward_avg_pct"] > 0  # 后续反弹 → 平均涨幅为正
        assert result["max_single_day_drop"] <= -10
        assert result["max_drawdown"] is not None
        assert result["used_fallback_threshold"] is False

    def test_fallback_threshold_when_samples_insufficient(self):
        pcts: List[float] = [-1.2] * 30
        pcts.insert(10, -5.5)
        pcts.insert(11, -5.8)
        pcts.insert(12, -6.0)
        pcts.insert(22, -8.5)
        pcts.insert(23, -8.2)
        result = analyze_risk_history(make_bars(pcts), -8)
        assert result["used_fallback_threshold"] is True
        assert result["sample_count"] >= 5

    def test_insufficient_data_returns_empty_stats(self):
        result = analyze_risk_history(make_bars([1, 2, 3]), -8)
        assert result["sample_count"] == 0
        assert result["forward_avg_pct"] is None
        assert result["max_single_day_drop"] is None

    def test_forward_win_rate_rounding(self):
        # 构造 5 个恐慌日案例，4 涨 1 跌 → win_rate 80
        pcts: List[float] = []
        for i in range(40):
            pcts.append(0.5 if i % 2 == 0 else -0.5)
        pcts += [-9, 2, 1, -9, 1, 1.5, -9, 2, 1, -9, 1, 1, -9, 2, 1.5, -9, 1, 2]
        result = analyze_risk_history(make_bars(pcts), -8)
        assert result["sample_count"] >= 3
        assert result["forward_win_rate"] is not None


class TestAnalyzeMarketTrend:
    def test_deep_downtrend_level_5(self):
        pcts = [0.5 if i < 10 else -0.9 for i in range(30)]
        result = analyze_market_trend(make_bars(pcts))
        assert result["pct20d"] < -4
        assert result["trend_level"] == 5
        assert result["trend_label"] == "深度下行"

    def test_strong_uptrend_level_1(self):
        result = analyze_market_trend(make_bars([0.8] * 30))
        assert result["trend_level"] == 1
        assert result["trend_label"] == "强势上行"

    def test_sideways_level_3(self):
        pcts = [0.3 if i % 2 == 0 else -0.3 for i in range(30)]
        result = analyze_market_trend(make_bars(pcts))
        assert result["trend_level"] == 3
        assert result["trend_label"] == "震荡"


class TestIndustryClassification:
    def test_classify_board(self):
        assert _classify_board("白酒Ⅲ") == "industry"
        assert _classify_board("食品饮料") == "industry"
        assert _classify_board("贵州板块") == "region"
        assert _classify_board("MSCI中国") == "concept"
        assert _classify_board("融资融券") == "concept"
        assert _classify_board("半导体概念") == "concept"
        assert _classify_board("锂电池概念") == "concept"
        assert _classify_board("标准普尔") == "concept"
        assert _classify_board("小盘价值") == "concept"
        assert _classify_board("破增发价股") == "concept"
        assert _classify_board("基础化工") == "industry"

    def test_industry_candidates_extraction(self):
        rows = [
            {"板块名称": "白酒Ⅲ", "板块涨幅": 0.28},
            {"板块名称": "食品饮料", "板块涨幅": -0.06},
            {"板块名称": "贵州板块", "板块涨幅": 0.71},
            {"板块名称": "百元股", "板块涨幅": 4.09},
            {"板块名称": "MSCI中国", "板块涨幅": 1.31},
        ]
        info = _industry_candidates(rows)
        assert info["industries"] == ["白酒Ⅲ", "食品饮料"]
        assert info["primary_industry"] == "食品饮料"  # 优先一级行业
        assert info["regions"] == ["贵州板块"]
        assert "百元股" in info["concepts"]
        assert "MSCI中国" in info["concepts"]

    def test_industry_match_key(self):
        assert industry_match_key("白酒Ⅲ") == "酿酒"  # 别名统一到规范形
        assert industry_match_key("酿酒行业") == "酿酒"
        assert industry_match_key("食品饮料") == "食品饮料"
        assert industry_match_key("半导体") == "半导体"

    def test_get_stock_industry_cached(self, monkeypatch):
        captured: List[str] = []

        class FakeDf:
            empty = False

            def to_dict(self, orient):
                return [
                    {"板块名称": "白酒Ⅲ", "板块涨幅": 0.28},
                    {"板块名称": "食品饮料", "板块涨幅": -0.06},
                    {"板块名称": "贵州板块", "板块涨幅": 0.71},
                ]

        class FakeStock:
            @staticmethod
            def get_belong_board(code):
                captured.append(code)
                return FakeDf()

        class FakeEf:
            stock = FakeStock()

        monkeypatch.setitem(__import__("sys").modules, "efinance", FakeEf)
        # 清理缓存，避免受其他用例污染
        from src.services import risk_history_service as svc
        svc._INDUSTRY_CACHE.clear()

        first = get_stock_industry("600519")
        second = get_stock_industry("600519")
        assert first is not None
        assert first["primary_industry"] == "食品饮料"
        assert len(captured) == 1, "第二次调用应命中缓存，不重复请求外部数据源"
        assert second == first

    def test_get_stock_industry_failure_degrades(self, monkeypatch):
        class FakeStock:
            @staticmethod
            def get_belong_board(code):
                raise RuntimeError("remote closed")

        class FakeEf:
            stock = FakeStock()

        monkeypatch.setitem(__import__("sys").modules, "efinance", FakeEf)
        from src.services import risk_history_service as svc
        svc._INDUSTRY_CACHE.clear()
        assert get_stock_industry("000001") is None
