# -*- coding: utf-8 -*-
"""开盘前综合研判（市场研判 + MARKET REVIEW + 大盘复盘 + 个股预测）服务单元测试。"""

import os
import sys
from datetime import date
from unittest.mock import MagicMock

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


# ---------------------------------------------------------------------------
# 市场统计取数：优先日线仓库（被复盘交易日口径），缺失/覆盖率不足回退 akshare
# ---------------------------------------------------------------------------

_EFFECTIVE_DATE = date(2026, 10, 14)

_WAREHOUSE_STATS = {
    "date": "2026-10-14", "n": 5200, "up": 3100, "down": 1900, "flat": 200,
    "up_ratio": 0.62, "limit_up": 88, "limit_down": 6, "limit_diff": 82,
    "total_amount_yi": 19750.567891, "amount_coverage": 1.0,
}

_AKSHARE_STATS = {
    "up_count": 3725, "down_count": 1620, "flat_count": 180,
    "limit_up_count": 103, "limit_down_count": 1, "total_amount": 26794.63,
}


def _patch_effective_trading_date(monkeypatch) -> None:
    """固定「被复盘交易日」，避免测试依赖运行时点。"""
    monkeypatch.setattr(
        "src.core.trading_calendar.get_effective_trading_date",
        lambda market, current_time=None: _EFFECTIVE_DATE,
    )


def _patch_akshare_market_stats(monkeypatch, stats=None) -> MagicMock:
    """把 akshare 回退分支的 DataFetcherManager 换成假实现，便于断言是否被调用。"""
    manager = MagicMock()
    manager.get_market_stats.return_value = dict(
        _AKSHARE_STATS if stats is None else stats
    )
    monkeypatch.setattr("data_provider.base.DataFetcherManager", MagicMock(return_value=manager))
    return manager


def test_collect_market_stats_prefers_warehouse(monkeypatch):
    """仓库有被复盘交易日数据 → 直接用仓库口径，完全不触发 akshare 抓取。"""
    _patch_effective_trading_date(monkeypatch)
    seen = {}

    def fake_compute(trade_date=None, warehouse_path=None, align_listing_dates=True):
        seen["trade_date"] = trade_date
        return dict(_WAREHOUSE_STATS)

    monkeypatch.setattr(
        "src.services.market_stats_alignment.compute_warehouse_market_stats", fake_compute
    )
    manager = _patch_akshare_market_stats(monkeypatch)

    stats = MarketReviewService._collect_market_stats()

    # 显式传被复盘交易日（而非取仓库最新一天）
    assert seen["trade_date"] == _EFFECTIVE_DATE.isoformat()
    assert stats == {
        "up_count": 3100,
        "down_count": 1900,
        "flat_count": 200,
        "limit_up_count": 88,
        "limit_down_count": 6,
        "total_amount": 19750.57,
    }
    assert isinstance(stats["up_count"], int)
    manager.get_market_stats.assert_not_called()


def test_collect_market_stats_falls_back_when_warehouse_missing(monkeypatch):
    """仓库无该日数据（返回 None）→ 回退 akshare 并使用其结果。"""
    _patch_effective_trading_date(monkeypatch)
    monkeypatch.setattr(
        "src.services.market_stats_alignment.compute_warehouse_market_stats",
        lambda *args, **kwargs: None,
    )
    manager = _patch_akshare_market_stats(monkeypatch)

    stats = MarketReviewService._collect_market_stats()

    assert stats == {
        "up_count": 3725,
        "down_count": 1620,
        "flat_count": 180,
        "limit_up_count": 103,
        "limit_down_count": 1,
        "total_amount": 26794.63,
    }
    manager.get_market_stats.assert_called_once_with(purpose="market_review")


def test_collect_market_stats_falls_back_when_amount_coverage_low(monkeypatch):
    """仓库成交额覆盖率不足（total_amount_yi 为 None）→ 视为不可用并回退 akshare。"""
    _patch_effective_trading_date(monkeypatch)
    partial = dict(_WAREHOUSE_STATS, total_amount_yi=None, amount_coverage=0.42)
    monkeypatch.setattr(
        "src.services.market_stats_alignment.compute_warehouse_market_stats",
        lambda *args, **kwargs: dict(partial),
    )
    manager = _patch_akshare_market_stats(monkeypatch)

    stats = MarketReviewService._collect_market_stats()

    assert stats["total_amount"] == 26794.63
    manager.get_market_stats.assert_called_once_with(purpose="market_review")


