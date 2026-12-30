# -*- coding: utf-8 -*-
"""Three-session barrier model: no-lookahead and validation contract."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import src.services.quant.local_ml_engine as lme
from src.quant_lab.data import load_bars
from src.services.quant.local_ml_engine import (
    LocalMLEngine,
    model_fingerprint,
    training_labels,
    validate_bars,
)


def _frame(n=120, seed=11):
    rng = np.random.default_rng(seed)
    close = 10 + np.cumsum(rng.normal(0.02, 0.2, n))
    high = close + rng.uniform(0.01, 0.2, n)
    low = close - rng.uniform(0.01, 0.2, n)
    return pd.DataFrame({
        "date": pd.date_range("2025-01-01", periods=n, freq="B").astype(str),
        "open": close, "high": high, "low": low, "close": close,
        "volume": rng.integers(1000, 9000, n),
    })


def test_labels_require_complete_forward_window():
    frame = _frame()
    labels = training_labels(frame)
    assert labels.iloc[-3:].isna().all()
    assert bool(labels.iloc[:-3].notna().all())
    expected = frame.high.iloc[3:6].max() > frame.close.iloc[3] * 1.02
    assert bool(labels.iloc[3]) == bool(expected)


def test_validation_rejects_bad_inputs():
    validate_bars(_frame())
    bad_date = _frame()
    bad_date.loc[3, "date"] = bad_date.loc[2, "date"]
    with pytest.raises(ValueError, match="timestamps"):
        validate_bars(bad_date)
    bad_high = _frame()
    bad_high.loc[3, "high"] = bad_high.loc[3, "close"] - 1
    with pytest.raises(ValueError, match="price range"):
        validate_bars(bad_high)


def test_model_fingerprint_is_data_and_version_scoped(monkeypatch):
    frame = _frame()
    digest = model_fingerprint(frame)
    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 0.1
    assert model_fingerprint(changed) != digest
    monkeypatch.setattr(lme, "MODEL_VERSION", "barrier-v99")
    assert model_fingerprint(frame) != digest


def test_trained_model_rejects_mismatched_frame():
    engine = LocalMLEngine()
    frame = _frame(180)
    assert engine.train_on_history(frame)
    prob, details = engine.predict_future_trend(frame)
    assert 0 <= prob <= 100
    assert details["model_version"] == lme.MODEL_VERSION
    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 0.1
    prob, details = engine.predict_future_trend(changed)
    assert prob == 50.0
    assert details["error"] == "Model/data mismatch"


def test_real_bars_train_and_predict():
    frame = load_bars("data/quant_lab/bars/600519.csv").iloc[:220]
    engine = LocalMLEngine()
    assert engine.train_on_history(frame)
    prob, details = engine.predict_future_trend(frame)
    assert 0 <= prob <= 100
    assert "error" not in details
