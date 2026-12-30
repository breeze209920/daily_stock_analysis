# -*- coding: utf-8 -*-
"""前置类目影响评估与 OHLC 闸门/一致性校验回归。"""

from __future__ import annotations

import json

import pytest

from src.services.quant import category_impact_assessment as cia


def _contract_dates(days_back: int = 1) -> tuple:
    """构造自洽的 ``(锚点日, 目标日)``：锚点 = 今天之前第 N 个交易日，目标 = 锚点次一交易日。

    四价产物要求目标日正好是锚点日的下一交易日；写死日期会随日历推进腐烂。
    """
    from datetime import date, timedelta

    from src.core.trading_calendar import is_market_open, nth_trading_day

    cursor = date.today()
    anchor = None
    remaining = days_back
    while remaining > 0:
        cursor -= timedelta(days=1)
        if is_market_open("cn", cursor):
            anchor = cursor
            remaining -= 1
    return anchor.isoformat(), nth_trading_day("cn", anchor, 2).isoformat()


def _ready_assessment() -> dict:
    return {
        "schema_version": 1,
        "assessment_id": "2026-11-05-120000",
        "status": "ready",
        "as_of_date": "2026-11-05",
        "target_date": "2026-11-06",
        "stock_categories": {"600519": "tech", "000001": "finance"},
        "categories": {
            "tech": {
                "category_code": "tech",
                "category_name": "科技",
                "momentum_score": 1.0,
                "direction": "up",
                "impact_weight": 1.0,
                "bias_pct": 0.30,
            },
            "finance": {
                "category_code": "finance",
                "category_name": "金融",
                "momentum_score": -1.0,
                "direction": "down",
                "impact_weight": 1.0,
                "bias_pct": -0.30,
            },
        },
        "report": {"headline": "测试评估", "market_direction": "up"},
    }


def test_build_assessment_missing_without_external_snapshot(monkeypatch):
    monkeypatch.setattr(cia, "_load_pre_market_snapshot", lambda: {})
    monkeypatch.setattr(cia, "_load_category_trends", lambda: {})
    monkeypatch.setattr(cia, "_load_stock_categories", lambda: {})

    payload = cia.build_assessment(persist=False)

    assert payload["status"] == "missing"
    assert payload["missing_reason"] == "external_market_snapshot_unavailable"
    assert payload["categories"] == {}


def test_load_pre_market_snapshot_reads_index_groups_indices(monkeypatch):
    """盘前分析 payload 的分组键是 `indices`；读取端必须兼容该键，否则闸门永远 missing。"""
    from src.services import pre_market_service

    class _FakeService:
        def get_latest(self, limit: int = 1):
            return [
                {
                    "record_date": "2026-11-06",
                    "risk_posture": "risk_on",
                    "global_score": 1.4,
                    "index_groups": [
                        {"region": "us", "indices": [{"code": "spx", "change_pct": 0.21}]},
                        {"region": "hk", "items": [{"code": "HSI", "change_pct": 1.37}]},
                    ],
                    "macro": {"items": [{"code": "VIX", "change_pct": -2.0}]},
                }
            ]

    monkeypatch.setattr(pre_market_service, "PreMarketAnalysisService", _FakeService)

    snapshot = cia._load_pre_market_snapshot()

    assert snapshot["indices"] == {"SPX": 0.21, "HSI": 1.37, "VIX": -2.0}


def _current_snapshot(**overrides) -> dict:
    """构造一份「交易日与时间戳都对齐当前时刻」的盘前快照，避免新鲜度校验拦截。"""
    from datetime import datetime

    snapshot = {
        "record_date": cia._latest_trading_day("cn"),
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "indices": {"IXIC": 2.0, "HSI": -1.0},
        "index_details": {},
        "data_status": {},
    }
    snapshot.update(overrides)
    return snapshot


