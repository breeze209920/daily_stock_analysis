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
    engine_signal_from_df,
    engine_signal_snapshot,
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

    @pytest.mark.parametrize(
        "code,upper",
        [("600519", 10.0), ("300750", 20.0), ("AAPL", 30.0)],
    )
    def test_daily_limit_is_percent_scaled(self, monkeypatch, code: str, upper: float) -> None:
        """``daily_max_pct`` 必须是百分数：A 股上限不应退化成 0.1%~0.3%。

        ``resolve_price_limit_rate`` 返回比例（0.10 = ±10%），把它直接当百分数用会把
        A 股每日涨跌幅压成 ±0.1%~±0.3%（线上实测 600519 预测路径每天恒为 -0.1000%）。
        下限 3.0 来自波动率自适应兜底 ``max(ewma_vol * 300, 3.0)``，因此任何小于 3.0
        的取值都说明单位没换算。
        """
        captured: dict[str, float] = {}
        original = KLinePredictor.__dict__["_project_single_path"].__func__

        def spy(**kwargs):
            captured.setdefault("daily_max_pct", kwargs["daily_max_pct"])
            return original(**kwargs)

        monkeypatch.setattr(KLinePredictor, "_project_single_path", staticmethod(spy))
        KLinePredictor(rr_threshold=1.5).project_paths(
            _synthetic_df(), pred_len=3, apply_price_limit=True,
            stock_code=code, stock_name="测试",
        )

        assert captured["daily_max_pct"] >= 3.0
        assert captured["daily_max_pct"] <= upper

    def test_target_day_rules_are_applied_per_bar_and_scenario(self, monkeypatch) -> None:
        """IPO豁免期内只用模型护栏，恢复常规规则的目标日按板块限幅。"""
        from src.services import ohlc_forecast

        target_dates = pd.to_datetime(["2026-06-01", "2026-06-02"])
        monkeypatch.setattr(
            ohlc_forecast,
            "price_limit_pct_for",
            lambda code, name=None, as_of=None: (
                None if pd.Timestamp(as_of) == target_dates[0] else 20.0
            ),
        )
        df = _synthetic_df()
        alternating = np.where(np.arange(len(df)) % 2 == 0, 100.0, 110.0)
        df["close"] = alternating
        df["open"] = alternating
        df["high"] = alternating * 1.01
        df["low"] = alternating * 0.99

        paths = KLinePredictor(rr_threshold=1.5).project_paths(
            df,
            pred_len=2,
            apply_price_limit=True,
            stock_code="301686",
            stock_name="测试股票",
            target_dates=target_dates,
            seed=17,
        )
        assert 20.0 < paths["daily_max_pcts"][0] <= 30.0
        assert paths["daily_max_pcts"][1] == 20.0

        for key in ("base", "optimistic", "pessimistic"):
            prev_close = float(df["close"].iloc[-1])
            for idx, row in paths[key].iterrows():
                cap = paths["daily_max_pcts"][idx] / 100.0
                lower, upper = prev_close * (1.0 - cap), prev_close * (1.0 + cap)
                for column in ("open", "high", "low", "close"):
                    assert lower - 1e-6 <= float(row[column]) <= upper + 1e-6
                assert float(row["high"]) >= max(float(row["open"]), float(row["close"]))
                assert float(row["low"]) <= min(float(row["open"]), float(row["close"]))
                prev_close = float(row["close"])

        assert (paths["optimistic"]["close"] >= paths["base"]["close"]).all()
        assert (paths["base"]["close"] >= paths["pessimistic"]["close"]).all()

    def test_predicted_ohlc_respects_daily_limit_band(self) -> None:
        """开/高/低/收都必须落在当日涨跌停区间内（此前只裁收盘价）。"""
        rng = np.random.default_rng(11)
        path = KLinePredictor._project_single_path(
            last_close=100.0,
            pred_len=8,
            daily_drift=0.0,
            mr_strength=0.0,
            anchor_bias=0.0,
            noise_pct=5.0,          # 远大于 10% 上限，保证区间必然生效
            daily_max_pct=10.0,
            last_vol=1.0e6,
            rng=rng,
        )

        prev_close = 100.0
        for _, row in path.iterrows():
            upper = prev_close * 1.10
            lower = prev_close * 0.90
            for column in ("open", "high", "low", "close"):
                assert lower - 1e-6 <= float(row[column]) <= upper + 1e-6, column
            assert float(row["high"]) >= max(float(row["open"]), float(row["close"])) - 1e-9
            assert float(row["low"]) <= min(float(row["open"]), float(row["close"])) + 1e-9
            prev_close = float(row["close"])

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
    import src.services.kronos.deterministic as det
    import src.services.kronos.service as kronos_service

    monkeypatch.setattr(kronos_service, "_prepare_history_df", lambda *a, **k: (df, "mock"))
    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager.get_stock_name",
        lambda self, code, allow_realtime=True: "测试股票",
    )
    return det


