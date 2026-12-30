# -*- coding: utf-8 -*-
"""LocalMLEngine 内容寻址记忆化 + 单帧特征缓存测试（离线）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.services.quant import local_ml_engine as lme


def _frame(n: int = 90, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 10.0 + np.cumsum(rng.normal(0.02, 0.25, n))
    close = np.maximum(close, 1.0)
    high = close + rng.uniform(0.05, 0.4, n)
    low = close - rng.uniform(0.05, 0.4, n)
    open_ = close + rng.normal(0.0, 0.1, n)
    volume = rng.uniform(1e5, 5e5, n)
    frame = pd.DataFrame({
        "date": pd.date_range("2025-01-01", periods=n, freq="B").astype(str),
        "open": open_, "high": high, "low": low, "close": close, "volume": volume,
    })
    for period in (5, 10, 20):
        frame[f"MA{period}"] = frame["close"].rolling(period).mean()
    frame["MACD_hist"] = frame["close"].ewm(span=12, adjust=False).mean() - \
        frame["close"].ewm(span=26, adjust=False).mean()
    frame["RSI14"] = 50.0
    return frame


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(lme, "PREDICT_CACHE_DIR", tmp_path / "predict_cache")
    monkeypatch.setattr(lme, "_PREDICT_CACHE", {})
    yield


def test_content_hash_changes_with_data_and_is_stable() -> None:
    frame = _frame()
    first = lme.frame_content_hash(frame)
    assert first and first == lme.frame_content_hash(frame.copy())
    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 0.01
    assert lme.frame_content_hash(changed) != first
    assert lme.frame_content_hash(pd.DataFrame()) == ""


def test_second_call_hits_memory_cache_without_retraining(monkeypatch) -> None:
    frame = _frame()
    calls = {"train": 0}
    original = lme.LocalMLEngine.train_on_history

    def counting_train(self, df):
        calls["train"] += 1
        return original(self, df)

    monkeypatch.setattr(lme.LocalMLEngine, "train_on_history", counting_train)
    first = lme.train_and_predict_cached("600519", frame)
    second = lme.train_and_predict_cached("600519", frame)
    assert first is not None and second is not None
    assert calls["train"] == 1
    assert first[0] == second[0]
    assert first[1] == second[1]


def test_disk_cache_survives_memory_reset_and_matches_retrain(monkeypatch) -> None:
    frame = _frame()
    fresh = lme.train_and_predict_cached("000001", frame)
    assert fresh is not None
    # 清空内存缓存后应命中磁盘缓存，不再训练
    lme._PREDICT_CACHE.clear()
    calls = {"train": 0}
    original = lme.LocalMLEngine.train_on_history

    def counting_train(self, df):
        calls["train"] += 1
        return original(self, df)

    monkeypatch.setattr(lme.LocalMLEngine, "train_on_history", counting_train)
    cached = lme.train_and_predict_cached("000001", frame)
    assert cached is not None and calls["train"] == 0
    assert cached[0] == fresh[0]
    assert cached[1] == fresh[1]


def test_changed_data_invalidates_cache(monkeypatch) -> None:
    frame = _frame()
    lme.train_and_predict_cached("300750", frame)
    changed = frame.copy()
    changed.loc[changed.index[-1], "close"] += 0.5
    changed.loc[changed.index[-1], "high"] = max(changed.loc[changed.index[-1], "high"],
                                                 changed.loc[changed.index[-1], "close"] + 0.1)
    calls = {"train": 0}
    original = lme.LocalMLEngine.train_on_history

    def counting_train(self, df):
        calls["train"] += 1
        return original(self, df)

    monkeypatch.setattr(lme.LocalMLEngine, "train_on_history", counting_train)
    lme.train_and_predict_cached("300750", changed)
    assert calls["train"] == 1


def test_engine_reuses_features_between_train_and_predict() -> None:
    frame = _frame()
    engine = lme.LocalMLEngine()
    calls = {"extract": 0}
    original = engine._extract_features

    def counting_extract(df):
        calls["extract"] += 1
        return original(df)

    engine._extract_features = counting_extract  # type: ignore[method-assign]
    assert engine.train_on_history(frame) is True
    engine.predict_future_trend(frame)
    assert calls["extract"] == 1
