# -*- coding: utf-8 -*-
"""开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股预测）服务单元测试。"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd
import pytest

from src.services import news_stock_link as news_link_mod
from src.services import pre_market_service as pre_market_mod
from src.services import stock_value_service as value_svc_mod
from src.services.market_review_service import MarketReviewService
from src.storage import DatabaseManager


@pytest.fixture()
def db_manager():
    DatabaseManager.reset_instance()
    db = DatabaseManager(db_url="sqlite:///:memory:")
    yield db
    DatabaseManager.reset_instance()


def _make_index_df(n: int = 60) -> pd.DataFrame:
    """构造 60 根日线（单边缓涨），可直接喂给 StockTrendAnalyzer。"""
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    close = np.linspace(3000, 3900, n) + np.sin(np.arange(n) / 4) * 10
    return pd.DataFrame({
        "date": dates,
        "open": close * 0.998,
        "high": close * 1.008,
        "low": close * 0.992,
        "close": close,
        "volume": np.linspace(3e8, 4.2e8, n) + np.sin(np.arange(n) / 3) * 2e7,
    })


def _make_pre_market() -> dict:
    return {
        "record_date": "2026-08-05",
        "risk_posture": "risk_on",
        "global_score": 1.91,
        "report": {
            "market_assessment": {
                "title": "市场整体态势",
                "text": "外围乐观，A 股情绪偏暖。",
                "indicators": [],
            },
            "global_market": {
                "title": "全球市场表现",
                "sections": [{"heading": "美股", "text": "三大指数收涨。"}],
            },
            "risk_disclosure": {"title": "风险提示", "text": "注意高位波动。", "items": []},
        },
    }


def _make_stock_tech(code: str) -> dict:
    return {
        "close": 100.0,
        "change_pct": 1.5,
        "trend": "多头排列",
        "ma_alignment": "MA5>MA10>MA20",
        "ma5": 98.0,
        "ma10": 95.0,
        "ma20": 90.0,
        "volume_trend": "量能正常",
        "macd_dif": 1.2,
        "macd_dea": 0.8,
        "macd_bar": 0.4,
        "macd_status": "多头",
        "macd_signal": "金叉",
        "rsi_6": 65.0,
        "rsi_12": 60.0,
        "rsi_24": 55.0,
        "rsi_status": "中性",
        "rsi_signal": "中性",
        "support_levels": [95.0, 90.0],
        "resistance_levels": [105.0, 110.0],
        "signal_score": 72,
        "signal_reasons": ["多头排列"],
        "risk_factors": [],
        "playbook_action": "持有",
        "kline": {"days": 3, "up_days": 2, "down_days": 1},
    }


def _patch_collectors(monkeypatch, service):
    monkeypatch.setattr(service, "_fetch_index_history", lambda symbol: _make_index_df())
    monkeypatch.setattr(service, "_collect_market_stats", lambda: {
        "total_amount": 26794.63, "up_count": 3725, "down_count": 1620,
        "flat_count": 180, "limit_up_count": 103, "limit_down_count": 1,
    })
    monkeypatch.setattr(service, "_collect_margin", lambda: {
        "margin_balance": 133700000000.0, "trade_date": "2026-08-03",
    })
    monkeypatch.setattr(service, "_collect_northbound", lambda: None)
    monkeypatch.setattr(service, "_collect_stock_candidates", lambda: [
        {"code": "600519", "name": "贵州茅台"},
        {"code": "000001", "name": "平安银行"},
    ])
    monkeypatch.setattr(service, "_analyze_stock_technical", _make_stock_tech)

    async def fake_signals(self, codes, lookback_hours=48):
        return {c: {"code": c, "news_count": 2, "news_impact": 0.8, "stance": "偏多关注",
                    "top_news": [], "factors": []} for c in codes}

    async def fake_assessments(self, codes):
        return [{"code": c, "rating": "high", "rating_label": "高价值"} for c in codes]

    monkeypatch.setattr(news_link_mod.NewsStockLinkEngine, "get_stock_signals", fake_signals)
    monkeypatch.setattr(value_svc_mod.StockValueService, "get_latest_assessments", fake_assessments)
    monkeypatch.setattr(pre_market_mod.PreMarketAnalysisService, "get_latest", lambda self, limit=1: [_make_pre_market()])


def test_analyze_index_technical_fields(db_manager):
    """三大指数技术面：合成日线经 StockTrendAnalyzer 后输出完整字段。"""
    service = MarketReviewService(db_manager=db_manager)
    results = service._collect_index_technicals()
    assert len(results) == 3
    for item in results:
        assert item["close"] > 0
        assert item["ma5"] > 0 and item["ma10"] > 0 and item["ma20"] > 0
        assert "macd_dif" in item and "macd_dea" in item and "macd_bar" in item
        # macd_status 输出英文机器枚举（中文展示由 macd_signal 承载）
        assert item["macd_status"] in {
            "golden_cross_zero", "golden_cross", "bullish", "crossing_up",
            "crossing_down", "bearish", "death_cross", "neutral",
        }
        assert item["macd_signal"]
        assert "rsi_6" in item and "rsi_status" in item
        assert isinstance(item["support_levels"], list) and item["support_levels"]
        assert isinstance(item["resistance_levels"], list) and item["resistance_levels"]
        assert 0 <= item["signal_score"] <= 100
        assert item["summary"]


def test_northbound_date_record_is_json_safe(db_manager, monkeypatch):
    """北向资金返回含 date 的记录时，run_analysis 仍能正常持久化。"""
    from datetime import date as _date

    service = MarketReviewService(db_manager=db_manager)
    _patch_collectors(monkeypatch, service)
    monkeypatch.setattr(service, "_collect_northbound", lambda: {
        "source": "stock_hsgt_fund_flow_summary_em",
        "rows": 1,
        "latest": {"日期": _date(2026, 8, 4), "净流入": 12.5, "成交额": 1000},
    })

    result = service.run_analysis(record_date=date(2026, 8, 5), force=True)
    assert result["cached"] is False
    stored = service.get_latest(limit=1)[0]
    assert stored["report"]["market_assessment"]["sentiment"]["northbound"]["latest"]["日期"] == "2026-08-04"


def test_run_analysis_report_structure(db_manager, monkeypatch):
    """综合报告：市场研判 / 大盘复盘 / 个股预测 / 策略 各章齐全，且同日去重、force 覆盖。"""
    service = MarketReviewService(db_manager=db_manager)
    _patch_collectors(monkeypatch, service)
    monkeypatch.setattr(
        service, "_market_regime_for",
        lambda d: {"regime": "range", "label": "震荡整理", "score": 0.0,
                   "confidence": 0.0, "fallback": False, "features": {}})

    record_date = date(2026, 8, 5)
    result = service.run_analysis(record_date=record_date)
    assert result["cached"] is False
    assert result["record_date"] == "2026-08-05"
    assert result["risk_posture"] == "risk_on"

    report = result["report"]
    # 一、市场研判（复用开盘前 + 情绪）
    assert report["market_assessment"]["title"] == "市场整体态势"
    sentiment = report["market_assessment"]["sentiment"]
    assert sentiment["market_stats"]["up_count"] == 3725
    # 二、MARKET REVIEW
    assert report["market_review"]["title"] == "全球市场表现"
    # 三、大盘复盘
    index_review = report["index_review"]
    assert len(index_review["indices"]) == 3
    assert index_review["summary"]
    # 四、个股分析预测
    stock_section = report["stock_section"]
    assert len(stock_section["stocks"]) == 2
    stock = stock_section["stocks"][0]
    assert stock["short_term"]["direction"] in ("看多", "看空", "震荡")
    assert stock["medium_term"]["direction"] in ("看多", "看空", "震荡")
    assert stock["support_levels"] == [95.0, 90.0]
    assert stock["resistance_levels"] == [105.0, 110.0]
    assert stock["stop_loss"] == pytest.approx(95.0)
    assert stock["value_rating"] == "high"
    # 五、策略
    strategy = report["strategy"]
    assert strategy["allocation"]["core"] + strategy["allocation"]["satellite"] + strategy["allocation"]["theme"] == 100
    assert "风险" in strategy["risk_control"][0] or "止损" in strategy["risk_control"][0]
    # 六、风险提示
    assert report["risk_disclosure"]["title"] == "风险提示"
    # 七、市场 regime（与盯盘执行/台账共用单一输出口径）
    assert report["market_regime"]["regime"] in ("trend_up", "range", "trend_down")
    assert report["market_regime"]["fallback"] is False

    # 同日再次执行：直接返回缓存
    again = service.run_analysis(record_date=record_date)
    assert again["cached"] is True
    assert len(service.get_latest(limit=1)) == 1

    # force 覆盖
    monkeypatch.setattr(pre_market_mod.PreMarketAnalysisService, "get_latest", lambda self, limit=1: [])
    forced = service.run_analysis(record_date=record_date, force=True)
    assert forced["cached"] is False
    assert forced["risk_posture"] == "neutral"


def test_run_analysis_degraded_blue_chip_fallback(db_manager, monkeypatch):
    """个股池为空时：降级为蓝筹技术面初筛，报告与数据状态明确标注。"""
    from datetime import date as _date

    from src.services.market_review_service import BLUE_CHIP_FALLBACK_POOL

    service = MarketReviewService(db_manager=db_manager)
    _patch_collectors(monkeypatch, service)
    monkeypatch.setattr(service, "_collect_stock_candidates", lambda: [])
    # 一级兜底（本地仓库全市场初筛）置空，验证二级「固定蓝筹」兜底仍然生效
    monkeypatch.setattr(
        MarketReviewService,
        "_select_warehouse_fallback_candidates",
        staticmethod(lambda limit=None: []),
    )

    result = service.run_analysis(record_date=_date(2026, 8, 5), force=True)
    stock_section = result["report"]["stock_section"]
    assert stock_section["degraded"] is True
    assert len(stock_section["stocks"]) == len(BLUE_CHIP_FALLBACK_POOL)
    # 蓝筹标的名称出现在个股列表中
    names = {s["name"] for s in stock_section["stocks"]}
    assert "贵州茅台" in names and "宁德时代" in names
    # 摘要与数据状态明确标注降级
    assert "技术面初筛" in stock_section["summary"]
    assert any("降级为蓝筹技术面初筛" in m for m in result["data_status"]["missing"])
    assert result["data_status"]["overall"] == "partial"


def test_run_analysis_degraded_prefers_warehouse_screen(db_manager, monkeypatch):
    """个股池为空时：一级兜底优先用「本地仓库全市场技术面初筛」，而非固定 8 只蓝筹。

    2026-10-08：原兜底恒为 BLUE_CHIP_FALLBACK_POOL，连续降级日的分析横截面为零；
    改为先在本地仓库做流动性 + 技术面筛选，只有仓库不可用才退到固定蓝筹。
    """
    from datetime import date as _date

    service = MarketReviewService(db_manager=db_manager)
    _patch_collectors(monkeypatch, service)
    monkeypatch.setattr(service, "_collect_stock_candidates", lambda: [])
    monkeypatch.setattr(
        MarketReviewService,
        "_select_warehouse_fallback_candidates",
        staticmethod(lambda limit=None: [{"code": "600001", "name": "邯郸钢铁"}]),
    )

    result = service.run_analysis(record_date=_date(2026, 8, 5), force=True)
    stock_section = result["report"]["stock_section"]
    assert stock_section["degraded"] is True
    assert [s["code"] for s in stock_section["stocks"]] == ["600001"]
    assert "全市场技术面初筛" in stock_section["summary"]
    assert any(
        "降级为全市场技术面初筛" in m for m in result["data_status"]["missing"]
    )


def test_run_analysis_not_degraded_when_pool_present(db_manager, monkeypatch):
    """个股池非空时：不触发降级标识。"""
    from datetime import date as _date

    service = MarketReviewService(db_manager=db_manager)
    _patch_collectors(monkeypatch, service)

    result = service.run_analysis(record_date=_date(2026, 8, 5), force=True)
    stock_section = result["report"]["stock_section"]
    assert stock_section["degraded"] is False
    assert not any("降级为蓝筹技术面初筛" in m for m in result["data_status"]["missing"])


def test_compute_period_changes():
    """测试日线数据按周/月重采样计算涨跌幅及边界容错。"""
    from src.services.market_review_service import _compute_period_changes

    # 1. 空数据容错
    assert _compute_period_changes(None) == []
    assert _compute_period_changes(pd.DataFrame()) == []
    assert _compute_period_changes(pd.DataFrame({"date": ["2026-08-01"], "close": [100.0]})) == []

    # 2. 正常多周期计算
    df = _make_index_df(60)
    week_changes = _compute_period_changes(df, period="W", n=8)
    assert isinstance(week_changes, list)
    assert len(week_changes) > 0
    assert all(isinstance(c, (int, float)) for c in week_changes)

    month_changes = _compute_period_changes(df, period="M", n=3)
    assert isinstance(month_changes, list)
    assert len(month_changes) > 0



def test_warehouse_fallback_picks_liquid_multihead_stocks(tmp_path, monkeypatch):
    """降级兜底：本地仓库初筛须过滤低流动性、并把多头排列者排在前面。

    2026-10-08：原兜底是固定 8 只蓝筹，连续降级日的分析横截面为零。改为仓库全市场筛选。
    """
    import duckdb

    from src.services.market_review_service import MarketReviewService

    warehouse = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(warehouse))
    con.execute(
        "CREATE TABLE daily_bars ("
        "trade_date DATE, code VARCHAR, close DOUBLE, amount DOUBLE, pct_chg DOUBLE, "
        "ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE)"
    )
    con.executemany(
        "INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?)",
        [
            # 多头排列 + 放量 + 上涨 → 应排第一
            ("2026-10-08", "600001", 10.0, 2e8, 1.0, 9.5, 9.0, 8.5, 2.0),
            # 空头排列 + 缩量 + 下跌 → 分数低
            ("2026-10-08", "600002", 10.0, 2e8, -1.0, 10.5, 11.0, 12.0, 0.5),
            # 成交额不足 1 亿 → 应被流动性过滤
            ("2026-10-08", "600003", 10.0, 1e6, 5.0, 9.9, 9.8, 9.7, 3.0),
            # 更早的交易日不应参与
            ("2026-09-30", "600004", 10.0, 5e8, 9.0, 9.0, 8.0, 7.0, 5.0),
        ],
    )
    con.close()

    monkeypatch.setenv("MARKET_QUANT_WAREHOUSE_PATH", str(warehouse))
    picked = MarketReviewService._select_warehouse_fallback_candidates(limit=5)
    codes = [item["code"] for item in picked]

    assert codes[0] == "600001"
    assert "600002" in codes
    assert "600003" not in codes        # 流动性不足被过滤
    assert "600004" not in codes        # 非最新交易日被排除


def test_warehouse_fallback_returns_empty_when_warehouse_missing(tmp_path, monkeypatch):
    """仓库缺失时必须返回空表，让调用方退到固定蓝筹兜底。"""
    from src.services.market_review_service import MarketReviewService

    monkeypatch.setenv("MARKET_QUANT_WAREHOUSE_PATH", str(tmp_path / "nope.duckdb"))
    assert MarketReviewService._select_warehouse_fallback_candidates(limit=5) == []


def test_collect_stock_candidates_filters_special_treatment(db_manager, monkeypatch):
    """ST/*ST/退市整理 标的不得进入个股池（与 sim_trading 同一约定）。"""
    import asyncio

    from src.services.news_stock_link import NewsStockLinkEngine

    async def fake_links(self, lookback_hours=24, min_abs_impact=5.0, limit=20, min_mentions=2):
        return {
            "stocks": [
                {"code": "000911", "name": "*ST广糖"},
                {"code": "600001", "name": "邯郸钢铁"},
                {"code": "000002", "name": "退市海润"},
                {"code": "600002", "name": "PT水仙"},
            ]
        }

    monkeypatch.setattr(NewsStockLinkEngine, "get_stock_links", fake_links)
    # 同步执行协程，避免依赖常驻后台事件循环
    monkeypatch.setattr(
        "src.services.market_review_service._run_async_safe",
        lambda coro: asyncio.run(coro),
    )

    service = MarketReviewService(db_manager=db_manager)
    codes = [c["code"] for c in service._collect_stock_candidates()]
    assert codes == ["600001"]


def test_warehouse_fallback_filters_special_treatment(tmp_path, monkeypatch):
    """仓库初筛同样剔除 ST 标的（仓库刷新已排除，仍做二次防御）。"""
    import duckdb

    from src.services.market_review_service import MarketReviewService

    warehouse = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(warehouse))
    con.execute(
        "CREATE TABLE daily_bars ("
        "trade_date DATE, code VARCHAR, close DOUBLE, amount DOUBLE, pct_chg DOUBLE, "
        "ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE)"
    )
    con.executemany(
        "INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?,?)",
        [
            # ST 标的分数最高，但必须被剔除
            ("2026-10-08", "000911", 50.0, 5e8, 9.0, 40.0, 30.0, 20.0, 5.0),
            ("2026-10-08", "600001", 10.0, 2e8, 1.0, 9.5, 9.0, 8.5, 2.0),
        ],
    )
    con.close()

    monkeypatch.setenv("MARKET_QUANT_WAREHOUSE_PATH", str(warehouse))
    monkeypatch.setattr(
        "src.data.stock_index_loader.get_index_stock_name",
        lambda code: {"000911": "*ST广糖", "600001": "邯郸钢铁"}.get(str(code), ""),
    )

    codes = [
        item["code"]
        for item in MarketReviewService._select_warehouse_fallback_candidates(limit=5)
    ]
    assert "000911" not in codes
    assert codes == ["600001"]


def test_is_special_treatment_name_markers():
    """ST 判定覆盖 ST/*ST/退市整理/PT，且不影响正常名称。"""
    from src.services.market_review_service import _is_special_treatment_name

    assert _is_special_treatment_name("*ST广糖")
    assert _is_special_treatment_name("ST广糖")
    assert _is_special_treatment_name("退市海润")
    assert _is_special_treatment_name("PT水仙")
    assert not _is_special_treatment_name("宁德时代")
    assert not _is_special_treatment_name("")
    assert not _is_special_treatment_name("稳健医疗")
