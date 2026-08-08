# -*- coding: utf-8 -*-
"""Unit tests for deterministic fallback (Tier2 engine / Tier3 fallback)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.kline_predictor import KLinePredictor, _seed_for
from src.services.kronos.deterministic import (
    DETERMINISTIC_MODEL_TAG,
    FALLBACK_MODEL_TAG,
    deterministic_forecast,
    engine_forecast,
    engine_signal_snapshot,
    fallback_forecast,
)


def _synthetic_df(n: int = 120) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    close = 100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.015, n))
    return pd.DataFrame(
        {
            "timestamps": pd.date_range("2026-01-01", periods=n, freq="B"),
            "open": close * (1.0 + rng.normal(0.0, 0.003, n)),
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1.0e6, 5.0e6, n),
        }
    )


class TestSeedFor:
    def test_stable_per_code(self) -> None:
        assert _seed_for("600519") == _seed_for("600519")
        assert _seed_for("600519") != _seed_for("000858")

    def test_empty_code(self) -> None:
        assert isinstance(_seed_for(""), int)


class TestProjectPaths:
    def test_three_paths_invariants(self) -> None:
        df = _synthetic_df()
        paths = KLinePredictor(rr_threshold=1.5).project_paths(
            df, pred_len=5, apply_price_limit=True,
            stock_code="600519", stock_name="贵州茅台",
        )
        for key in ("base", "optimistic", "pessimistic"):
            path = paths[key]
            assert len(path) == 5
            assert (path["high"] >= path[["open", "close"]].max(axis=1) - 1e-9).all()
            assert (path["low"] <= path[["open", "close"]].min(axis=1) + 1e-9).all()
            assert (path["close"] > 0).all()
        assert paths["signal"]["action"] in (
            "strong_buy", "buy", "hold", "watch", "reduce", "sell", "strong_sell",
        )

    def test_price_limit_applied(self) -> None:
        df = _synthetic_df()
        paths = KLinePredictor(rr_threshold=1.5).project_paths(
            df, pred_len=20, apply_price_limit=True,
            stock_code="600519", stock_name="贵州茅台",
        )
        last_close = float(df["close"].iloc[-1])
        chg = paths["base"]["close"].pct_change().fillna(
            paths["base"]["close"].iloc[0] / last_close - 1.0
        )
        assert (chg.abs() <= 0.10 + 1e-9).all()

    def test_reproducible(self) -> None:
        df = _synthetic_df()
        predictor = KLinePredictor(rr_threshold=1.5)
        p1 = predictor.project_paths(df, pred_len=5, apply_price_limit=False,
                                     stock_code="600519", stock_name="贵州茅台")
        p2 = predictor.project_paths(df, pred_len=5, apply_price_limit=False,
                                     stock_code="600519", stock_name="贵州茅台")
        pd.testing.assert_frame_equal(p1["base"], p2["base"])

    def test_signal_v3_symmetric_fields(self) -> None:
        df = _synthetic_df()
        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(df)
        assert 0.0 <= signal["score"] <= 100.0
        assert 0.0 <= signal["confidence"] <= 100.0
        assert signal["bias"] in ("看多", "看空", "中性")
        assert isinstance(signal["support_levels"], list)
        assert isinstance(signal["resistance_levels"], list)
        assert isinstance(signal["signal_detail"], list)


def _monkeypatch_history(monkeypatch: pytest.MonkeyPatch, df: pd.DataFrame):
    import src.services.kronos.service as kronos_service
    import src.services.kronos.deterministic as det

    monkeypatch.setattr(kronos_service, "_prepare_history_df", lambda *a, **k: (df, "mock"))
    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager.get_stock_name",
        lambda self, code, allow_realtime=True: "测试股票",
    )
    return det


class TestEngineSignalSnapshot:
    """「引擎-大模型」组合研判信号快照（供 Kronos 提示词 + 响应透传）。"""

    def test_snapshot_contract(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from data_provider.base import DataFetcherManager

        monkeypatch.setattr(
            DataFetcherManager, "get_daily_data",
            lambda self, code, days=120: (_synthetic_df(), "mock"),
        )
        snap = engine_signal_snapshot("600519")
        assert snap is not None
        assert 0.0 <= snap["score"] <= 100.0
        assert snap["action"] in (
            "strong_buy", "buy", "hold", "watch", "reduce", "sell", "strong_sell",
        )
        assert snap["action_cn"] in ("强买", "买入", "持有", "观望", "减仓", "卖出", "强卖")
        assert snap["bias"] in ("看多", "看空", "中性")
        assert 0 <= snap["climax_flags"] <= 4
        assert isinstance(snap["climax_detail"], str)
        assert isinstance(snap["weekly_trend"], str)
        assert 0.0 <= snap["confidence"] <= 100.0

    def test_snapshot_none_on_short_history(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from data_provider.base import DataFetcherManager

        monkeypatch.setattr(
            DataFetcherManager, "get_daily_data",
            lambda self, code, days=120: (_synthetic_df(30), "mock"),
        )
        assert engine_signal_snapshot("600519") is None

    def test_snapshot_none_on_fetch_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from data_provider.base import DataFetcherManager

        def _boom(self, code, days=120):  # pragma: no cover - 仅抛异常
            raise RuntimeError("fetch boom")

        monkeypatch.setattr(DataFetcherManager, "get_daily_data", _boom)
        assert engine_signal_snapshot("600519") is None


class TestEngineForecast:
    def test_tier2_contract(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        result = det.engine_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is True
        assert result["model_type"] == DETERMINISTIC_MODEL_TAG
        assert result["engine_tier"] == "engine"
        assert "requirements-ml" in result["degraded_reason"]
        assert len(result["predicted_data"]) == 5
        assert result["summary"]["reliable_horizon"] >= 1
        assert result["quality"] is not None
        assert "引擎 v3.0" in result["ai_judgment"]
        bar = result["predicted_data"][0]
        # 置信边界：乐观/悲观路径包裹基准
        assert bar["upper_bound"] >= bar["lower_bound"]
        assert bar["upper_bound_95"] >= bar["upper_bound"]

    def test_no_history_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, None)
        result = det.engine_forecast("600519")
        assert result["success"] is False
        assert "无法获取" in result["error"]

    def test_too_short_history(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df(10))
        result = det.engine_forecast("600519")
        assert result["success"] is False
        assert "数据不足" in result["error"]


class TestFallbackForecast:
    def test_tier3_contract(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        result = det.fallback_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is True
        assert result["model_type"] == FALLBACK_MODEL_TAG
        assert result["engine_tier"] == "fallback"
        assert len(result["predicted_data"]) == 5
        assert "兜底" in result["ai_judgment"]

    def test_tier3_too_short(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df(10))
        result = det.fallback_forecast("600519")
        assert result["success"] is False


class TestDeterministicForecast:
    def test_prefers_engine_when_available(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        result = det.deterministic_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is True
        assert result["engine_tier"] == "engine"

    def test_falls_back_to_tier3_when_engine_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        # 引擎路径抛异常（如 project_paths 失败）→ 自动落到 Tier 3
        from src.core import kline_predictor as kp_mod

        monkeypatch.setattr(
            kp_mod.KLinePredictor, "project_paths",
            lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("engine boom")),
        )
        result = det.deterministic_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is True
        assert result["engine_tier"] == "fallback"
        assert result["model_type"] == FALLBACK_MODEL_TAG

    def test_both_fail_returns_engine_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, None)
        result = det.deterministic_forecast("600519")
        assert result["success"] is False
        assert "无法获取" in result["error"]