def test_build_assessment_computes_weight_and_bias(monkeypatch):
    monkeypatch.setattr(
        cia,
        "_load_pre_market_snapshot",
        lambda: _current_snapshot(indices={"IXIC": 2.0, "HSI": -1.0}),
    )
    monkeypatch.setattr(
        cia,
        "_load_category_trends",
        lambda: {
            "tech": {
                "category_code": "tech",
                "momentum_score": 1.2,
                "trend_status": "leading_bull",
                "trend_label": "🔥 强势领涨",
                "trend_direction": "up",
                "trend_reason": "test",
            },
            "finance": {
                "category_code": "finance",
                "momentum_score": -0.8,
                "trend_status": "moderate_bear",
                "trend_label": "📉 承压整理",
                "trend_direction": "down",
                "trend_reason": "test",
            },
        },
    )
    monkeypatch.setattr(
        cia,
        "_load_stock_categories",
        lambda: {"600519": "tech", "000001": "tech", "601318": "finance"},
    )

    payload = cia.build_assessment(persist=False)

    assert payload["status"] == "ready"
    assert payload["freshness"]["status"] == "ok"
    assert payload["target_date"]
    tech = payload["categories"]["tech"]
    finance = payload["categories"]["finance"]
    assert tech["direction"] == "up"
    assert tech["bias_pct"] > 0
    assert tech["impact_weight"] > finance["impact_weight"]
    assert finance["bias_pct"] < 0
    assert "科技" in payload["report"]["headline"]


def test_snapshot_freshness_rejects_session_mismatch_and_expired():
    from datetime import datetime, timedelta

    stale = _current_snapshot(record_date="2020-01-02")
    info = cia.snapshot_freshness(stale)
    assert info["status"] == "rejected"
    assert "snapshot_session_mismatch" in info["reasons"]

    expired = _current_snapshot(
        collected_at=(datetime.now() - timedelta(hours=48)).isoformat(timespec="seconds"),
    )
    info2 = cia.snapshot_freshness(expired)
    assert info2["status"] == "rejected"
    assert "snapshot_expired" in info2["reasons"]

    missing_ts = _current_snapshot(collected_at=None, generated_at=None)
    info3 = cia.snapshot_freshness(missing_ts)
    assert info3["status"] == "rejected"
    assert "snapshot_timestamp_missing" in info3["reasons"]


def test_build_assessment_degrades_on_stale_snapshot(monkeypatch):
    monkeypatch.setattr(
        cia, "_load_pre_market_snapshot", lambda: _current_snapshot(record_date="2020-01-02")
    )
    monkeypatch.setattr(cia, "_load_category_trends", lambda: {})
    monkeypatch.setattr(cia, "_load_stock_categories", lambda: {})

    payload = cia.build_assessment(persist=False)

    assert payload["status"] == "degraded"
    assert payload["degraded_reason"] == "snapshot_session_mismatch"
    assert payload["categories"] == {}
    assert payload["freshness"]["status"] == "rejected"


def test_ensure_assessment_blocks_on_expired_snapshot(monkeypatch):
    from datetime import datetime, timedelta

    monkeypatch.setattr(cia, "load_assessment", lambda: None)
    monkeypatch.setattr(
        cia,
        "_load_pre_market_snapshot",
        lambda: _current_snapshot(
            collected_at=(datetime.now() - timedelta(hours=48)).isoformat(timespec="seconds"),
        ),
    )
    monkeypatch.setattr(cia, "_load_category_trends", lambda: {})
    monkeypatch.setattr(cia, "_load_stock_categories", lambda: {})

    assessment, error = cia.ensure_assessment(refresh=True, persist=False)

    assert assessment is None
    assert error == "snapshot_expired"


def test_snapshot_freshness_classifies_index_as_of_states():
    from datetime import datetime

    from src.core.trading_calendar import get_effective_trading_date

    now = datetime.now()
    us_expected = str(get_effective_trading_date("us", current_time=now))[:10]
    snap = _current_snapshot(
        index_details={
            "SPX": {"code": "SPX", "change_pct": 0.5, "as_of": us_expected, "region": "us"},
            "DJI": {"code": "DJI", "change_pct": 0.1, "as_of": "2020-01-02", "region": "us"},
            "HSI": {"code": "HSI", "change_pct": -0.2, "as_of": None, "region": "hk"},
        },
        data_status={"groups": [{"region": "kr", "status": "unavailable"}]},
    )

    info = cia.snapshot_freshness(snap, now=now)

    assert info["status"] == "degraded"
    states = {item["code"]: item["state"] for item in info["index_states"]}
    assert states["SPX"] == "current"
    assert states["DJI"] == "stale"
    assert states["HSI"] == "unknown"
    assert "DJI" in info["stale_codes"]
    assert "HSI" in info["unknown_codes"]
    assert "kr" in info["missing_groups"]
    assert "index_groups_unavailable" in info["warnings"]