def test_collect_market_stats_returns_none_when_both_unavailable(monkeypatch):
    """仓库与 akshare 都拿不到 → 返回 None，让既有 missing 标记逻辑照旧生效。"""
    _patch_effective_trading_date(monkeypatch)
    monkeypatch.setattr(
        "src.services.market_stats_alignment.compute_warehouse_market_stats",
        lambda *args, **kwargs: None,
    )
    _patch_akshare_market_stats(monkeypatch, stats={})

    assert MarketReviewService._collect_market_stats() is None


# ---------------------------------------------------------------------------
# 资金流向取数：北向只取「北向」行求和；两融优先两市合计并换算为元
# ---------------------------------------------------------------------------

def _install_fake_akshare(monkeypatch, **interfaces):
    """用只暴露给定接口的假 akshare 模块替换真实模块（未给出的接口视为不存在）。"""
    import types

    fake = types.ModuleType("akshare")
    for name, func in interfaces.items():
        setattr(fake, name, func)
    monkeypatch.setitem(sys.modules, "akshare", fake)
    return fake


def _make_northbound_df(north_values=(0.0, 0.0), south_values=(10.788410, -16.604191)) -> pd.DataFrame:
    """复刻 stock_hsgt_fund_flow_summary_em 的四行返回（南向「港股通(深)」排在最后）。"""
    return pd.DataFrame([
        {"交易日": "2026-10-15", "类型": "沪港通", "板块": "沪股通", "资金方向": "北向",
         "交易状态": "成交净买额", "成交净买额": north_values[0]},
        {"交易日": "2026-10-15", "类型": "沪港通", "板块": "港股通(沪)", "资金方向": "南向",
         "交易状态": "成交净买额", "成交净买额": south_values[0]},
        {"交易日": "2026-10-15", "类型": "深港通", "板块": "深股通", "资金方向": "北向",
         "交易状态": "成交净买额", "成交净买额": north_values[1]},
        {"交易日": "2026-10-15", "类型": "深港通", "板块": "港股通(深)", "资金方向": "南向",
         "交易状态": "成交净买额", "成交净买额": south_values[1]},
    ])


def test_collect_northbound_sums_only_north_rows(monkeypatch):
    """含南向的 4 行数据：只对「北向」行求和，绝不把南向值当北向。"""
    from src.services.market_weather_forecast_service import _extract_northbound_net_yi

    _install_fake_akshare(
        monkeypatch,
        stock_hsgt_fund_flow_summary_em=lambda: _make_northbound_df((5.0, 3.5)),
    )

    result = MarketReviewService._collect_northbound()

    assert result["source"] == "stock_hsgt_fund_flow_summary_em"
    assert result["rows"] == 4
    assert result["latest"]["资金方向"] == "北向"
    assert result["latest"]["交易日"] == "2026-10-15"
    assert result["latest"]["成交净买额"] == pytest.approx(8.5)
    # 南向值（沪 10.788410 / 深 -16.604191）绝不能被当成北向
    assert result["latest"]["成交净买额"] != pytest.approx(10.788410)
    assert result["latest"]["成交净买额"] != pytest.approx(-16.604191)
    # 天气服务调用方能解析出求和后的亿元值
    assert _extract_northbound_net_yi(result) == pytest.approx(8.5)


def test_collect_northbound_tolerates_padded_direction(monkeypatch):
    """「资金方向」带前后空格时仍能命中北向行。"""
    df = _make_northbound_df((5.0, 3.5))
    df.loc[0, "资金方向"] = " 北向 "
    _install_fake_akshare(monkeypatch, stock_hsgt_fund_flow_summary_em=lambda: df)

    result = MarketReviewService._collect_northbound()

    assert result["latest"]["成交净买额"] == pytest.approx(8.5)


def test_collect_northbound_returns_none_when_north_all_zero(monkeypatch):
    """北向行成交净买额恒为 0（交易所已停发）→ 视为不可用返回 None，不返回假 0。"""
    _install_fake_akshare(
        monkeypatch,
        stock_hsgt_fund_flow_summary_em=lambda: _make_northbound_df(),
    )

    assert MarketReviewService._collect_northbound() is None


def test_collect_northbound_keeps_tail_behaviour_without_direction_column(monkeypatch):
    """无「资金方向」列的时间序列接口保持原 tail(1) 行为。"""
    df = pd.DataFrame([
        {"日期": "2026-10-13", "净流入": 1.0},
        {"日期": "2026-10-14", "净流入": 12.5},
    ])
    _install_fake_akshare(monkeypatch, stock_hsgt_north_net_flow_in_em=lambda: df)

    result = MarketReviewService._collect_northbound()

    assert result["source"] == "stock_hsgt_north_net_flow_in_em"
    assert result["latest"]["日期"] == "2026-10-14"
    # 旧路径经 json_default 统一序列化（数值可能落成字符串），此处只验证数值本身
    assert float(result["latest"]["净流入"]) == pytest.approx(12.5)


