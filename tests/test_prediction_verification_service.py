# -*- coding: utf-8 -*-
"""融合预测验证服务测试（预测快照同步 / 方向命中 / 周汇总）。"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.config import Config
from src.services.pre_market_service import _cn_now
from src.services.prediction_verification_service import (
    MEDIUM_VERIFY_HORIZON,
    PredictionVerificationService,
)
from src.storage import DatabaseManager, MarketReviewAnalysis, StockPredictionRecord


@pytest.fixture
def pv_db(monkeypatch):
    # 隔离本地日线仓库。本文件的用例都用 monkeypatch 注入 DataFetcherManager 来控制日线，
    # 而 _verify_records_for_code 现已改为「本地 warehouse.duckdb 优先、外部源兜底」——
    # 若不隔离，真实仓库（含全市场 160 根日线）会绕过注入点，使这些用例失去确定性
    # （例如「record_date 之后只有 1 个交易日」的构造会被真实日线淹没）。
    # 这里用项目既有的覆盖变量把仓库指向不存在的文件，强制回落被注入的取数器，
    # 从而保持用例原本「日线完全由 fixture 控制」的语义；断言不变。
    monkeypatch.setenv("MARKET_QUANT_WAREHOUSE_PATH", "/nonexistent/warehouse.duckdb")
    DatabaseManager.reset_instance()
    Config.reset_instance()
    db = DatabaseManager(db_url="sqlite:///:memory:")
    yield db
    DatabaseManager.reset_instance()
    Config.reset_instance()


def _seed_market_review(db, record_date: date) -> None:
    payload = {
        "record_date": record_date.isoformat(),
        "risk_posture": "risk_on",
        "global_score": 1.5,
        "report": {
            "stock_section": {
                "title": "个股分析预测",
                "stocks": [
                    {
                        "code": "600519",
                        "name": "贵州茅台",
                        "close": 1500.0,
                        "tech_score": 72.0,
                        "news_count": 3,
                        "news_impact": 12.5,
                        "value_rating": "high",
                        "short_term": {"direction": "看多", "score": 0.62},
                        "medium_term": {"direction": "看多", "score": 0.55},
                        "support_levels": [1450.0],
                        "resistance_levels": [1600.0],
                        "stop_loss": 1425.0,
                        "explanation": "技术面评分 72",
                    },
                    {
                        "code": "000001",
                        "name": "平安银行",
                        "close": 12.0,
                        "tech_score": 40.0,
                        "news_count": 0,
                        "news_impact": 0.0,
                        "value_rating": None,
                        "short_term": {"direction": "震荡", "score": 0.5},
                        "medium_term": {"direction": "看空", "score": 0.3},
                        "support_levels": [11.5],
                        "resistance_levels": [13.0],
                        "stop_loss": 11.4,
                        "explanation": "数据不足，以观望为主",
                    },
                ],
            }
        },
    }
    with db.get_session() as session:
        session.add(MarketReviewAnalysis(
            record_date=record_date,
            risk_posture="risk_on",
            global_score=1.5,
            payload=json.dumps(payload, ensure_ascii=False),
        ))
        session.commit()


def _make_record(db, code: str, record_date: date, verified: bool = True) -> None:
    verify = {}
    if verified:
        verify = {
            "1": {"fwd_return": 0.01, "actual_close": 1515.0, "hit": True},
            "3": {"fwd_return": 0.03, "actual_close": 1545.0, "hit": True},
            "10": {"fwd_return": 0.05, "actual_close": 1575.0, "hit": True},
        }
    with db.get_session() as session:
        session.add(StockPredictionRecord(
            code=code,
            name="测试",
            record_date=record_date,
            close=1500.0,
            short_direction="看多",
            short_score=0.62,
            medium_direction="看多",
            medium_score=0.55,
            verify_horizons=json.dumps(verify) if verified else None,
            verified_at=_cn_now() if verified else None,
            payload='{}',
        ))
        session.commit()


def test_sync_from_market_review_extracts_forecasts(pv_db) -> None:
    _seed_market_review(pv_db, date(2026, 8, 5))
    service = PredictionVerificationService(db_manager=pv_db)
    result = service.sync_from_market_review(record_date=date(2026, 8, 5))
    assert result["synced"] == 2
    rows = service._load_by_date(date(2026, 8, 5))
    assert len(rows) == 2
    by_code = {r.code: r for r in rows}
    assert by_code["600519"].short_direction == "看多"
    assert by_code["600519"].medium_direction == "看多"
    assert by_code["000001"].short_direction == "震荡"
    assert by_code["000001"].medium_direction == "看空"
    # 同日重复同步去重
    result2 = service.sync_from_market_review(record_date=date(2026, 8, 5))
    assert result2["synced"] == 2
    assert len(service._load_by_date(date(2026, 8, 5))) == 2


def test_sync_skips_forecasts_without_valid_close(pv_db) -> None:
    """无基准价的条目不得进台账。

    结算端对 ``base <= 0`` 一律 continue，这类行永远拿不到 ``verify_horizons``，
    只会让它所属 cohort 一直「缺 N 条」，把 3 日复核门禁永久卡死
    （2026-10-09 实测：301718 未上市、920157 上市首日无前收、韩股无行情源）。
    """
    record_date = date(2026, 10, 9)
    stocks = [
        {
            "code": "600519",
            "name": "贵州茅台",
            "close": 1500.0,
            "short_term": {"direction": "看多", "score": 0.62},
            "medium_term": {"direction": "看多", "score": 0.55},
        },
        {
            "code": "301718",
            "name": "",
            "close": 0.0,
            "tech_score": 50.0,
            "news_count": 1,
            "news_impact": 40.0,
            "short_term": {"direction": "看多", "score": 0.165},
            "medium_term": {"direction": "看多", "score": 0.1},
            "explanation": "全球资讯关联 1 条，影响 +40.0",
        },
        {
            "code": "920157",
            "name": "",
            "close": None,
            "tech_score": 50.0,
            "news_count": 1,
            "news_impact": 40.0,
            "short_term": {"direction": "看多", "score": 0.165},
            "medium_term": {"direction": "看多", "score": 0.1},
            "explanation": "全球资讯关联 1 条，影响 +40.0",
        },
        {
            "code": "005930",
            "name": "",
            "close": 0,
            "tech_score": 50.0,
            "news_count": 1,
            "news_impact": 40.0,
            "short_term": {"direction": "看多", "score": 0.165},
            "medium_term": {"direction": "看多", "score": 0.1},
            "explanation": "全球资讯关联 1 条，影响 +40.0",
        },
    ]
    payload = {
        "record_date": record_date.isoformat(),
        "report": {"stock_section": {"stocks": stocks}},
    }
    with pv_db.get_session() as session:
        session.add(
            MarketReviewAnalysis(
                record_date=record_date,
                risk_posture="risk_on",
                global_score=1.5,
                payload=json.dumps(payload, ensure_ascii=False),
            )
        )
        session.commit()

    service = PredictionVerificationService(db_manager=pv_db)
    result = service.sync_from_market_review(record_date=record_date)
    assert result["synced"] == 1, result
    rows = service._load_by_date(record_date)
    assert [r.code for r in rows] == ["600519"]
    assert float(rows[0].close) == 1500.0


def test_save_records_force_overrides(pv_db) -> None:
    service = PredictionVerificationService(db_manager=pv_db)
    records = [{
        "code": "600519",
        "name": "贵州茅台",
        "close": 1500.0,
        "short_direction": "看多",
        "short_score": 0.6,
        "medium_direction": "震荡",
        "medium_score": 0.5,
    }]
    service.save_records(records, date(2026, 8, 5))
    records[0]["short_direction"] = "看空"
    saved = service.save_records(records, date(2026, 8, 5), force=True)
    assert len(saved) == 1
    row = service._load_by_date(date(2026, 8, 5))[0]
    assert row.short_direction == "看空"


def test_is_hit_direction_mapping(pv_db) -> None:
    service = PredictionVerificationService(db_manager=pv_db)
    with pv_db.get_session():
        up = StockPredictionRecord(code="A", record_date=date(2026, 8, 5), close=10.0,
                                   short_direction="看多", medium_direction="看多")
        down = StockPredictionRecord(code="B", record_date=date(2026, 8, 5), close=10.0,
                                     short_direction="看空", medium_direction="看空")
        flat = StockPredictionRecord(code="C", record_date=date(2026, 8, 5), close=10.0,
                                     short_direction="震荡", medium_direction="震荡")
    assert service._is_hit(up, 3, 0.02) is True
    assert service._is_hit(up, 3, -0.02) is False
    assert service._is_hit(down, 3, -0.02) is True
    # 震荡方向按 ±1% 区间判定：+2% 超出区间视为未命中（P2 改进契约）
    assert service._is_hit(flat, 3, 0.02) is False
    assert service._is_hit(flat, 3, 0.005) is True
    # 10 日窗口使用中期方向
    assert service._is_hit(up, MEDIUM_VERIFY_HORIZON, 0.01) is True
    assert service._is_hit(down, MEDIUM_VERIFY_HORIZON, 0.01) is False


def test_compute_summary_weekly_and_cumulative(pv_db) -> None:
    service = PredictionVerificationService(db_manager=pv_db)
    _make_record(pv_db, "600519", date(2026, 8, 3))   # 周一
    _make_record(pv_db, "000001", date(2026, 8, 5))   # 周三（同一 ISO 周）
    _make_record(pv_db, "600519", date(2026, 7, 27))  # 上一周
    summary = service.compute_summary(until=date(2026, 8, 5), weeks=2)
    assert len(summary["weekly"]) == 2
    assert summary["weekly"][0]["week_key"] == "2026-W32"
    assert summary["weekly"][0]["verified"] == 2
    assert summary["weekly"][1]["verified"] == 1
    short = summary["cumulative"]["short_term"]
    assert short["samples"] == 3
    assert short["directional"] == 3
    assert short["hit_rate"] == 100.0
    assert short["avg_return"] == pytest.approx(0.03)
    medium = summary["cumulative"]["medium_term"]
    assert medium["hit_rate"] == 100.0


def test_should_run_now_disabled_when_env_off(pv_db) -> None:
    import os

    service = PredictionVerificationService(db_manager=pv_db)
    os.environ["PRED_VERIFY_ENABLED"] = "false"
    try:
        ok, reason = service.should_run_now(now=_cn_now())
        assert ok is False
        assert reason == "disabled"
    finally:
        os.environ.pop("PRED_VERIFY_ENABLED", None)


def test_partial_verify_keeps_pending_until_data_matures(pv_db, monkeypatch) -> None:
    from data_provider import base as data_provider_base

    _make_record(pv_db, "600519", date(2026, 8, 5), verified=False)
    # 日线：record_date(08-05) 之后只有 1 个交易日（08-06），不足 3/10 日窗口
    n = 5
    dates = pd.bdate_range(end="2026-08-06", periods=n)
    close = np.arange(1500, 1500 + n, dtype=float)
    df = pd.DataFrame({
        "date": dates,
        "open": close,
        "high": close + 0.1,
        "low": close - 0.1,
        "close": close,
        "volume": np.full(n, 1e6),
    })

    class _FakeManager:
        def get_daily_data(self, code: str, days: int = 160):
            return df, "Fake"

    monkeypatch.setattr(data_provider_base, "DataFetcherManager", _FakeManager)
    service = PredictionVerificationService(db_manager=pv_db)
    result = service.verify_pending()
    assert result["verified"] == 1
    assert result["completed"] == 0  # 窗口数据未齐备，不算完成
    rows = service._load_by_date(date(2026, 8, 5))
    assert rows[0].verified_at is None  # 保留待验证，等待后续补验
    verify = json.loads(rows[0].verify_horizons)
    assert "1" in verify
    assert "3" not in verify  # 仅 1 日窗口可用
    assert verify["1"]["hit"] is True  # 看多 + 上涨 = 命中
