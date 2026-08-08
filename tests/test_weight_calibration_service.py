# -*- coding: utf-8 -*-
"""滚动窗口式权重微调服务单测（可解释、有界、不做黑盒）。"""

import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd
import pytest

from src.config import Config
from src.core.kline_predictor import KLinePredictor
from src.services.weight_calibration_service import (
    WeightCalibrationService,
    load_calibration,
)
from src.storage import DatabaseManager, TrendEvalRecord


@pytest.fixture()
def cal_db():
    DatabaseManager.reset_instance()
    Config.reset_instance()
    db = DatabaseManager(db_url="sqlite:///:memory:")
    yield db
    DatabaseManager.reset_instance()
    Config.reset_instance()


def _insert(eval_db, code, record_date, payload):
    rec = TrendEvalRecord(
        code=code,
        record_date=record_date,
        bars=1,
        evaluations=1,
        hit_rate_1d=None,
        avg_return_1d=None,
        payload=json.dumps(payload, ensure_ascii=False),
    )
    with eval_db.get_session() as session:
        session.add(rec)
        session.commit()


def _sub(key, rate_1d, rate_5d, directional=100, samples=200):
    return {key: {"samples": samples, "directional": directional,
                  "hit_rate_1d": rate_1d, "hit_rate_5d": rate_5d, "avg_return_5d": 0.1}}


def _calib_payload(subs, directional=1000, hit=550):
    return {
        "score_buckets": [],
        "horizons": {
            "1": {"directional": directional, "hit": hit},
            "5": {"directional": directional, "hit": round(directional * 0.52)},
        },
        "sub_signals": subs,
    }


def test_calibrate_computes_dimension_proposals(cal_db):
    service = WeightCalibrationService(db_manager=cal_db)
    # candle_bias 池化 1 日命中 (80+55)/2=67.5 vs 基线 55 → +12.5pp → +2
    # weekly 池化 1 日 60 vs 55 → +5pp → +1；divergence 40 vs 55 → -15pp → -2
    payload = _calib_payload({
        **_sub("candle_bias:看涨", 80.0, 60.0),
        **_sub("candle_bias:看跌", 55.0, 50.0),
        **_sub("weekly:up", 60.0, 55.0),
        **_sub("weekly:down", 60.0, 55.0),
        **_sub("divergence:底背离", 40.0, 40.0),
        **_sub("divergence:顶背离", 40.0, 40.0),
    })
    _insert(cal_db, "A", date(2026, 8, 1), payload)

    report = service.calibrate(window_days=60, until=date(2026, 8, 5))
    assert report["baseline_1d"] == 55.0
    assert report["baseline_5d"] == 52.0
    st = report["short_term"]
    assert st["candle_bias"]["delta_pp"] == 12.5
    assert st["candle_bias"]["proposed_delta"] == 2
    assert st["weekly"]["proposed_delta"] == 1
    assert st["divergence"]["proposed_delta"] == -2
    assert st["_summary"]["proposed_total"] == 1  # 2 + 1 - 2
    # 中期（5 日）：candle_bias 池化 55 vs 52 → +3pp 不足门槛
    mt = report["medium_term"]
    assert mt["candle_bias"]["proposed_delta"] == 0
    assert any("滚动窗口权重微调" in line for line in report["weight_proposal"])


def test_calibrate_min_samples_gate_and_no_rows(cal_db):
    service = WeightCalibrationService(db_manager=cal_db)
    # 样本不足：directional=20 < 40 → 不提案
    payload = _calib_payload({**_sub("candle_bias:看涨", 90.0, 90.0, directional=20, samples=40)})
    _insert(cal_db, "A", date(2026, 8, 1), payload)
    report = service.calibrate(window_days=60, until=date(2026, 8, 5), min_samples=40)
    st = report["short_term"]["candle_bias"]
    assert st["proposed_delta"] == 0
    assert "样本不足" in st["rationale"]

    # 无台账 → 空报告，不抛异常（独立空库）
    DatabaseManager.reset_instance()
    Config.reset_instance()
    empty_db = DatabaseManager(db_url="sqlite:///:memory:")
    report2 = WeightCalibrationService(db_manager=empty_db).calibrate(window_days=60, until=date(2026, 8, 5))
    DatabaseManager.reset_instance()
    Config.reset_instance()
    assert report2["baseline_1d"] is None
    assert report2["short_term"] == {}
    assert "暂无台账样本" in report2["weight_proposal"][0]


def test_calibrate_total_cap(cal_db):
    service = WeightCalibrationService(db_manager=cal_db)
    subs = {}
    for dim, r in (("candle_bias", 80.0), ("weekly", 80.0), ("divergence", 80.0), ("trend", 80.0)):
        subs.update(_sub(f"{dim}:看涨", r, r))
        subs.update(_sub(f"{dim}:看跌", r, r))
    _insert(cal_db, "A", date(2026, 8, 1), _calib_payload(subs))

    report = service.calibrate(window_days=60, until=date(2026, 8, 5))
    st = report["short_term"]
    # 4 个维度各 +2 → 合计封顶 +6，其余暂缓
    assert st["_summary"]["proposed_total"] == 6
    assert len(st["_summary"]["proposal"]) == 3
    assert sum("合计已达上限" in st[d]["rationale"] for d in ("trend", "weekly", "divergence", "candle_bias")) == 1