class TestEngineSignalSnapshot:
    """「引擎-大模型」组合研判信号快照（供 Kronos 提示词 + 响应透传）。"""

    def test_signal_from_prepared_history(self) -> None:
        snap = engine_signal_from_df(_synthetic_df())
        assert snap is not None
        assert 0.0 <= snap["score"] <= 100.0
        assert snap["action_cn"] in ("强买", "买入", "持有", "观望", "减仓", "卖出", "强卖")

    def test_signal_from_prepared_history_short(self) -> None:
        assert engine_signal_from_df(_synthetic_df(30)) is None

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


def _patch_tier3_board_limit(
    monkeypatch: pytest.MonkeyPatch, det, *, magnitude: float
) -> None:
    """把 Tier3 的随机源与 EWMA 波动率换成确定性桩。

    ``normal()`` 固定返回 ``magnitude × scale``，配合 ``noise_pct = max(0.10*100, 0.3) = 10.0``
    可得确定性的单日原始步长 ``magnitude × 10%``，从而精确验证「裁到板块上限」。
    """

    original_helpers = det._load_service_helpers

    def patched_helpers():
        helpers = original_helpers()
        helpers["ewma_vol"] = lambda closes: 0.10
        return helpers

    class _StubRng:
        def normal(self, loc=0.0, scale=1.0):
            return magnitude * scale

        def random(self):
            return 0.5

    monkeypatch.setattr(det, "_load_service_helpers", patched_helpers)
    monkeypatch.setattr(np.random, "default_rng", lambda seed=None: _StubRng())