def test_collect_margin_prefers_account_info_and_converts_to_yuan(monkeypatch):
    """两市合计接口有值时：用其日期与数值，且金额已由亿元换算为元。"""
    df = pd.DataFrame([
        {"日期": "2026-10-13", "融资余额": 24950.11, "融券余额": 290.0, "融资买入额": 900.0},
        {"日期": "2026-10-14", "融资余额": 25055.36, "融券余额": 295.48, "融资买入额": 950.0},
    ])
    _install_fake_akshare(monkeypatch, stock_margin_account_info=lambda: df)

    result = MarketReviewService._collect_margin()

    assert result["trade_date"] == "2026-10-14"
    assert result["source"] == "stock_margin_account_info"
    # margin_balance = (融资余额 + 融券余额) 亿元 × 1e8
    assert result["margin_balance"] == pytest.approx((25055.36 + 295.48) * 1e8)
    assert result["margin_balance"] / 1e8 == pytest.approx(25055.36 + 295.48)
    assert result["financing_balance"] == pytest.approx(25055.36 * 1e8)
    assert result["financing_buy"] == pytest.approx(950.0 * 1e8)


def test_collect_margin_falls_back_to_sse_when_account_info_missing(monkeypatch):
    """两市合计接口不存在时回退上交所单市口径。"""
    def fake_sse(start_date=None, end_date=None):
        return pd.DataFrame([{
            "信用交易日期": "20261008", "融资融券余额": 1.3e12,
            "融资余额": 1.29e12, "融资买入额": 5e10,
        }])

    _install_fake_akshare(monkeypatch, stock_margin_sse=fake_sse)

    result = MarketReviewService._collect_margin()

    assert result["trade_date"] == "20261008"
    assert result["source"] == "stock_margin_sse"
    assert result["margin_balance"] == pytest.approx(1.3e12)


def test_collect_margin_falls_back_to_sse_when_account_info_raises(monkeypatch):
    """两市合计接口报错（如 ConnectionResetError）时回退上交所。"""
    def boom():
        raise ConnectionResetError("reset by peer")

    def fake_sse(start_date=None, end_date=None):
        return pd.DataFrame([{
            "信用交易日期": "20261008", "融资融券余额": 1.3e12,
            "融资余额": 1.29e12, "融资买入额": 5e10,
        }])

    _install_fake_akshare(monkeypatch, stock_margin_account_info=boom, stock_margin_sse=fake_sse)

    result = MarketReviewService._collect_margin()

    assert result["source"] == "stock_margin_sse"


def test_collect_margin_returns_none_when_all_unavailable(monkeypatch):
    """两个接口都拿不到 → fail-open 返回 None。"""
    _install_fake_akshare(monkeypatch)

    assert MarketReviewService._collect_margin() is None


def _make_market_fund_flow_df() -> pd.DataFrame:
    """复刻 stock_market_fund_flow（东财大盘资金流向）列名，金额单位为「元」。"""
    return pd.DataFrame([
        {"日期": "2026-10-12", "主力净流入-净额": -35430731776.0, "主力净流入-净占比": -2.30},
        {"日期": "2026-10-13", "主力净流入-净额": -9139605504.0, "主力净流入-净占比": -0.55},
        {"日期": "2026-10-14", "主力净流入-净额": -36755019776.0, "主力净流入-净占比": -2.60},
    ])


def test_collect_main_capital_converts_yuan_to_yi(monkeypatch):
    """取最后一行；主力净流入由「元」换算为「亿元」（含负值）。"""
    _install_fake_akshare(monkeypatch, stock_market_fund_flow=_make_market_fund_flow_df)

    result = MarketReviewService._collect_main_capital()

    assert result["source"] == "stock_market_fund_flow"
    assert result["trade_date"] == "2026-10-14"
    assert result["net_inflow_yi"] == pytest.approx(-367.55)
    assert result["net_ratio_pct"] == pytest.approx(-2.6)


def test_collect_main_capital_none_when_interface_raises(monkeypatch):
    def boom():
        raise ConnectionResetError("reset by peer")

    _install_fake_akshare(monkeypatch, stock_market_fund_flow=boom)

    assert MarketReviewService._collect_main_capital() is None


