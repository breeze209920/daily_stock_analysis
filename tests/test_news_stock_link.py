# -*- coding: utf-8 -*-
"""全球资讯→个股关联引擎（News-Stock Link）单元测试。

覆盖：统一 schema 适配、因素提取、情感词典、代码匹配、
影响权重量化公式、聚合、融合信号（资讯面 70% + 外围姿态 30%）。
"""

import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest

from src.services.news_stock_link import (
    DECAY_HALF_LIFE_HOURS,
    SCOPE_WEIGHT,
    NewsEvent,
    NewsStockLinkEngine,
)

ENGINE = NewsStockLinkEngine


def _event(**kwargs) -> NewsEvent:
    defaults = {
        "id": "e1",
        "title": "测试资讯",
        "source": "财联社",
        "source_priority": 2,
        "publish_time": datetime.now(timezone.utc),
        "sentiment": "neutral",
        "sentiment_score": 0.0,
        "impact_scope": "stock",
        "ts_codes": ["600519"],
    }
    defaults.update(kwargs)
    return NewsEvent(**defaults)


# ---------------------------------------------------------------------------
# 统一 schema 适配
# ---------------------------------------------------------------------------

def test_normalize_mongo_doc_standardizes_fields():
    doc = {
        "_id": "abc",
        "title": "央行降准 利好半导体 600519.SH 贵州茅台",
        "content": "政策发布",
        "source": "财联社",
        "source_priority": "5",
        "publish_time": "2026-08-05T09:00:00",
        "sentiment": "positive",
        "sentiment_score": "0.8",
        "impact_scope": "stock",
        "ts_codes": ["600519.SH", "000001", "600519", "not_a_code"],
        "related_sectors": ["半导体"],
        "tags": ["政策"],
    }
    ev = ENGINE.normalize_mongo_doc(doc)
    assert ev.id == "abc"
    assert ev.title == doc["title"]
    assert ev.source_priority == 5
    assert ev.sentiment == "positive"
    assert ev.sentiment_score == 0.8
    assert ev.impact_scope == "stock"
    # 600519.SH 去后缀、000001 保留、非法代码丢弃、重复去重
    assert ev.ts_codes == ["600519", "000001"]
    assert ev.publish_time is not None and ev.publish_time.tzinfo is not None


def test_normalize_mongo_doc_guards_bad_values():
    doc = {
        "title": "测试",
        "source_priority": "x",
        "sentiment_score": "abc",
        "sentiment": "BULLISH",
        "impact_scope": "galaxy",
        "ts_codes": ["123", "600519"],
    }
    ev = ENGINE.normalize_mongo_doc(doc)
    assert ev.source_priority == 2
    assert ev.sentiment_score == 0.0
    assert ev.sentiment == "neutral"
    assert ev.impact_scope == "market"
    assert ev.ts_codes == ["600519"]


# ---------------------------------------------------------------------------
# 因素提取 / 情感 / 代码匹配
# ---------------------------------------------------------------------------

def test_extract_factors_categories():
    text = "央行降准，CPI 回落，半导体景气回升，出口增长超预期"
    factors = ENGINE.extract_factors(text)
    categories = {f["category"] for f in factors}
    assert {"macro", "policy", "industry"} <= categories
    by_kw = {f["keyword"]: f for f in factors}
    # 「降准」同时命中宏观与政策词典，按宏观优先归类；用各词典独有关键词断言分类
    assert by_kw["降准"]["category_label"] == "宏观经济指标"
    assert by_kw["央行"]["category_label"] == "政策变动"
    assert by_kw["半导体"]["category_label"] == "行业动态"
    # 去重：重复出现的关键词只保留一次
    assert len([f for f in factors if f["keyword"] == "半导体"]) == 1
    assert len(factors) <= 12


def test_extract_factors_empty_text():
    assert ENGINE.extract_factors("") == []
    assert ENGINE.extract_factors(None) == []