class TestFallbackPriceLimit:
    """Tier3 兜底的涨跌停口径：此前硬编码 ±10%，且 ``apply_price_limit`` 是死参数。"""

    @pytest.mark.parametrize(
        "code,cap_pct,magnitude",
        [("600519", 10.0, 1.2), ("300750", 20.0, 2.5), ("920748", 30.0, 3.5)],
    )
    def test_daily_change_respects_board_limit(
        self, monkeypatch: pytest.MonkeyPatch, code: str, cap_pct: float, magnitude: float
    ) -> None:
        """原始步长刻意设成略超板块上限：收盘必须被裁到该板块上限（北交所 ±30% 不被压成 ±10%）。"""
        from src.services.kronos import deterministic as det

        df = _synthetic_df()
        _monkeypatch_history(monkeypatch, df)
        _patch_tier3_board_limit(monkeypatch, det, magnitude=magnitude)

        result = det.fallback_forecast(code, lookback=120, pred_len=6, apply_price_limit=True)
        assert result["success"] is True

        prev_close = float(df["close"].iloc[-1])
        for bar in result["predicted_data"]:
            upper = prev_close * (1.0 + cap_pct / 100.0)
            lower = prev_close * (1.0 - cap_pct / 100.0)
            for column in ("open", "high", "low", "close"):
                # 价格在 base_df 里做过 round(.., 4)，可能把恰好等于上限的值多进 5e-5，
                # 故公差取 1e-3（远小于 10 个百分点的板块上限差异，不影响判别力）。
                assert lower - 1e-3 <= float(bar[column]) <= upper + 1e-3, (code, column)
            assert float(bar["high"]) >= max(float(bar["open"]), float(bar["close"])) - 1e-9
            assert float(bar["low"]) <= min(float(bar["open"]), float(bar["close"])) + 1e-9
            prev_close = float(bar["close"])

        first_change = (
            float(result["predicted_data"][0]["close"]) / float(df["close"].iloc[-1]) - 1.0
        ) * 100.0
        assert abs(first_change - cap_pct) < 1e-3  # 确实触顶，而非未被裁剪
        # 对外价格会吸附到 0.01 报价网格，边界比较保留 2 个最小变动单位容差。
        assert result["summary"]["next_day_range_low"] >= df["close"].iloc[-1] * (1.0 - cap_pct / 100.0) - 0.02
        assert result["summary"]["next_day_range_high"] <= df["close"].iloc[-1] * (1.0 + cap_pct / 100.0) + 0.02

    def test_apply_price_limit_flag_is_live(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``apply_price_limit`` 不再是死参数：关掉后退化为 30% 兜底上限。"""
        from src.services.kronos import deterministic as det

        df = _synthetic_df()
        _monkeypatch_history(monkeypatch, df)
        _patch_tier3_board_limit(monkeypatch, det, magnitude=3.5)

        last_close = float(df["close"].iloc[-1])

        def first_change(result) -> float:
            return (float(result["predicted_data"][0]["close"]) / last_close - 1.0) * 100.0

        on = det.fallback_forecast("600519", pred_len=3, apply_price_limit=True)
        off = det.fallback_forecast("600519", pred_len=3, apply_price_limit=False)

        assert abs(first_change(on) - 10.0) < 1e-3   # 主板 ±10%
        assert abs(first_change(off) - 30.0) < 1e-3  # 兜底 30%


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
        # 文案已改为用户可读口径：说明已取到几个交易日、需要几个交易日（不再出现「仅 N 条」）
        assert "至少需要 30 个交易日" in result["error"]
        assert "条" not in result["error"]


class TestFallbackForecast:
    def test_tier3_contract(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        result = det.fallback_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is True
        assert result["model_type"] == FALLBACK_MODEL_TAG
        assert result["engine_tier"] == "fallback"
        assert len(result["predicted_data"]) == 5
        assert "兜底" in result["ai_judgment"]
        assert result["as_of_date"] == result["historical_data"][-1]["date"]
        assert result["next_trading_date"] == result["predicted_data"][0]["date"]
        assert result["summary"]["next_day_close"] is not None
        assert result["generated_at"]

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
        assert result["as_of_date"] == result["historical_data"][-1]["date"]
        assert result["next_trading_date"] == result["predicted_data"][0]["date"]
        assert result["summary"]["next_day_close"] is not None

    def test_engine_failure_returns_failure_without_tier3(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """本地引擎即系统默认兜底：引擎失败不再降级到已停用的 Tier 3。"""
        det = _monkeypatch_history(monkeypatch, _synthetic_df())
        from src.core import kline_predictor as kp_mod

        monkeypatch.setattr(
            kp_mod.KLinePredictor, "project_paths",
            lambda self, *a, **k: (_ for _ in ()).throw(RuntimeError("engine boom")),
        )
        result = det.deterministic_forecast("600519", lookback=120, pred_len=5)
        assert result["success"] is False
        assert result.get("engine_tier") != "fallback"
        assert "engine boom" in result["error"]

    def test_both_fail_returns_engine_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        det = _monkeypatch_history(monkeypatch, None)
        result = det.deterministic_forecast("600519")
        assert result["success"] is False
        assert "无法获取" in result["error"]