def test_load_pre_market_snapshot_preserves_index_metadata(monkeypatch):
    from src.services import pre_market_service

    class _FakeService:
        def get_latest(self, limit: int = 1):
            return [{
                "record_date": "2026-12-30",
                "created_at": "2026-12-30T08:20:00",
                "risk_posture": "neutral",
                "global_score": 0.1,
                "index_groups": [{
                    "region": "us",
                    "indices": [{
                        "code": "spx", "change_pct": 0.21,
                        "as_of": "2026-12-29", "source": "yfinance",
                        "fetched_at": "2026-12-30T08:10:00",
                    }],
                }],
                "macro": {"items": [{"code": "VIX", "change_pct": -2.0, "as_of": "2026-12-29"}]},
                "data_status": {"collected_at": "2026-12-30T08:15:00", "groups": []},
            }]

    monkeypatch.setattr(pre_market_service, "PreMarketAnalysisService", _FakeService)

    snapshot = cia._load_pre_market_snapshot()

    assert snapshot["collected_at"] == "2026-12-30T08:15:00"
    assert snapshot["index_details"]["SPX"]["as_of"] == "2026-12-29"
    assert snapshot["index_details"]["SPX"]["source"] == "yfinance"
    assert snapshot["index_details"]["VIX"]["region"] == "us"


def test_resolve_impact_and_bias(monkeypatch):
    assessment = _ready_assessment()
    assert cia.resolve_category_impact(assessment, "sh600519")["category_code"] == "tech"
    assert cia.resolve_category_impact(assessment, "999999") is None
    assert cia.category_bias_pct(assessment, "600519") == pytest.approx(0.30)


def test_consistency_summary_marks_failed_below_threshold(monkeypatch):
    monkeypatch.setenv("NEXT_DAY_CATEGORY_ASSESSMENT_CONSISTENCY_MIN", "0.9")
    items = {
        "a": {"category_consistency": {"status": "consistent"}},
        "b": {"category_consistency": {"status": "consistent"}},
        "c": {"category_consistency": {"status": "inconsistent"}},
    }
    summary = cia.summarize_consistency(items)

    assert summary["status"] == "failed"
    assert summary["consistent"] == 2
    assert summary["inconsistent"] == 1
    assert summary["ratio"] == pytest.approx(0.6667)


def test_predict_ohlc_applies_category_bias(monkeypatch):
    from src.services.quant import jiayi_composite_score as score

    def _fake_forecast(code, **kwargs):
        return {
            "success": True,
            "as_of_date": "2026-11-05",
            "next_trading_date": "2026-11-06",
            "summary": {
                "last_close": 10.0,
                "next_day_open": 10.05,
                "next_day_high": 10.15,
                "next_day_low": 9.95,
                "next_day_close": 10.10,
                "next_day_confidence": 0.6,
                "next_day_prob_up": 0.6,
            },
        }

    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast", _fake_forecast
    )

    base = score.predict_ohlc("600519")
    pred = score.predict_ohlc("600519", assessment=_ready_assessment())

    assert base is not None and pred is not None
    assert pred["category_code"] == "tech"
    assert pred["category_impact"]["applied_bias_pct"] == pytest.approx(0.30)
    assert pred["close"] == pytest.approx(base["close"] * 1.003, abs=0.02)
    assert pred["category_consistency"]["status"] == "consistent"
    assert pred["assessment_id"] == "2026-11-05-120000"