def test_rule_sentiment_positive_negative_neutral():
    label, score = ENGINE.rule_sentiment("业绩预增 中标 补贴 出口增长 超预期")
    assert label == "positive"
    assert score == 1.0

    label, score = ENGINE.rule_sentiment("业绩下滑 处罚 立案 减持 低于预期")
    assert label == "negative"
    assert score == -1.0

    label, score = ENGINE.rule_sentiment("今天天气不错")
    assert label == "neutral"
    assert score == 0.0


def test_rule_sentiment_mixed_ratio():
    label, score = ENGINE.rule_sentiment("增长 中标 下跌")
    # 2 正向 + 1 负向 → (2-1)/3 ≈ 0.333
    assert label == "positive"
    assert score == pytest.approx(0.333, abs=0.001)


def test_match_stock_codes_prefixed_bare_and_names():
    tracked = [{"code": "300750", "name": "宁德时代"}, {"code": "000001", "name": "平安银行"}]
    codes = ENGINE.match_stock_codes("600519.SH 大涨，000001 下跌，宁德时代回暖", tracked)
    assert "600519" in codes
    assert "000001" in codes
    assert "300750" in codes
    # 重复代码去重
    assert len(codes) == len(set(codes))


# ---------------------------------------------------------------------------
# 影响权重量化公式
# ---------------------------------------------------------------------------

def test_event_impact_formula_fresh_stock_event():
    now = datetime.now(timezone.utc)
    ev = _event(sentiment="positive", sentiment_score=0.5, source_priority=5,
                publish_time=now, impact_scope="stock")
    # 0.5 × 1.0 × 1.0 × 1.0 × 100 = 50
    assert ENGINE.event_impact(ev, now=now) == 50.0


def test_event_impact_decay_half_life():
    now = datetime.now(timezone.utc)
    ev = _event(sentiment="positive", sentiment_score=1.0, source_priority=5,
                publish_time=now - timedelta(hours=DECAY_HALF_LIFE_HOURS),
                impact_scope="stock")
    # 1.0 × 1.0 × 0.5 × 1.0 × 100 = 50
    assert ENGINE.event_impact(ev, now=now) == 50.0


def test_event_impact_scope_weight():
    now = datetime.now(timezone.utc)
    for scope, expected_factor in SCOPE_WEIGHT.items():
        ev = _event(sentiment="positive", sentiment_score=1.0, source_priority=5,
                    publish_time=now, impact_scope=scope)
        assert ENGINE.event_impact(ev, now=now) == pytest.approx(100.0 * expected_factor)


def test_event_impact_negative_and_clamp():
    now = datetime.now(timezone.utc)
    ev = _event(sentiment="negative", sentiment_score=-1.0, source_priority=5, publish_time=now)
    assert ENGINE.event_impact(ev, now=now) == -100.0
    # 多事件求和后超过 ±100 会被聚合层钳制（见 aggregate_stock_links）
    ev2 = _event(sentiment="negative", sentiment_score=-1.0, source_priority=5, publish_time=now)
    agg = ENGINE.aggregate_stock_links([ev, ev2], min_abs_impact=0)
    assert agg[0]["impact"] == -100.0


def test_event_impact_source_priority():
    now = datetime.now(timezone.utc)
    low = _event(sentiment="positive", sentiment_score=1.0, source_priority=1, publish_time=now)
    high = _event(sentiment="positive", sentiment_score=1.0, source_priority=5, publish_time=now)
    # 0.6 vs 1.0
    assert ENGINE.event_impact(low, now=now) == pytest.approx(60.0)
    assert ENGINE.event_impact(high, now=now) == 100.0


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------

