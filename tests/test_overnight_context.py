# -*- coding: utf-8 -*-
"""隔夜外盘上下文（盘前层显式特征）与只读缓存校验测试（P1-2）。"""

from datetime import datetime

import pytest

from src.services import overnight_context as oc
from src.services.quant import category_impact_assessment as cia


def _assessment(**overrides):
    payload = {
        "schema_version": 1,
        "status": "ready",
        "generated_at": "2026-12-30T08:30:00",
        "as_of_date": "2026-12-29",
        "target_date": "2026-12-30",
        "freshness": {"status": "degraded", "reasons": [], "warnings": ["index_as_of_unknown"]},
        "source": {
            "pre_market": {
                "record_date": "2026-12-29",
                "index_details": {
                    "SPX": {"code": "SPX", "change_pct": 0.8, "as_of": "2026-12-29",
                            "region": "us", "source": "yfinance"},
                    "IXIC": {"code": "IXIC", "change_pct": 1.2, "as_of": "2026-12-29",
                             "region": "us", "source": "yfinance"},
                    "HSI": {"code": "HSI", "change_pct": -0.5, "as_of": "2026-12-29",
                            "region": "hk", "source": "yfinance"},
                    "VIX": {"code": "VIX", "change_pct": 9.5, "as_of": "2026-12-29",
                            "region": "us", "source": "yfinance"},
                },
                "indices": {"SPX": 0.8, "IXIC": 1.2, "HSI": -0.5, "VIX": 9.5},
            }
        },
        "stock_categories": {"600519": "consumer"},
        "categories": {"consumer": {"category_code": "consumer", "bias_pct": 0.9,
                                    "direction": "up"}},
    }
    payload.update(overrides)
    return payload


def test_category_bias_drives_overnight_score_and_macro_stays_separate(monkeypatch):
    monkeypatch.setattr(cia, "bias_max_pct", lambda: 1.5)
    ctx = oc.build_overnight_context(stock_code="600519", assessment=_assessment())

    assert ctx["available"] is True
    assert ctx["layer"] == "premarket"
    assert ctx["record_date"] == "2026-12-29"
    assert ctx["target_date"] == "2026-12-30"
    assert ctx["index_as_of"] == "2026-12-29"
    # 宏观代理（VIX）不混入区域指数均值
    assert "VIX" not in ctx["index_returns"]
    assert ctx["macro_returns"]["VIX"] == pytest.approx(9.5)
    assert ctx["region_pct"] == {"us": pytest.approx(1.0), "hk": pytest.approx(-0.5)}
    assert ctx["category_code"] == "consumer"
    assert ctx["category_bias_pct"] == pytest.approx(0.9)
    assert ctx["score_basis"] == "category_bias"
    assert ctx["overnight_score"] == pytest.approx(0.6)
    assert ctx["features"]["us_index_pct"] == pytest.approx(1.0)
    assert ctx["warnings"] == ["index_as_of_unknown"]


def test_region_index_mean_fallback_without_category_mapping(monkeypatch):
    monkeypatch.setattr(cia, "bias_max_pct", lambda: 1.5)
    ctx = oc.build_overnight_context(stock_code="000001", assessment=_assessment())

    assert ctx["available"] is True
    assert ctx["category_code"] is None
    assert ctx["score_basis"] == "region_index_mean"
    # 区域权重 us 0.40 / hk 0.15 重新归一：((1.0×0.40) + (-0.5×0.15)) / 0.55 / 2.0
    expected = round((1.0 * 0.40 - 0.5 * 0.15) / 0.55 / 2.0, 4)
    assert ctx["overnight_score"] == pytest.approx(expected)


def test_unavailable_when_cached_assessment_missing_or_expired(monkeypatch):
    monkeypatch.setattr(cia, "load_fresh_assessment", lambda now=None: (None, "assessment_expired"))
    ctx = oc.build_overnight_context(stock_code="600519")

    assert ctx["available"] is False
    assert ctx["reason"] == "assessment_expired"
    assert ctx["overnight_score"] is None
    assert oc.apply_overnight_market(ctx) is None


def test_apply_overnight_market_builds_market_patch():
    ctx = oc.build_overnight_context(stock_code="600519", assessment=_assessment())
    patch = oc.apply_overnight_market(ctx)

    assert patch["overnight_score"] == pytest.approx(0.6)
    detail = patch["overnight"]
    assert detail["basis"] == "category_bias"
    assert detail["category_code"] == "consumer"
    assert detail["as_of"] == "2026-12-29"
    assert detail["target_date"] == "2026-12-30"
    assert detail["region_pct"] == {"us": pytest.approx(1.0), "hk": pytest.approx(-0.5)}
    assert detail["warnings"] == ["index_as_of_unknown"]


def test_load_fresh_assessment_rejects_unready_rejected_and_expired(monkeypatch):
    now = datetime(2026, 12, 30, 9, 0, 0)
    ready = _assessment(
        generated_at="2026-12-30T08:30:00",
        freshness={"status": "ok", "reasons": [], "warnings": []},
    )

    monkeypatch.setattr(cia, "load_assessment", lambda: ready)
    payload, reason = cia.load_fresh_assessment(now=now)
    assert payload is ready and reason == ""

    monkeypatch.setattr(cia, "load_assessment", lambda: _assessment(
        status="degraded", degraded_reason="snapshot_expired"))
    payload, reason = cia.load_fresh_assessment(now=now)
    assert payload is None and reason == "snapshot_expired"

    monkeypatch.setattr(cia, "load_assessment", lambda: _assessment(
        freshness={"status": "rejected", "reasons": ["snapshot_session_mismatch"], "warnings": []}))
    payload, reason = cia.load_fresh_assessment(now=now)
    assert payload is None and reason == "snapshot_session_mismatch"

    monkeypatch.setattr(cia, "load_assessment", lambda: _assessment(
        generated_at="2026-12-27T08:00:00"))
    payload, reason = cia.load_fresh_assessment(now=now)
    assert payload is None and reason == "assessment_expired"

    monkeypatch.setattr(cia, "load_assessment", lambda: None)
    payload, reason = cia.load_fresh_assessment(now=now)
    assert payload is None and reason == "assessment_missing"