def test_consistency_summary_counts_overridden_separately():
    items = {
        "a": {"category_consistency": {"status": "consistent"}},
        "b": {"category_consistency": {"status": "overridden"}},
        "c": {"category_consistency": {"status": "inconsistent"}},
    }
    summary = cia.summarize_consistency(items)

    assert summary["consistent"] == 1
    assert summary["overridden"] == 1
    assert summary["inconsistent"] == 1
    assert summary["ratio"] == pytest.approx(0.5)


def test_predict_ohlc_marks_strong_opposite_move_overridden(monkeypatch):
    from src.services.quant import jiayi_composite_score as score

    def _fake_forecast(code, **kwargs):
        return {
            "success": True,
            "as_of_date": "2026-11-05",
            "next_trading_date": "2026-11-06",
            "summary": {
                "last_close": 10.0,
                "next_day_open": 9.4,
                "next_day_high": 9.5,
                "next_day_low": 9.3,
                "next_day_close": 9.4,
            },
        }

    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast", _fake_forecast
    )
    pred = score.predict_ohlc("600519", assessment=_ready_assessment())

    assert pred is not None
    assert pred["category_consistency"]["status"] == "overridden"


def test_predict_ohlc_gate_blocks_without_assessment(monkeypatch):
    from src.services.quant import jiayi_composite_score as score

    monkeypatch.setenv("NEXT_DAY_CATEGORY_ASSESSMENT_GATE", "1")
    monkeypatch.setattr(cia, "ensure_assessment", lambda **_: (None, "external_market_snapshot_unavailable"))

    error_box: dict = {}
    pred = score.predict_ohlc("600519", enforce_assessment=True, error_out=error_box)

    assert pred is None
    assert "pre_assessment_missing" in error_box["reason"]


def test_build_all_gate_blocks_and_writes_nothing(monkeypatch, tmp_path):
    from src.services.quant import jiayi_composite_score as score
    from src.services.quant import next_day_four_price_all as fp_all

    monkeypatch.setenv("NEXT_DAY_CATEGORY_ASSESSMENT_GATE", "1")
    monkeypatch.setattr(
        cia, "ensure_assessment", lambda **_: (None, "external_market_snapshot_unavailable")
    )
    monkeypatch.setattr(score, "_load_quant_universe", lambda: {"600519": {"name": "贵州茅台"}})

    out = tmp_path / "four_price.json"
    payload = fp_all.build_all(codes=["600519"], out_path=str(out), record_ledger=False)

    assert payload["status"] == "blocked"
    assert payload["count"] == 0
    assert payload["items"] == {}
    assert not out.exists()


def test_build_all_rejects_output_when_consistency_fails(monkeypatch, tmp_path):
    from src.services.quant import jiayi_composite_score as score
    from src.services.quant import next_day_four_price_all as fp_all

    assessment = _ready_assessment()
    as_of, target = _contract_dates()
    monkeypatch.setattr(cia, "ensure_assessment", lambda **_: (assessment, ""))
    monkeypatch.setattr(score, "_load_quant_universe", lambda: {"600519": {"name": "贵州茅台"}})
    monkeypatch.setattr(
        score,
        "predict_ohlc",
        lambda code, **_: {
            "as_of_date": as_of,
            "target_date": target,
            "open": 10.0,
            "high": 10.1,
            "low": 9.9,
            "close": 9.9,
            "prev_close": 10.0,
            "change_pct": -1.0,
            "source": "engine",
            "category_consistency": {
                "status": "inconsistent",
                "predicted_direction": "down",
                "category_direction": "up",
                "category_code": "tech",
            },
        },
    )

    out = tmp_path / "four_price.json"
    out.write_text('{"count": 99}', encoding="utf-8")

    payload = fp_all.build_all(
        codes=["600519"], out_path=str(out), record_ledger=True, assessment=assessment
    )

    assert payload["status"] == "validation_failed"
    assert payload["ledger"] == {}
    assert payload["ledger_blocked_reason"] == "category_consistency_failed"
    # 正式产物保持上一版，候选写入 rejected 文件。
    assert json.loads(out.read_text(encoding="utf-8"))["count"] == 99
    assert (tmp_path / "four_price.rejected.json").exists()