def test_aggregate_stock_links_groups_by_code():
    now = datetime.now(timezone.utc)
    ev_a = _event(id="a", title="贵州茅台业绩预增", ts_codes=["600519"],
                  sentiment="positive", sentiment_score=0.8, source_priority=5,
                  publish_time=now, impact_scope="stock",
                  factors=[{"category": "industry", "category_label": "行业动态", "keyword": "白酒"}])
    ev_b = _event(id="b", title="贵州茅台回购", ts_codes=["600519", "000001"],
                  sentiment="positive", sentiment_score=0.6, source_priority=3,
                  publish_time=now, impact_scope="stock")
    ev_c = _event(id="c", title="平安银行立案处罚", ts_codes=["000001"],
                  sentiment="negative", sentiment_score=-0.9, source_priority=5,
                  publish_time=now, impact_scope="stock")
    result = ENGINE.aggregate_stock_links([ev_a, ev_b, ev_c], min_abs_impact=0)
    by_code = {r["code"]: r for r in result}
    assert by_code["600519"]["news_count"] == 2
    assert by_code["600519"]["positive_count"] == 2
    assert by_code["600519"]["impact"] > 0
    assert by_code["000001"]["news_count"] == 2
    assert by_code["000001"]["negative_count"] == 1
    assert by_code["000001"]["positive_count"] == 1
    assert len(by_code["600519"]["top_news"]) == 2
    # 排序：600519 聚合影响 80+48=128（钳制 100）> 000001 的 48-90=-42
    assert result[0]["code"] == "600519"
    # 因素只保留一条
    assert by_code["600519"]["factors"][0]["keyword"] == "白酒"


def test_aggregate_stock_links_threshold():
    now = datetime.now(timezone.utc)
    weak = _event(sentiment="positive", sentiment_score=0.1, source_priority=1,
                  publish_time=now, impact_scope="market")
    result = ENGINE.aggregate_stock_links([weak], min_abs_impact=5.0)
    # 0.1 × 0.6 × 1.0 × 0.5 × 100 = 3.0 < 5 → 被过滤
    assert result == []


# ---------------------------------------------------------------------------
# 融合模型（资讯面 70% + 外围姿态 30%）
# ---------------------------------------------------------------------------

def test_build_fused_signal_math():
    # 资讯 +60 → 归一化 0.6；外围 1.2/2.5=0.48 → fused = 0.7*60 + 0.3*48 = 56.4
    signal = ENGINE.build_fused_signal("600519", 60.0, "risk_on", 1.2)
    assert signal["fused_score"] == pytest.approx(56.4)
    assert signal["stance"] == "偏多关注"
    assert signal["news_impact"] == 60.0
    assert "70%" in signal["explanation"] and "30%" in signal["explanation"]


def test_build_fused_signal_stances():
    assert ENGINE.build_fused_signal("600519", 60.0, "risk_on", None)["stance"] == "偏多关注"
    assert ENGINE.build_fused_signal("600519", -60.0, "risk_off", None)["stance"] == "偏空警惕"
    assert ENGINE.build_fused_signal("600519", 5.0, "neutral", None)["stance"] == "观望"
    # 外围姿态兜底：无评分时按姿态取 ±0.6
    pos = ENGINE.build_fused_signal("600519", 0.0, "risk_on", None)
    assert pos["fused_score"] == pytest.approx(18.0)
    neg = ENGINE.build_fused_signal("600519", 0.0, "risk_off", None)
    assert neg["fused_score"] == pytest.approx(-18.0)


# ---------------------------------------------------------------------------
# 数据入口（Mongo 缺失 → 兜底热点资讯 → 名称级关联）
# ---------------------------------------------------------------------------

def test_load_events_fills_codes_via_tracked_names(monkeypatch):
    async def fake_mongo(self, *args, **kwargs):
        return []

    async def fake_hot_news(self, *args, **kwargs):
        return [NewsEvent(title="宁德时代 订单饱满 出口增长", source="财联社")]

    monkeypatch.setattr(ENGINE, "_load_mongo_news", fake_mongo)
    monkeypatch.setattr(ENGINE, "_load_hot_news", fake_hot_news)
    monkeypatch.setattr(
        ENGINE, "_load_tracked_stocks",
        staticmethod(lambda: [{"code": "300750", "name": "宁德时代"}]),
    )
    events = asyncio.run(ENGINE().load_events(lookback_hours=24))
    assert len(events) == 1
    ev = events[0]
    assert "300750" in ev.ts_codes  # 名称级关联
    assert ev.factors  # 因素已补全
    assert ev.sentiment in ("positive", "neutral")  # 情感已补全
    assert ev.sentiment_score != 0.0 or ev.sentiment == "neutral"


