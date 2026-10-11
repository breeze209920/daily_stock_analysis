# -*- coding: utf-8 -*-
"""融合台账：首次留存不可修改 + 字段落库测试。"""
from __future__ import annotations

from datetime import date

from src.services.quant import next_day_fusion_ledger as l


def _prediction() -> dict:
    day = date.today().isoformat()
    return {
        "as_of_date": day,
        "target_date": day,
        "prev_close": 10.0,
        "source": "panel",
        "model_raw_open": 10.2, "model_raw_high": 10.5,
        "model_raw_low": 9.9, "model_raw_close": 10.3,
        "calibrated_open": 10.0, "calibrated_high": 10.4,
        "calibrated_low": 9.8, "calibrated_close": 10.05,
        "open": 10.1, "high": 10.45, "low": 9.85, "close": 10.2,
        "fusion": {
            "market": {
                "source": "comprehensive", "score": 62.0, "coverage": 0.9,
                "confidence": "high", "gate": 1.0, "gated_support": 0.24,
                "hard_vetoes": [],
            },
            "news": {"impact": 0.1, "news_count": 2},
            "combined_support": 0.184,
            "adjust_pct": 0.55,
            "atr_pct": 6.0,
        },
    }


def test_record_fusion_first_write_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_FUSION_LEDGER_PATH", str(tmp_path / "fusion.db"))

    assert l.record_fusion(stock_code="600001", stock_name="A", prediction=_prediction())
    assert l.record_fusion(stock_code="600001", stock_name="A", prediction=_prediction()) is False

    rows = l.list_recent(days=7)
    assert len(rows) == 1
    row = rows[0]
    assert row["comprehensive_score"] == 62.0
    assert row["comprehensive_coverage"] == 0.9
    assert row["news_count"] == 2
    assert row["fused_close"] == 10.2
    assert row["model_raw_close"] == 10.3
    assert row["calibrated_close"] == 10.05