def test_calibrate_stability_flip_blocks_proposal(cal_db):
    service = WeightCalibrationService(db_manager=cal_db)
    # 上一窗口 candle_bias 命中显著低于基线（负 delta）
    prev = _calib_payload({
        **_sub("candle_bias:看涨", 30.0, 30.0),
        **_sub("candle_bias:看跌", 30.0, 30.0),
    })
    _insert(cal_db, "A", date(2026, 5, 1), prev)
    # 当前窗口显著高于基线（正 delta）
    cur = _calib_payload({
        **_sub("candle_bias:看涨", 80.0, 60.0),
        **_sub("candle_bias:看跌", 55.0, 50.0),
    })
    _insert(cal_db, "A", date(2026, 8, 1), cur)

    report = service.calibrate(window_days=60, until=date(2026, 8, 5))
    st = report["short_term"]["candle_bias"]
    assert st["proposed_delta"] == 0
    assert st["unstable"] is True
    assert "方向翻转" in st["rationale"]


def test_save_and_load_calibration_roundtrip(tmp_path, monkeypatch):
    from src.services import weight_calibration_service as wcs

    path = str(tmp_path / "weight_calibration.json")
    monkeypatch.setattr(wcs, "_default_state_file", lambda: path)

    service = WeightCalibrationService()
    report = {
        "window_days": 60,
        "until": "2026-08-05",
        "start": "2026-06-06",
        "baseline_1d": 55.0,
        "baseline_5d": 52.0,
        "short_term": {"_summary": {"proposal": {"candle_bias": 2, "weekly": 1}}},
        "medium_term": {"_summary": {"proposal": {}}},
    }
    saved = service.save_calibration(report, path)
    assert os.path.exists(saved)

    loaded = load_calibration(path)
    assert loaded["1d"] == {"candle_bias": 2, "weekly": 1}
    assert loaded["5d"] == {}

    # 缺失文件 → 空字典（KLinePredictor 无校准文件时行为不变）
    assert load_calibration(str(tmp_path / "missing.json")) == {}


def _trend_df() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    close = 100.0 * np.cumprod(1.0 + 0.002 + rng.normal(0.0, 0.008, 320))
    return pd.DataFrame({
        "timestamps": pd.date_range("2025-01-01", periods=320, freq="B"),
        "open": close * (1.0 + rng.normal(0.0, 0.002, 320)),
        "high": close * 1.008,
        "low": close * 0.992,
        "close": close,
        "volume": rng.uniform(1.0e6, 5.0e6, 320),
    })


def test_kline_predictor_applies_calibrated_weights(tmp_path, monkeypatch):
    """落地文件存在时引擎有界应用（形态/周线/MACD 维度），并透传 metrics。"""
    path = str(tmp_path / "weight_calibration.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"1d": {"candle_bias": 2, "weekly": -1}, "5d": {}}, fh)
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", path)

    pred = KLinePredictor(rr_threshold=1.5)
    assert pred.weight_adjustments == {"candle_bias": 2, "weekly": -1}

    res = pred.evaluate_signal(_trend_df())
    m = res["metrics"]
    assert m["weight_adjustments"] == {"candle_bias": 2, "weekly": -1}
    # 形态/周线分支应出现校准注记（单边趋势通常触发周线多头/形态看涨）
    detail_joined = " ".join(res["signal_detail"])
    assert ("权重校准" in detail_joined) or any(
        d.endswith("（权重校准+2）") or d.endswith("（权重校准-1）") for d in res["signal_detail"]
    )


def test_kline_predictor_without_calibration_file_unchanged(monkeypatch, tmp_path):
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", str(tmp_path / "nope.json"))
    pred = KLinePredictor(rr_threshold=1.5)
    assert pred.weight_adjustments == {}
    res = pred.evaluate_signal(_trend_df())
    assert res["metrics"]["weight_adjustments"] == {}
    assert not any("权重校准" in d for d in res["signal_detail"])


def test_maybe_auto_apply_env_off_skips(cal_db, monkeypatch, tmp_path):
    monkeypatch.delenv("WEIGHT_CALIBRATION_AUTO_APPLY", raising=False)
    path = str(tmp_path / "wc.json")
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", path)
    _insert(cal_db, "A", date.today(), _calib_payload({**_sub("candle_bias:看涨", 80.0, 60.0)}))

    service = WeightCalibrationService(db_manager=cal_db)
    assert service.maybe_auto_apply() is None
    assert not os.path.exists(path)


def test_maybe_auto_apply_env_on_writes_state_file(cal_db, monkeypatch, tmp_path):
    monkeypatch.setenv("WEIGHT_CALIBRATION_AUTO_APPLY", "1")
    path = str(tmp_path / "wc.json")
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", path)
    _insert(cal_db, "A", date.today(), _calib_payload({
        **_sub("candle_bias:看涨", 80.0, 60.0),
        **_sub("candle_bias:看跌", 55.0, 50.0),
        **_sub("weekly:up", 60.0, 55.0),
        **_sub("weekly:down", 60.0, 55.0),
    }))

    service = WeightCalibrationService(db_manager=cal_db)
    saved = service.maybe_auto_apply()
    assert saved == path
    loaded = load_calibration(path)
    assert loaded["1d"] == {"candle_bias": 2, "weekly": 1}
    assert loaded["5d"] == {}


def test_maybe_auto_apply_insufficient_samples_skips(cal_db, monkeypatch, tmp_path):
    monkeypatch.setenv("WEIGHT_CALIBRATION_AUTO_APPLY", "1")
    path = str(tmp_path / "wc.json")
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", path)
    # 方向样本 100 < 200 → 不落地
    _insert(cal_db, "A", date.today(), _calib_payload(
        {**_sub("candle_bias:看涨", 80.0, 60.0)}, directional=100, hit=55,
    ))

    service = WeightCalibrationService(db_manager=cal_db)
    assert service.maybe_auto_apply() is None
    assert not os.path.exists(path)