# ---------------------------------------------------------------------------
# API 契约（news-link 端点）
# ---------------------------------------------------------------------------

def test_news_link_api_contract(monkeypatch):
    from fastapi.testclient import TestClient

    from api.v1.endpoints import news_link
    from api.v1.router import router as v1_router

    async def fake_stock_links(self, lookback_hours=24, min_abs_impact=5.0, limit=20):
        return {
            "stocks": [{
                "code": "600519",
                "name": "贵州茅台",
                "impact": 60.0,
                "news_count": 2,
                "fused_score": 56.4,
                "stance": "偏多关注",
                "explanation": "融合评估：资讯面偏多（权重 70%）+ 外围姿态偏多（权重 30%）",
                "top_news": [{"title": "贵州茅台业绩预增", "source": "财联社"}],
                "factors": [{"category": "industry", "category_label": "行业动态", "keyword": "白酒"}],
            }],
            "meta": {"source": "test", "lookback_hours": lookback_hours, "event_count": 1},
        }

    async def fake_stock_signal(self, code, lookback_hours=48):
        return {
            "code": code,
            "news_count": 1,
            "news_impact": 60.0,
            "fused_score": 56.4,
            "stance": "偏多关注",
            "explanation": "融合评估",
            "news": [{"title": "测试", "source": "财联社", "factors": []}],
        }

    monkeypatch.setattr(news_link.NewsStockLinkEngine, "get_stock_links", fake_stock_links)
    monkeypatch.setattr(news_link.NewsStockLinkEngine, "get_stock_signal", fake_stock_signal)

    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(v1_router, prefix="/api/v1")
    client = TestClient(app)

    resp = client.get("/api/v1/news-link/stocks?lookback_hours=24&min_abs_impact=5&limit=20")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["stocks"][0]["code"] == "600519"
    assert data["stocks"][0]["stance"] == "偏多关注"
    assert data["meta"]["lookback_hours"] == 24

    resp = client.get("/api/v1/news-link/stock/600519")
    assert resp.status_code == 200
    single = resp.json()["data"]
    assert single["code"] == "600519"
    assert single["fused_score"] == pytest.approx(56.4)

    # 参数边界：非法 limit 会被钳制
    resp = client.get("/api/v1/news-link/stocks?limit=9999")
    assert resp.status_code == 200

    # 空代码拒绝
    resp = client.get("/api/v1/news-link/stock/")
    assert resp.status_code == 404  # 路由未匹配，FastAPI 默认行为


def test_get_stock_links_resolves_names_via_market_index(monkeypatch):
    """资讯信号名称回退：个股栏查不到时，从全市场索引补全（修复「未命名」）。"""

    async def fake_events(self, lookback_hours=24, limit=500):
        return [
            _event(
                id="e-index-1",
                title="深城交 扭亏为盈 利好",
                source="格隆汇",
                sentiment="positive",
                sentiment_score=0.8,
                ts_codes=["301091"],
            )
        ]

    monkeypatch.setattr(ENGINE, "load_events", fake_events)
    monkeypatch.setattr(ENGINE, "_load_tracked_stocks", staticmethod(lambda: []))
    monkeypatch.setattr(ENGINE, "load_global_posture", staticmethod(lambda: ("neutral", 0.0)))

    result = asyncio.run(ENGINE().get_stock_links(lookback_hours=24))
    stocks = result["stocks"]
    assert stocks and stocks[0]["code"] == "301091"
    assert stocks[0]["name"] == "深城交"
    assert stocks[0]["stance"] in ("偏多关注", "观望", "偏空警惕")

    # 单股接口同样补全名称
    signal = asyncio.run(ENGINE().get_stock_signal("301091"))
    assert signal["name"] == "深城交"