def test_collect_main_capital_none_when_empty_or_missing(monkeypatch):
    """空表 / 接口不存在 均 fail-open 返回 None。"""
    _install_fake_akshare(monkeypatch, stock_market_fund_flow=lambda: pd.DataFrame())
    assert MarketReviewService._collect_main_capital() is None

    _install_fake_akshare(monkeypatch)
    assert MarketReviewService._collect_main_capital() is None


def test_collect_main_capital_none_when_field_not_numeric(monkeypatch):
    df = pd.DataFrame([{"日期": "2026-10-14", "主力净流入-净额": "N/A", "主力净流入-净占比": "--"}])
    _install_fake_akshare(monkeypatch, stock_market_fund_flow=lambda: df)

    assert MarketReviewService._collect_main_capital() is None


def _full_index_technicals() -> list:
    from src.services.market_review_service import A_SHARE_INDICES

    return [{"code": s["symbol"], "name": s["name"]} for s in A_SHARE_INDICES]


def test_build_data_status_capital_sources_marks_missing_sub_sources():
    """资金流向子源缺失 → capital_sources.ok=false，且既有 missing 文案与语义不变。"""
    sentiment = {"market_stats": {"up_count": 1}, "margin": None, "northbound": None}

    status = MarketReviewService._build_data_status(
        _full_index_technicals(), sentiment, [{"code": "600519"}]
    )

    capital = status["capital_sources"]
    assert capital["northbound"]["ok"] is False
    assert capital["northbound"]["value_yi"] is None
    assert capital["northbound"]["error"]
    assert capital["northbound"]["discontinued"] is True
    assert capital["margin"]["ok"] is False
    assert capital["margin"]["error"]
    assert capital["main_capital"]["ok"] is False
    assert capital["main_capital"]["error"]
    # 既有键名 / 文案 / 语义保持不变
    assert status["overall"] == "partial"
    assert "融资融券余额（数据源不可用）" in status["missing"]
    assert "北向资金（数据源未开放，以成交额与融资融券替代监测）" in status["missing"]


def test_build_data_status_capital_sources_reports_present_sources():
    """资金流向子源可用 → capital_sources 带出 source / trade_date / value_yi。"""
    sentiment = {
        "market_stats": {"up_count": 1},
        "margin": {
            "margin_balance": 2.5e12, "trade_date": "2026-10-14",
            "source": "stock_margin_account_info",
        },
        "northbound": {
            "source": "stock_hsgt_fund_flow_summary_em", "rows": 4,
            "latest": {"交易日": "2026-10-15", "资金方向": "北向", "成交净买额": 8.5},
        },
        "main_capital": {
            "trade_date": "2026-10-14", "net_inflow_yi": -367.55,
            "net_ratio_pct": -2.6, "source": "stock_market_fund_flow",
        },
    }

    status = MarketReviewService._build_data_status(
        _full_index_technicals(), sentiment, [{"code": "600519"}]
    )

    capital = status["capital_sources"]
    assert capital["northbound"]["ok"] is True
    assert capital["northbound"]["source"] == "stock_hsgt_fund_flow_summary_em"
    assert capital["northbound"]["trade_date"] == "2026-10-15"
    assert capital["northbound"]["value_yi"] == pytest.approx(8.5)
    # 北向已停发，仅留档、标注 discontinued
    assert capital["northbound"]["discontinued"] is True
    assert capital["margin"]["ok"] is True
    assert capital["margin"]["source"] == "stock_margin_account_info"
    assert capital["margin"]["trade_date"] == "2026-10-14"
    assert capital["main_capital"]["ok"] is True
    assert capital["main_capital"]["source"] == "stock_market_fund_flow"
    assert capital["main_capital"]["trade_date"] == "2026-10-14"
    assert capital["main_capital"]["value_yi"] == pytest.approx(-367.55)
    assert status["missing"] == []
    assert status["overall"] == "ok"


def test_build_data_status_extracts_northbound_from_net_flow_key():
    """时间序列接口（净流入键）也能被 capital_sources 识别为亿元值。"""
    sentiment = {
        "market_stats": {"up_count": 1},
        "margin": None,
        "northbound": {"source": "stock_hsgt_north_net_flow_in_em", "latest": {"日期": "2026-10-14", "净流入": 12.5}},
    }

    status = MarketReviewService._build_data_status(
        _full_index_technicals(), sentiment, [{"code": "600519"}]
    )

    assert status["capital_sources"]["northbound"]["value_yi"] == pytest.approx(12.5)
    assert status["capital_sources"]["northbound"]["trade_date"] == "2026-10-14"
