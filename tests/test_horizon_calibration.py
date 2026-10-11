# -*- coding: utf-8 -*-

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.services.kronos import horizon_calibration as calibration
from src.services.kronos.horizon_intelligence import adaptive_band_scale, calibrate_confidence


def _write_payload(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "meta": {
                    "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "stocks": 20,
                },
                "global": {
                    "3d": {
                        "samples": 100,
                        "direction_accuracy": 40.0,
                        "coverage_86": 80.0,
                        "bias_pct": -1.0,
                    }
                },
                "buckets": {
                    "main": {
                        "3d": {
                            "samples": 80,
                            "direction_accuracy": 35.0,
                            "coverage_86": 65.0,
                            "bias_pct": -1.5,
                        }
                    }
                },
                "contexts": {
                    "main|mid_vol|up": {
                        "3d": {
                            "samples": 40,
                            "direction_accuracy": 30.0,
                            "coverage_86": 60.0,
                            "bias_pct": -2.0,
                        }
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_empirical_calibration_applies_band_and_bias_correction(tmp_path, monkeypatch) -> None:
    path = tmp_path / "horizon.json"
    _write_payload(path)
    monkeypatch.setenv("KRONOS_HORIZON_CALIBRATION_FILE", str(path))
    calibration.clear_cache()

    correction = calibration.get_correction(
        "600519",
        3,
        volatility_pct=2.0,
        trend="up",
    )
    assert correction["confidence_factor"] == 1.0
    assert correction["band_multiplier"] > 1.2
    assert correction["bias_correction_pct"] > 0

    raw_conf, components = calibrate_confidence(
        raw_confidence=80,
        pred_len=3,
        up_ratio=65,
        dispersion_pct=2,
        sample_count=5,
        consensus_score=70,
        data_quality_score=95,
        direction="up",
        stock_code="600519",
    )
    assert raw_conf >= 70
    assert components["empirical"]["confidence_factor"] == 1.0

    adjusted_band = adaptive_band_scale(
        pred_len=3,
        confidence=70,
        dispersion_pct=2,
        consensus_score=70,
        stock_code="600519",
    )
    neutral_band = adaptive_band_scale(
        pred_len=3,
        confidence=70,
        dispersion_pct=2,
        consensus_score=70,
    )
    assert adjusted_band > neutral_band
    calibration.clear_cache()


def test_build_payload_aggregates_global_and_bucket_metrics() -> None:
    payload = calibration.build_payload(
        [
            {
                "success": True,
                "stock_code": "600519",
                "horizons": {"3d": {"samples": 10, "direction_samples": 10, "direction_accuracy": 40, "coverage_86": 80, "bias_pct": -1}},
                "contexts": {"3d": {"mid_vol|up": {"samples": 10, "direction_samples": 10, "direction_accuracy": 40, "coverage_86": 80, "bias_pct": -1}}},
            },
            {
                "success": True,
                "stock_code": "300750",
                "horizons": {"3d": {"samples": 20, "direction_samples": 20, "direction_accuracy": 55, "coverage_86": 90, "bias_pct": 0.5}},
            },
        ]
    )
    assert payload["meta"]["stocks"] == 2
    assert "codes" not in payload["meta"]
    assert len(payload["meta"]["sample_fingerprint"]) == 16
    assert payload["global"]["3d"]["samples"] == 30
    assert payload["global"]["3d"]["direction_accuracy"] == 50.0
    assert "main" in payload["buckets"]
    assert "growth" in payload["buckets"]
    assert "main|mid_vol|up" in payload["contexts"]


def test_small_bucket_is_gated_and_falls_back_to_global(tmp_path, monkeypatch) -> None:
    path = tmp_path / "small-bucket.json"
    path.write_text(
        json.dumps(
            {
                "meta": {
                    "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "active": True,
                    "thresholds": {
                        "global_min_samples": 100,
                        "bucket_min_samples": 50,
                        "context_min_samples": 30,
                    },
                },
                "global": {
                    "3d": {
                        "samples": 200,
                        "direction_accuracy": 55.0,
                        "coverage_86": 86.0,
                        "bias_pct": 0.0,
                    }
                },
                "buckets": {
                    "main": {
                        "3d": {
                            "samples": 20,
                            "direction_accuracy": 10.0,
                            "coverage_86": 20.0,
                            "bias_pct": -5.0,
                        }
                    }
                },
                "contexts": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KRONOS_HORIZON_CALIBRATION_FILE", str(path))
    calibration.clear_cache()
    correction = calibration.get_correction("600519", 3)
    assert correction["confidence_factor"] == 1.0
    assert correction["band_multiplier"] == 1.0
    calibration.clear_cache()