def test_link_dictionary_falls_back_to_universe_when_bar_is_empty(monkeypatch):
    """回归：个股栏为空时，名称级关联必须回退到全市场名录。

    2026-10-08：TrackedPrediction（个股栏）实测 0 行，导致 news→个股 的名称匹配
    完全失效，只能靠正文 6 位代码（本地 277 条实测命中 33 → 补名录后 68）。
    """
    monkeypatch.setattr(ENGINE, "_load_tracked_stocks", staticmethod(lambda: []))
    monkeypatch.setattr(
        "src.services.news_stock_link._UNIVERSE_DICT_CACHE",
        [{"code": "300750", "name": "宁德时代"}, {"code": "000001", "name": "平安银行"}],
    )

    dictionary = ENGINE._load_link_dictionary()
    assert {"code": "300750", "name": "宁德时代"} in dictionary

    by_first = ENGINE._index_names_by_first_char(dictionary)
    candidates = ENGINE._name_candidates("宁德时代回暖，平安银行走弱", by_first)
    codes = ENGINE.match_stock_codes("宁德时代回暖，平安银行走弱", candidates)
    assert "300750" in codes
    assert "000001" in codes


def test_link_dictionary_prefers_bar_names_over_universe(monkeypatch):
    """个股栏的名称应覆盖同名全市场名录条目（个股栏优先）。"""
    monkeypatch.setattr(
        ENGINE, "_load_tracked_stocks",
        staticmethod(lambda: [{"code": "300750", "name": "宁德时代(自选)"}]),
    )
    monkeypatch.setattr(
        "src.services.news_stock_link._UNIVERSE_DICT_CACHE",
        [{"code": "300750", "name": "宁德时代"}],
    )

    dictionary = {s["code"]: s["name"] for s in ENGINE._load_link_dictionary()}
    assert dictionary["300750"] == "宁德时代(自选)"


def test_name_candidates_only_returns_first_char_matches():
    """首字预筛：未出现的首字不得进入候选，避免无谓扫描。"""
    dictionary = [{"code": "300750", "name": "宁德时代"}, {"code": "000001", "name": "平安银行"}]
    by_first = ENGINE._index_names_by_first_char(dictionary)

    assert ENGINE._name_candidates("宁德时代", by_first) == [{"code": "300750", "name": "宁德时代"}]
    assert ENGINE._name_candidates("毫无关联的文本", by_first) == []


def test_aggregate_stock_links_min_mentions_controls_threshold_bypass():
    """min_abs_impact 必须可被严格化：min_mentions=0 时 0 影响标的不再因提及次数入池。"""
    events = [
        _event(id="n1", title="某公司 平稳经营", ts_codes=["600001"]),
        _event(id="n2", title="某公司 再发公告", ts_codes=["600001"]),
    ]
    # 默认口径（min_mentions=2）：中性情感 → impact=0，但被提及 2 次 → 入池
    default_codes = [b["code"] for b in ENGINE.aggregate_stock_links(events, 24, 5.0)]
    assert default_codes == ["600001"]
    # 严格口径（min_mentions=0）：|impact|=0 < 5 → 不入池
    assert ENGINE.aggregate_stock_links(events, 24, 5.0, min_mentions=0) == []


def test_aggregate_stock_links_keeps_high_impact_under_strict_mode():
    """严格口径下，真正的高影响标的仍应入池。"""
    events = [
        _event(id="p1", title="重大利好", sentiment="positive", sentiment_score=0.8,
               source_priority=5, impact_scope="stock", ts_codes=["600001"]),
    ]
    strict = ENGINE.aggregate_stock_links(events, 24, 5.0, min_mentions=0)
    assert [b["code"] for b in strict] == ["600001"]
    assert abs(strict[0]["impact"]) >= 5.0
