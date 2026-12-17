# -*- coding: utf-8 -*-
"""验证历史账本的隔离单测（append-only、幂等、趋势、不碰生产权重）。"""
from __future__ import annotations

import json
from pathlib import Path

from src.quant_lab.validation_history import (
    VALIDATION_HISTORY_NAME,
    ValidationHistoryLedger,
    build_snapshot,
    record_identity,
)

PROD = {"trend": 0.35, "momentum": 0.30, "volume": 0.20, "volatility": 0.15}
SHADOW = {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637}


def _report(samples: int, *, ic_delta: float = 0.0003, verdict: str = "tie"):
    return {
        "ledger_records": 491,
        "outcome_samples": samples,
        "production_weights": PROD,
        "shadow_weights": SHADOW,
        "overall": {
            "samples_valid": samples,
            "production_ic": 0.1279,
            "shadow_ic": round(0.1279 + ic_delta, 4),
            "ic_delta": ic_delta,
            "min_delta": 0.01,
            "verdict": verdict,
        },
    }


def test_build_snapshot_keeps_only_scalars_and_hashes():
    snap = build_snapshot(_report(337))
    assert snap["outcome_samples"] == 337
    assert snap["ic_delta"] == 0.0003
    assert snap["verdict"] == "tie"
    assert snap["shadow_weights_hash"] and snap["production_weights_hash"]
    assert snap["weights_written"] is False
    assert snap["production_weights_untouched"] is True
    # 不包含整份报告的大字段
    assert "overall" not in snap and "per_horizon" not in snap


def test_append_is_idempotent_same_day_same_sample(tmp_path: Path):
    led = ValidationHistoryLedger(tmp_path / VALIDATION_HISTORY_NAME)
    first = led.append(_report(337))
    second = led.append(_report(337))
    assert first["appended"] is True
    assert second["appended"] is False
    assert len(led.list_records(limit=10)) == 1


def test_sample_growth_creates_new_record_and_trend(tmp_path: Path):
    led = ValidationHistoryLedger(tmp_path / VALIDATION_HISTORY_NAME)
    led.append(_report(337))
    led.append(_report(500, ic_delta=0.012, verdict="shadow_better"))
    rows = led.list_records(limit=10)
    assert len(rows) == 2
    trend = led.trend()
    assert trend["records"] == 2
    assert trend["samples_series"] == [337, 500]
    assert trend["ic_delta_series"] == [0.0003, 0.012]
    assert trend["verdict_counts"] == {"tie": 1, "shadow_better": 1}
    assert "样本规模已增长" in trend["observation"]


def test_identity_changes_with_weights_hash(tmp_path: Path):
    snap = build_snapshot(_report(337))
    id_a = record_identity(snap, recorded_at="2026-12-17T00:00:00+00:00")
    id_b = record_identity(snap, recorded_at="2026-12-18T00:00:00+00:00")
    assert id_a != id_b  # 跨天新记录
    other = build_snapshot({**_report(337), "shadow_weights": {**SHADOW, "trend": 0.36}})
    assert record_identity(other, recorded_at="2026-12-17T00:00:00+00:00") != id_a


def test_corrupted_ledger_degrades(tmp_path: Path):
    p = tmp_path / VALIDATION_HISTORY_NAME
    p.write_text("not json\n{bad\n" + json.dumps(_report(337)) + "\n", encoding="utf-8")
    led = ValidationHistoryLedger(p)
    rows = led.list_records(limit=10)
    assert len(rows) == 1  # 坏行跳过、好行保留
    assert led.trend()["records"] == 1


def test_ledger_never_writes_production_weights(tmp_path: Path):
    """回归：历史账本只写自身文件，不创建/修改 strength_weights.json。"""
    led = ValidationHistoryLedger(tmp_path / VALIDATION_HISTORY_NAME)
    saved = led.append(_report(337))
    assert saved["weights_written"] is False
    assert saved["production_weights_untouched"] is True
    assert not (tmp_path / "strength_weights.json").exists()
    assert (tmp_path / VALIDATION_HISTORY_NAME).exists()
