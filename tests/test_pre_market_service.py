# -*- coding: utf-8 -*-
"""开盘前市场分析服务的单元测试（规则研判 + 持久化去重）。"""

import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest

from src.services import pre_market_service
from src.services.pre_market_service import PreMarketAnalysisService
from src.storage import DatabaseManager


@pytest.fixture()
def db_manager():
    DatabaseManager.reset_instance()
    db = DatabaseManager(db_url="sqlite:///:memory:")
    yield db
    DatabaseManager.reset_instance()


def _make_index(code, name, pct):
    return {"code": code, "name": name, "current": 100.0, "change": pct, "change_pct": pct, "prev_close": 100.0}


def _make_boards(names_pcts):
    return [{"name": name, "change_pct": pct} for name, pct in names_pcts]


def test_analyze_global_score_and_posture(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {
        # 美股 +1.5 → 贡献 0.60
        "us": [_make_index("SPX", "标普500", 1.5), _make_index("IXIC", "纳斯达克", 1.5), _make_index("DJI", "道琼斯", 1.5)],
        # 韩国 +0.5 → 贡献 0.10
        "kr": [_make_index("KS11", "KOSPI", 0.5), _make_index("KQ11", "KOSDAQ", 0.5)],
        # 港股 -0.5 → 贡献 -0.075
        "hk": [_make_index("HSI", "恒生指数", -0.5)],
        # 日股 +0.0 → 贡献 0.0
        "jp": [_make_index("N225", "日经225", 0.0)],
        # 欧洲缺失
        "eu": [],
    }
    payload = service._analyze(indices, {"industry": {"label": "行业板块", "top": [], "bottom": []}})

    # global_score = (0.4*1.0 + 0.2*0.5 + 0.15*(-0.5) + 0.15*0.0) / 0.9
    expected_score = (0.4 * 1.5 + 0.2 * 0.5 + 0.15 * -0.5) / 0.9
    assert payload["global_score"] == pytest.approx(round(expected_score, 2))
    assert payload["risk_posture"] == "risk_on"
    assert payload["coverage"] == pytest.approx(0.9)
    assert "偏多" in payload["summary"]


def test_analyze_sector_direction_rule(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {"us": [_make_index("SPX", "标普500", 0.0)]}
    # global_score = 0.0（只有美股，且涨跌 0）
    sectors = {
        "industry": {
            "label": "行业板块",
            "top": _make_boards([("半导体", 1.0), ("白酒", 0.2)]),
            "bottom": _make_boards([("地产", -1.0), ("煤炭", -0.1)]),
        },
    }
    payload = service._analyze(indices, sectors)
    group = payload["sector_groups"][0]
    judged = {b["name"]: b for b in group["top"] + group["bottom"]}

    # 半导体：0.6*1.0 + 0.4*0.0 = 0.6 ≥ 0.3 → 看涨
    assert judged["半导体"]["direction"] == "up"
    # 白酒：0.6*0.2 = 0.12 → 中性
    assert judged["白酒"]["direction"] == "flat"
    # 地产：0.6*(-1.0) = -0.6 ≤ -0.3 → 看跌
    assert judged["地产"]["direction"] == "down"
    # 煤炭：0.6*(-0.1) = -0.06 → 中性
    assert judged["煤炭"]["direction"] == "flat"


def test_run_analysis_persists_once(db_manager, monkeypatch):
    service = PreMarketAnalysisService(db_manager=db_manager)
    monkeypatch.setattr(service, "_collect_indices", lambda: {"us": [_make_index("SPX", "标普500", 1.0)]})
    monkeypatch.setattr(service, "_collect_sectors", lambda: {"industry": {"label": "行业板块", "top": [], "bottom": []}})

    record_date = date(2026, 8, 5)
    first = service.run_analysis(record_date=record_date)
    assert first["cached"] is False
    assert first["record_date"] == "2026-08-05"

    # 同日再次执行：直接返回缓存，不重复生成
    second = service.run_analysis(record_date=record_date)
    assert second["cached"] is True

    latest = service.get_latest(limit=1)
    assert len(latest) == 1
    assert latest[0]["risk_posture"] == "risk_on"

    # force 覆盖
    monkeypatch.setattr(
        service,
        "_collect_indices",
        lambda: {"us": [_make_index("SPX", "标普500", -2.0)]},
    )
    forced = service.run_analysis(record_date=record_date, force=True)
    assert forced["cached"] is False
    assert forced["risk_posture"] == "risk_off"


def test_should_run_now_window_and_guard(db_manager, monkeypatch):
    import src.core.trading_calendar as trading_calendar

    service = PreMarketAnalysisService(db_manager=db_manager)
    monkeypatch.setattr(pre_market_service, "_cn_now", lambda: datetime(2026, 8, 5, 8, 30, tzinfo=pre_market_service.CN_TZ))
    monkeypatch.setattr(trading_calendar, "is_market_open", lambda market, d: True)

    ok, reason = service.should_run_now()
    assert ok is True
    assert reason == "ready"

    # 窗口外（开盘后）
    monkeypatch.setattr(pre_market_service, "_cn_now", lambda: datetime(2026, 8, 5, 10, 0, tzinfo=pre_market_service.CN_TZ))
    ok, reason = service.should_run_now()
    assert ok is False
    assert reason == "outside_window"

    # 交易日已生成 → 跳过
    monkeypatch.setattr(pre_market_service, "_cn_now", lambda: datetime(2026, 8, 5, 8, 30, tzinfo=pre_market_service.CN_TZ))
    monkeypatch.setattr(service, "_get_by_date", lambda d: object())
    ok, reason = service.should_run_now()
    assert ok is False
    assert reason == "already_done"

    # 非交易日 → 跳过
    monkeypatch.setattr(service, "_get_by_date", lambda d: None)
    monkeypatch.setattr(trading_calendar, "is_market_open", lambda market, d: False)
    ok, reason = service.should_run_now()
    assert ok is False
    assert reason == "not_trading_day"


def test_payload_roundtrip_via_to_dict(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {"us": [_make_index("SPX", "标普500", 0.5)]}
    sectors = {
        "concept": {
            "label": "概念板块",
            "top": _make_boards([("AI算力", 2.0)]),
            "bottom": [],
        },
    }
    payload = service._analyze(indices, sectors)
    concept_group = next(g for g in payload["sector_groups"] if g["key"] == "concept")
    assert concept_group["label"] == "概念板块"
    assert concept_group["top"][0]["direction_label"] == "看涨"
    assert isinstance(json.dumps(payload), str)


def _macro_fixture():
    return {
        "items": [
            {"code": "VIX", "name": "恐慌指数VIX", "current": 13.5, "change_pct": -1.2},
            {"code": "TNX", "name": "美债10Y收益率", "current": 4.21, "change_pct": 0.3},
            {"code": "DXY", "name": "美元指数", "current": 103.5, "change_pct": -0.2},
        ],
        "collected_at": "2026-08-05T08:30:00+08:00",
    }


def test_data_status_marks_missing_indices(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {
        "us": [_make_index("SPX", "标普500", 1.0), _make_index("IXIC", "纳斯达克", 1.0)],
        "hk": [_make_index("HSI", "恒生指数", 0.0)],
        "jp": [_make_index("N225", "日经225", 0.0)],
        "kr": [],
        "eu": [],
    }
    payload = service._analyze(indices, {"industry": {"label": "行业板块", "top": [], "bottom": []}})
    status = payload["data_status"]
    by_region = {g["region"]: g for g in status["groups"]}
    assert by_region["us"]["status"] == "partial"
    assert "DJI" in by_region["us"]["missing"]
    assert by_region["kr"]["status"] == "unavailable"
    assert status["overall"] == "partial"
    assert payload["coverage"] == pytest.approx(0.4 + 0.15 + 0.15)  # us(部分) + hk + jp


def test_report_contains_all_chapters_and_missing_fallback(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {
        "us": [_make_index("SPX", "标普500", 1.0)],
        "kr": [_make_index("KS11", "KOSPI", 0.5)],
    }
    sectors = {
        "industry": {"label": "行业板块", "top": _make_boards([("半导体", 1.2)]), "bottom": []},
        "concept": {"label": "概念板块", "top": [], "bottom": []},
        "region": {"label": "地域板块", "top": [], "bottom": []},
    }
    payload = service._analyze(indices, sectors, macro=_macro_fixture())
    report = payload["report"]

    # 四个章节齐全
    assert report["market_assessment"]["title"].startswith("一、")
    assert report["global_market"]["title"].startswith("二、")
    assert report["strategy"]["title"].startswith("三、")
    assert report["risk_disclosure"]["title"].startswith("四、")

    # 态势分析包含 VIX 与资金流向描述
    assessment = report["market_assessment"]["text"]
    assert "VIX" in assessment
    assert "风险偏好" in assessment
    assert "数据来源" in assessment

    # 全球市场包含美股 / 韩国章节与数据缺失替代方案
    headings = [s["heading"] for s in report["global_market"]["sections"]]
    assert "隔夜美股市场回顾" in headings
    assert "韩国股市动态评估" in headings
    assert "数据缺失标注与替代分析" in headings
    missing_text = next(s["text"] for s in report["global_market"]["sections"] if s["heading"] == "数据缺失标注与替代分析")
    assert "缺失" in missing_text
    assert "替代" in missing_text

    # 策略建议包含三层配置与风险偏好差异化
    strategy = report["strategy"]
    assert strategy["allocation"] == {"core": 40, "satellite": 35, "theme": 25}
    assert "核心配置" in strategy["text"]
    assert len(strategy["profiles"]) == 3

    # 风险提示包含四类风险
    assert len(report["risk_disclosure"]["items"]) == 4
    names = [it["name"] for it in report["risk_disclosure"]["items"]]
    assert "宏观经济风险" in names
    assert "国际市场波动风险" in names


def test_sector_drivers_and_macro_indicators(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {"us": [_make_index("SPX", "标普500", 2.0)]}
    sectors = {
        "concept": {
            "label": "概念板块",
            "top": _make_boards([("AI算力", 3.0)]),
            "bottom": _make_boards([("地产链", -2.0)]),
        },
    }
    payload = service._analyze(indices, sectors, macro=_macro_fixture(), us_volume={"items": {"SPX": {"name": "标普500", "volume": 100, "prev_volume": 80, "ratio": 1.25}}})
    concept = next(g for g in payload["sector_groups"] if g["key"] == "concept")

    # 板块驱动因素：3 条且含公式贡献
    top = concept["top"][0]
    assert len(top["drivers"]) == 3
    assert "自身动能贡献" in top["drivers"][0]
    assert "外围评分传导" in top["drivers"][1]
    assert "领涨榜第 1 位" in top["drivers"][2]
    bottom = concept["bottom"][0]
    assert "领跌榜第 1 位" in bottom["drivers"][2]

    # 宏观指标指示器
    indicators = payload["report"]["market_assessment"]["indicators"]
    assert len(indicators) == 5
    vix = next(i for i in indicators if i["code"] == "VIX")
    assert vix["change_pct"] == "-1.20%"

    # 美股量能进入报告
    us_section = next(s for s in payload["report"]["global_market"]["sections"] if s["heading"] == "隔夜美股市场回顾")
    assert "量能" in us_section["text"]
    assert "放量" in us_section["text"]


def test_risk_off_allocation_and_missing_macro(db_manager):
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {"us": [_make_index("SPX", "标普500", -2.0)]}
    payload = service._analyze(indices, {"industry": {"label": "行业板块", "top": [], "bottom": []}})
    assert payload["risk_posture"] == "risk_off"
    assert payload["report"]["strategy"]["allocation"] == {"core": 55, "satellite": 30, "theme": 15}
    # 宏观数据缺失时仍能生成报告（数据缺失标注）
    assert "数据缺失" in payload["report"]["market_assessment"]["text"]


def test_maybe_warmup_market_snapshot_in_window_once_per_day(db_manager, monkeypatch):
    """开盘前预拉：预热窗口内交易日执行一次，同交易日不重复。"""
    service = PreMarketAnalysisService(db_manager=db_manager)
    warmed = {"calls": 0}

    class _FakeManager:
        def __init__(self):
            pass

        def warmup_market_snapshot(self):
            warmed["calls"] += 1
            return {"up_count": 3000, "down_count": 1800}

    monkeypatch.setattr(
        pre_market_service, "_cn_now",
        lambda: datetime(2026, 8, 7, 7, 30, tzinfo=timezone(timedelta(hours=8))),
    )
    monkeypatch.setattr("src.core.trading_calendar.is_market_open", lambda region, day: True)
    monkeypatch.setattr("data_provider.base.DataFetcherManager", _FakeManager)

    service._maybe_warmup_market_snapshot()
    assert warmed["calls"] == 1
    assert service._warmed_date == date(2026, 8, 7)
    service._maybe_warmup_market_snapshot()
    assert warmed["calls"] == 1


def test_maybe_warmup_market_snapshot_skips_outside_window(db_manager, monkeypatch):
    service = PreMarketAnalysisService(db_manager=db_manager)
    warmed = {"calls": 0}

    class _FakeManager:
        def __init__(self):
            pass

        def warmup_market_snapshot(self):
            warmed["calls"] += 1
            return {}

    monkeypatch.setattr(
        pre_market_service, "_cn_now",
        lambda: datetime(2026, 8, 7, 6, 0, tzinfo=timezone(timedelta(hours=8))),
    )
    monkeypatch.setattr("data_provider.base.DataFetcherManager", _FakeManager)

    service._maybe_warmup_market_snapshot()
    assert warmed["calls"] == 0
    assert service._warmed_date is None


def test_maybe_warmup_market_snapshot_failure_fail_open(db_manager, monkeypatch):
    """预拉失败仅告警不阻断，且当日不重复重试。"""
    service = PreMarketAnalysisService(db_manager=db_manager)
    warmed = {"calls": 0}

    class _FakeManager:
        def __init__(self):
            pass

        def warmup_market_snapshot(self):
            warmed["calls"] += 1
            raise RuntimeError("provider down")

    monkeypatch.setattr(
        pre_market_service, "_cn_now",
        lambda: datetime(2026, 8, 7, 8, 0, tzinfo=timezone(timedelta(hours=8))),
    )
    monkeypatch.setattr("src.core.trading_calendar.is_market_open", lambda region, day: True)
    monkeypatch.setattr("data_provider.base.DataFetcherManager", _FakeManager)

    service._maybe_warmup_market_snapshot()  # 不应抛异常
    service._maybe_warmup_market_snapshot()
    assert warmed["calls"] == 1


def test_transmission_channels_and_open_forecast(db_manager):
    """测试外围四大传导通道与 A 股大盘开盘预期测算。"""
    service = PreMarketAnalysisService(db_manager=db_manager)
    indices = {
        "us": [_make_index("SPX", "标普500", 1.2), _make_index("IXIC", "纳斯达克", 2.0)],
        "hk": [_make_index("HSI", "恒生指数", 0.8), _make_index("HSTECH", "恒生科技", 1.8)],
        "kr": [_make_index("KQ11", "KOSDAQ", 1.0)],
    }
    macro = {
        "items": [
            {"code": "VIX", "name": "恐慌指数", "current": 13.5, "change_pct": -4.0},
            {"code": "TNX", "name": "美债10Y", "current": 4.15, "change_pct": -0.5},
            {"code": "WTI", "name": "原油", "current": 78.0, "change_pct": 1.5},
            {"code": "GOLD", "name": "黄金", "current": 2400.0, "change_pct": 0.8},
            {"code": "DXY", "name": "美元指数", "current": 103.5, "change_pct": -0.2},
            {"code": "USDCNH", "name": "离岸人民币", "current": 7.21, "change_pct": -0.15},
        ]
    }
    sectors = {
        "industry": {"label": "行业板块", "top": _make_boards([("半导体", 2.0)]), "bottom": []}
    }
    payload = service._analyze(indices=indices, sectors=sectors, macro=macro)

    assert "transmission_channels" in payload
    channels = payload["transmission_channels"]
    assert len(channels) == 4

    tech = next(c for c in channels if c["channel_id"] == "tech_growth")
    assert tech["score"] > 0
    assert tech["direction"] == "up"
    assert "半导体芯片" in tech["ashare_targets"]

    assert "open_forecast" in payload
    forecast = payload["open_forecast"]
    assert forecast["bias"] in ("positive_open", "neutral_open", "negative_open")
    assert "playbook_points" in forecast
    assert len(forecast["playbook_points"]) >= 3



def test_collect_indices_stamps_source_and_fetched_at(monkeypatch):
    from data_provider import base as dp_base

    class _FakeManager:
        def get_main_indices(self, region="cn"):
            if region == "us":
                return [{"code": "SPX", "name": "标普500", "change_pct": 1.0}]
            if region == "hk":
                return [{
                    "code": "HSI", "name": "恒生指数", "change_pct": 0.5,
                    "source": "snapshot", "fetched_at": "2026-12-29T09:00:00",
                }]
            return []

    monkeypatch.setattr(dp_base, "DataFetcherManager", _FakeManager)
    service = PreMarketAnalysisService.__new__(PreMarketAnalysisService)
    monkeypatch.setattr(service, "_fetch_european_indices", lambda: [])

    collected = service._collect_indices()

    spx = collected["us"][0]
    assert spx["source"] == "live"
    assert spx["fetched_at"]
    hsi = collected["hk"][0]
    assert hsi["source"] == "snapshot"
    assert hsi["fetched_at"] == "2026-12-29T09:00:00"


def test_yf_snapshot_records_as_of_and_source(monkeypatch):
    import sys
    import types

    import pandas as pd

    hist = pd.DataFrame(
        {
            "Close": [100.0, 101.0],
            "High": [101.0, 102.0],
            "Low": [99.0, 100.0],
            "Open": [100.0, 100.5],
            "Volume": [1.0, 2.0],
        },
        index=pd.to_datetime(["2026-12-28", "2026-12-29"]),
    )

    class _FakeTicker:
        def __init__(self, sym):
            self.sym = sym

        def history(self, period="10d"):
            return hist

    fake_module = types.SimpleNamespace(Ticker=_FakeTicker)
    monkeypatch.setitem(sys.modules, "yfinance", fake_module)

    snap = pre_market_service._yf_snapshot("^GSPC", "标普500")

    assert snap is not None
    assert snap["source"] == "yfinance"
    assert snap["as_of"] == "2026-12-29"
    assert snap["change_pct"] == pytest.approx(1.0)
