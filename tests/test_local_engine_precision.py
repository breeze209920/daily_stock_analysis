# -*- coding: utf-8 -*-
"""local_engine/v4.0_quant 精度修复的回归测试。

覆盖本轮四类口径缺陷：
1. 支撑/压力位必须按现价上下侧分类（旧实现两侧完全相同）；
2. SuperTrend 必须有最终带的 ratcheting（旧实现只比原始带，方向会反复翻转）；
3. 均线斜率跨度应为 2 根、DPO 应前移 n/2+1 根；
4. 预测验证：休市日仍需补齐历史待验证（否则长假闭环永久停摆）。
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from src.core.factors.trend_factors import TrendFactorProvider
from src.core.kline_predictor import KLinePredictor


def _ohlc(closes, *, high_pad=0.01, low_pad=0.01, volume=10000.0, with_date=True):
    """由收盘价序列造出最小可用的 OHLCV DataFrame。"""
    closes = np.asarray(closes, dtype=float)
    n = len(closes)
    highs = closes * (1 + high_pad)
    lows = closes * (1 - low_pad)
    data = {
        "open": (highs + lows) / 2.0,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": np.full(n, volume),
    }
    if with_date:
        data["date"] = pd.date_range("2025-01-01", periods=n, freq="B")
    return pd.DataFrame(data)


# ----------------------------------------------------------------------
# 1. 支撑 / 压力位口径
# ----------------------------------------------------------------------
class TestSupportResistanceCaliber:
    @staticmethod
    def _eval(closes):
        df = _ohlc(closes)
        return KLinePredictor().evaluate_signal(df), float(closes[-1])

    def test_levels_never_shared_between_sides(self):
        """同一价位不能同时出现在支撑与压力两侧（旧实现恒等，实测 5/5 只股票相同）。"""
        closes = list(np.linspace(60.0, 40.0, 80))  # 单边下行：现价低于 MA20
        result, _ = self._eval(closes)

        supports = result["support_levels"]
        resistances = result["resistance_levels"]
        assert set(supports).isdisjoint(set(resistances))

    def test_levels_are_on_correct_side_of_close(self):
        """支撑必须不高于现价，压力必须高于现价。"""
        for closes in (
            list(np.linspace(60.0, 40.0, 80)),
            list(np.linspace(40.0, 60.0, 80)),
        ):
            result, close = self._eval(closes)
            assert all(level <= close for level in result["support_levels"])
            assert all(level > close for level in result["resistance_levels"])

    def test_levels_sorted_nearest_first(self):
        """支撑降序（由近及远）、压力升序，使 [0] 即最近一档。"""
        closes = list(np.linspace(40.0, 60.0, 80))
        result, _ = self._eval(closes)
        supports = result["support_levels"]
        resistances = result["resistance_levels"]
        assert supports == sorted(supports, reverse=True)
        assert resistances == sorted(resistances)

    def test_downtrend_close_below_ma20_is_resistance_not_support(self):
        """现价跌破 MA20 时，MA20 只能算压力——旧实现会同时算作支撑。"""
        closes = list(np.linspace(60.0, 40.0, 80))
        df = _ohlc(closes)
        result = KLinePredictor().evaluate_signal(df)
        ma20 = round(float(df["close"].rolling(20).mean().iloc[-1]), 2)
        assert ma20 not in result["support_levels"]


# ----------------------------------------------------------------------
# 2. SuperTrend 标准口径
# ----------------------------------------------------------------------
class TestSuperTrendCaliber:
    @staticmethod
    def _run(closes):
        closes = np.asarray(closes, dtype=float)
        high = pd.Series(closes * 1.01)
        low = pd.Series(closes * 0.99)
        close = pd.Series(closes)
        return TrendFactorProvider._compute_supertrend(high, low, close, period=10, multiplier=3.0)

    def test_uptrend_is_bullish(self):
        direction, _line = self._run(np.linspace(50.0, 80.0, 80))
        assert direction == "bullish"

    def test_downtrend_is_bearish(self):
        direction, _line = self._run(np.linspace(80.0, 50.0, 80))
        assert direction == "bearish"

    def test_tracking_line_has_ratcheting_memory(self):
        """上行段的跟踪线应随最终下轨抬升，而不是退化成原始的 HL2 - k*ATR。"""
        closes = np.linspace(50.0, 80.0, 80)
        direction, line = self._run(closes)
        assert direction == "bullish"

        from src.utils.indicators import atr

        high = pd.Series(closes * 1.01)
        low = pd.Series(closes * 0.99)
        close = pd.Series(closes)
        raw_lower = float(((high + low) / 2.0 - 3.0 * atr(high, low, close, 10)).iloc[-1])
        # 有 ratcheting 的最终下轨不会低于当根原始下轨（只抬不降）
        assert line >= raw_lower - 1e-9

    def test_no_whipsaw_on_pullback_then_recovery(self):
        """回落再收复不应把方向来回翻转（旧实现无趋势记忆，会反复翻转）。"""
        up = np.linspace(50.0, 70.0, 40)
        pullback = np.linspace(70.0, 66.0, 10)
        recover = np.linspace(66.0, 78.0, 30)
        direction, _line = self._run(np.concatenate([up, pullback, recover]))
        assert direction == "bullish"


# ----------------------------------------------------------------------
# 3. 斜率 / DPO 口径
# ----------------------------------------------------------------------
class TestSlopeAndDpoCaliber:
    def test_ma_slope_uses_two_bar_span(self):
        """斜率 = (MA[-1] - MA[-3]) / 2（旧实现除以 3，系统性低估 1/3）。"""
        closes = np.linspace(40.0, 60.0, 80)
        df = _ohlc(closes)
        factors = TrendFactorProvider().compute(df)

        ma5 = df["close"].rolling(5).mean()
        expected = round(float((ma5.iloc[-1] - ma5.iloc[-3]) / 2.0), 4)
        assert factors["slope5"] == pytest.approx(expected, abs=1e-6)
        # 单边上涨必须有正的斜率
        assert factors["slope5"] > 0

    def test_dpo_shifts_by_half_window_plus_one(self):
        """DPO = Close[-1] - SMA20[-12]（旧实现取 [-11]，差一根）。"""
        closes = np.linspace(40.0, 60.0, 80)
        df = _ohlc(closes)
        factors = TrendFactorProvider().compute(df)

        ma20 = df["close"].rolling(20).mean()
        expected = round(float(df["close"].iloc[-1] - ma20.shift(11).iloc[-1]), 3)
        assert factors["dpo"] == pytest.approx(expected, abs=1e-6)


# ----------------------------------------------------------------------
# 4. 预测验证闭环：休市日补齐
# ----------------------------------------------------------------------
class TestPredictionVerificationScheduling:
    def _service(self, monkeypatch, pending: int):
        """构造不落库的服务实例；should_run_now 只依赖 _count_pending / _has_records_for_date。"""
        from src.services import prediction_verification_service as pvs

        service = pvs.PredictionVerificationService.__new__(pvs.PredictionVerificationService)
        monkeypatch.setattr(service, "_count_pending", lambda: pending)
        monkeypatch.setattr(service, "_has_records_for_date", lambda _d: False)
        return service

    def test_holiday_with_backlog_runs_backfill(self, monkeypatch):
        """休市日 + 有积压 → 允许补齐（长假不再整段停摆）。"""
        import src.core.trading_calendar as cal

        monkeypatch.setattr(cal, "is_market_open", lambda *_a, **_k: False)
        service = self._service(monkeypatch, pending=22)

        ok, reason = service.should_run_now(now=datetime(2026, 10, 6, 11, 0))
        assert (ok, reason) == (True, "backfill_holiday")

    def test_holiday_without_backlog_stays_idle(self, monkeypatch):
        import src.core.trading_calendar as cal

        monkeypatch.setattr(cal, "is_market_open", lambda *_a, **_k: False)
        service = self._service(monkeypatch, pending=0)

        ok, reason = service.should_run_now(now=datetime(2026, 10, 6, 11, 0))
        assert (ok, reason) == (False, "not_trading_day")

    def test_trading_day_outside_window_is_skipped(self, monkeypatch):
        import src.core.trading_calendar as cal

        monkeypatch.setattr(cal, "is_market_open", lambda *_a, **_k: True)
        service = self._service(monkeypatch, pending=5)

        ok, reason = service.should_run_now(now=datetime(2026, 10, 8, 10, 0))
        assert (ok, reason) == (False, "outside_window")

    def test_disabled_switch_wins(self, monkeypatch):
        monkeypatch.setenv("PRED_VERIFY_ENABLED", "false")
        service = self._service(monkeypatch, pending=22)
        ok, reason = service.should_run_now(now=datetime(2026, 10, 8, 16, 0))
        assert (ok, reason) == (False, "disabled")


# ----------------------------------------------------------------------
# 5. 震荡基准：跑赢同期全市场中位数
# ----------------------------------------------------------------------
def _row(direction: str, close: float = 10.0, stop_loss: float | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        short_direction=direction,
        medium_direction=direction,
        close=close,
        stop_loss=stop_loss,
    )


class TestOscillationBenchmark:
    """震荡命中口径由「|收益|<=1%」的绝对口径换成「跑赢同期全市场中位数」。"""

    @staticmethod
    def _service(series):
        from src.services import prediction_verification_service as pvs

        svc = pvs.PredictionVerificationService.__new__(pvs.PredictionVerificationService)
        svc._median_series = list(series)
        return svc

    def test_cum_return_compounds_daily_medians(self):
        svc = self._service([(date(2026, 9, 29), 1.0), (date(2026, 9, 30), 2.0)])
        got = svc._market_median_cum_return(date(2026, 9, 28), 2)
        assert got == pytest.approx(1.01 * 1.02 - 1.0, abs=1e-9)

    def test_window_not_fully_covered_returns_none(self):
        svc = self._service([(date(2026, 9, 29), 1.0)])
        assert svc._market_median_cum_return(date(2026, 9, 28), 2) is None

    def test_benchmark_dates_must_align_exactly(self):
        """基准必须按同一批日期取值，缺一天即回退（不允许用错位日期凑基准）。"""
        svc = self._service([(date(2026, 9, 29), 1.0)])
        assert svc._market_median_cum_return_for_dates([date(2026, 9, 29)]) == pytest.approx(0.01, abs=1e-9)
        assert svc._market_median_cum_return_for_dates([date(2026, 10, 6)]) is None

    def test_oscillation_hits_only_when_beating_median(self):
        from src.services.prediction_verification_service import PredictionVerificationService as S

        row = _row("震荡")
        # 同期中位数 +2%：个股 +3% 跑赢 → 命中；+1% 未跑赢 → 不命中（旧口径会误判为命中）
        assert S._is_hit(row, 3, {"fwd_return": 0.03, "mae": 0.0}, 0.02) is True
        assert S._is_hit(row, 3, {"fwd_return": 0.01, "mae": 0.0}, 0.02) is False
        # 全市场大跌 -3%，个股 -1% 仍跑赢 → 命中
        assert S._is_hit(row, 3, {"fwd_return": -0.01, "mae": -0.02}, -0.03) is True

    def test_oscillation_falls_back_to_absolute_band_without_benchmark(self):
        from src.services.prediction_verification_service import PredictionVerificationService as S

        row = _row("震荡")
        assert S._is_hit(row, 3, {"fwd_return": 0.005, "mae": 0.0}, None) is True
        assert S._is_hit(row, 3, {"fwd_return": 0.03, "mae": 0.0}, None) is False

    def test_directional_rules_unaffected_by_benchmark(self):
        """基准只作用于震荡；看多/看空仍按摩擦成本与止损熔断判定。"""
        from src.services.prediction_verification_service import PredictionVerificationService as S

        assert S._is_hit(_row("看多"), 3, {"fwd_return": 0.01, "mae": 0.0}, 0.02) is True
        assert S._is_hit(_row("看多"), 3, {"fwd_return": 0.01, "mae": -0.2}, 0.02) is False
        assert S._is_hit(_row("看空"), 3, {"fwd_return": -0.01, "mae": 0.0}, 0.02) is True


# ----------------------------------------------------------------------
# 6. 实测胜率：进程级 TTL 映射（性能修复）
# ----------------------------------------------------------------------
class _StubSession:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, *_a, **_k):
        return type("_R", (), {"all": lambda _self: self._rows})()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class _StubDb:
    def __init__(self, rows):
        self._rows = rows

    def get_session(self):
        return _StubSession(self._rows)


class TestHitRateMap:
    """命中率改为「一次全表查询 + 进程级 TTL 映射」，取代逐标的建服务 + 单标的查库。"""

    def test_process_map_queried_once_within_ttl(self, monkeypatch):
        from src.core import kline_predictor as kp

        calls = {"n": 0}

        class _FakeService:
            def get_hit_rate_map(self, horizon=3, window_days=30, min_samples=5):
                calls["n"] += 1
                return {"600519": 0.5}

        monkeypatch.setattr(kp, "_hit_rate_map", {})
        monkeypatch.setattr(kp, "_hit_rate_loaded_at", 0.0)
        monkeypatch.setattr(kp, "_get_hit_rate_service", lambda: _FakeService())

        assert kp._recent_hit_rate("600519") == 0.5
        assert kp._recent_hit_rate("000001") is None   # 无样本 → None
        assert calls["n"] == 1, "TTL 内不允许重复查库"

    def test_load_failure_degrades_to_none(self, monkeypatch):
        from src.core import kline_predictor as kp

        class _Boom:
            def get_hit_rate_map(self, **_kw):
                raise RuntimeError("db down")

        monkeypatch.setattr(kp, "_hit_rate_map", {})
        monkeypatch.setattr(kp, "_hit_rate_loaded_at", 0.0)
        monkeypatch.setattr(kp, "_get_hit_rate_service", lambda: _Boom())

        # 读库失败不能影响引擎，退化为「无实测胜率」
        assert kp._recent_hit_rate("600519") is None

    def test_hit_rate_map_groups_by_code_and_drops_small_samples(self):
        import json as _json

        from src.services.prediction_verification_service import PredictionVerificationService as S

        rows = [
            ("600519", _json.dumps({"3": {"outcome": "hit" if i < 4 else "miss"}}))
            for i in range(5)
        ]
        rows += [("000001", _json.dumps({"3": {"outcome": "hit"}})) for _ in range(4)]

        svc = S.__new__(S)
        svc.db = _StubDb(rows)

        result = svc.get_hit_rate_map(horizon=3, window_days=60)
        assert result == {"600519": 0.8}, "样本不足的标的应被剔除，达标者按 hit/total 计算"

    def test_hit_rate_map_ignores_unsettled_horizons(self):
        import json as _json

        from src.services.prediction_verification_service import PredictionVerificationService as S

        rows = [("600519", _json.dumps({"1": {"outcome": "hit"}})) for _ in range(9)]

        svc = S.__new__(S)
        svc.db = _StubDb(rows)

        # 只统计目标 horizon（默认 3 日）；仅有 1 日结算是无样本
        assert svc.get_hit_rate_map(horizon=3, window_days=60) == {}


# ----------------------------------------------------------------------
# 7. 方向区分度：缺失维度剔除 + 权重重归一化
# ----------------------------------------------------------------------
_EMPTY_NEWS = {"news_count": 0, "news_impact": 0.0}


def _legacy_weighted(tech_score, news, value, weights):
    """修复前的加权和（缺失维度当 0 分继续参与加权），用于验证「判定零变更」。"""
    from src.services.market_review_service import _news_norm, _tech_norm, _value_norm

    return (
        weights["tech"] * _tech_norm(tech_score)
        + weights["news"] * _news_norm(news)
        + weights["value"] * _value_norm(value)
    )


class TestDirectionDiscrimination:
    """资讯源未接入（news_count 恒为 0）时，0.35 权重曾是「死权重」。"""

    def test_missing_news_no_longer_squashes_score(self):
        from src.services.market_review_service import SHORT_TERM_WEIGHTS, _fuse_score

        score = _fuse_score(82.0, _EMPTY_NEWS, None, SHORT_TERM_WEIGHTS)
        # 技术面归一化 (82-50)/50 = 0.64；旧口径被 0.5 权重压到 0.32
        assert score == pytest.approx(0.64, abs=1e-9), "缺失维度剔除后应按剩余权重归一化"

    def test_all_dimensions_present_keeps_legacy_scale(self):
        from src.services.market_review_service import SHORT_TERM_WEIGHTS, _fuse_score

        news = {"news_count": 3, "news_impact": 20.0}
        value = {"rating": "high", "score": 70.0}
        legacy = round(_legacy_weighted(82.0, news, value, SHORT_TERM_WEIGHTS), 3)
        assert _fuse_score(82.0, news, value, SHORT_TERM_WEIGHTS) == pytest.approx(legacy, abs=1e-9)

    def test_value_block_without_data_is_dropped(self):
        from src.services.market_review_service import SHORT_TERM_WEIGHTS, _fuse_evidence

        weighted, basis = _fuse_evidence(60.0, _EMPTY_NEWS, {"rating": None, "score": None}, SHORT_TERM_WEIGHTS)
        assert basis == pytest.approx(0.50), "无论讯、无价值数据时权重基数只剩技术面"

    def test_direction_labels_are_byte_for_byte_unchanged(self):
        """阈值 0.08 定义在校准口径上，重归一化不得改变任何一条方向判定。"""
        from src.services.market_review_service import (
            DIRECTION_THRESHOLD,
            MEDIUM_TERM_WEIGHTS,
            SHORT_TERM_WEIGHTS,
            _direction_label,
            _fuse_evidence,
        )

        news_variants = (_EMPTY_NEWS, None, {"news_count": 2, "news_impact": -30.0})
        value_variants = (None, {"rating": "low", "score": 30.0}, {"rating": "high", "score": 75.0})

        checked = 0
        for weights in (SHORT_TERM_WEIGHTS, MEDIUM_TERM_WEIGHTS):
            for tech in range(20, 81):
                for news in news_variants:
                    for value in value_variants:
                        legacy = round(_legacy_weighted(tech, news, value, weights), 3)
                        expected = "看多" if legacy >= DIRECTION_THRESHOLD else (
                            "看空" if legacy <= -DIRECTION_THRESHOLD else "震荡"
                        )
                        weighted, _basis = _fuse_evidence(tech, news, value, weights)
                        assert _direction_label(weighted) == expected, (tech, news, value)
                        checked += 1
        assert checked > 500, "覆盖网格过小"

    def test_score_buckets_rank_hit_rate_by_score(self):
        from src.services.prediction_verification_service import PredictionVerificationService as S

        from src.services import prediction_verification_service as pvs

        buckets = pvs.SCORE_BUCKETS
        assert [b[0] for b in buckets] == ["≤-0.15", "-0.15~-0.05", "-0.05~0.05", "0.05~0.15", ">0.15"]

        import json as _json

        def _rec(score, fwd):
            # verify_horizons 在库中是 JSON 字符串（_pool_metrics 走 safe_json_loads 解析）
            return SimpleNamespace(
                short_score=score,
                medium_score=score,
                short_direction="看多",
                medium_direction="看多",
                verify_horizons=_json.dumps({
                    "3": {
                        "fwd_return": fwd,
                        "mae": min(0.0, fwd),
                        "hit": fwd > 0,
                        "outcome": "hit" if fwd > 0 else "miss",
                    }
                }),
            )

        rows = [_rec(0.20, 0.03), _rec(0.20, 0.04), _rec(-0.20, -0.03), _rec(0.0, 0.01)]
        svc = S.__new__(S)
        result = svc._pool_metrics_by_score_bucket(rows, 3)

        assert result[">0.15"]["samples"] == 2
        assert result["≤-0.15"]["samples"] == 1
        assert result["-0.05~0.05"]["samples"] == 1
        assert result["0.05~0.15"]["samples"] == 0


# ----------------------------------------------------------------------
# 6. 热路径 numpy 化的数值 parity
# ----------------------------------------------------------------------
class TestNumpyHotPathParity:
    """热路径改 numpy 只允许改「怎么算」，不允许改「算出什么」。

    这里把旧 pandas 表达式原样留在测试里当参照实现，逐点比对：
    - canonical 指标（macd / wilder_rsi / atr）与 ``ewm(adjust=False)`` 链；
    - ``KLinePredictor._compute_weekly`` 与 ``resample("W-FRI").agg(...)``。
    容差取 1e-12（相对），比任何语义漂移小 10 个数量级以上。
    """

    @staticmethod
    def _frames():
        rng = np.random.default_rng(20261006)
        n = 240
        closes = 50.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.017, size=n)))
        highs = closes * (1 + np.abs(rng.normal(0, 0.008, size=n)))
        lows = closes * (1 - np.abs(rng.normal(0, 0.008, size=n)))
        idx = pd.date_range("2024-01-01", periods=n, freq="B")
        plain = pd.DataFrame(
            {
                "open": (highs + lows) / 2,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": rng.integers(10_000, 80_000, n).astype(float),
            },
            index=idx,
        )
        holed = plain.copy()
        holed.iloc[[7, 8, 40, 41, 42, 150], holed.columns.get_loc("close")] = np.nan
        holed.iloc[[20, 21], holed.columns.get_loc("high")] = np.nan
        # 60/61 两行 high+low+close 全 NaN → TR 三项全 NaN，专门覆盖 ewm 的 NaN 分支
        for col in ("high", "low", "close"):
            holed.iloc[[60, 61], holed.columns.get_loc(col)] = np.nan
        return {"plain": plain, "holed": holed}

    def test_macd_matches_pandas_ewm(self):
        from src.utils.indicators import macd

        for frame_name, df in self._frames().items():
            c = df["close"]
            for fast, slow, signal in ((10, 20, 7), (12, 26, 9), (5, 13, 4)):
                exp_dif = c.ewm(span=fast, adjust=False).mean() - c.ewm(span=slow, adjust=False).mean()
                exp_dea = exp_dif.ewm(span=signal, adjust=False).mean()
                exp_hist = (exp_dif - exp_dea) * 2
                dif, dea, hist = macd(c, fast=fast, slow=slow, signal=signal)
                tag = (frame_name, fast, slow, signal)
                pd.testing.assert_series_equal(dif, exp_dif, rtol=1e-12, atol=1e-12, check_names=False, obj=tag)
                pd.testing.assert_series_equal(dea, exp_dea, rtol=1e-12, atol=1e-12, check_names=False, obj=tag)
                pd.testing.assert_series_equal(hist, exp_hist, rtol=1e-12, atol=1e-12, check_names=False, obj=tag)

    def test_wilder_rsi_matches_pandas_ewm(self):
        from src.utils.indicators import wilder_rsi

        for frame_name, df in self._frames().items():
            c = df["close"]
            for period in (6, 12, 24):
                delta = c.diff()
                gain = delta.where(delta > 0, 0)
                loss = -delta.where(delta < 0, 0)
                avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
                avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
                exp = (100 - (100 / (1 + avg_gain / avg_loss))).fillna(50)
                got = wilder_rsi(c, period)
                pd.testing.assert_series_equal(
                    got, exp, rtol=1e-12, atol=1e-12, check_names=False, obj=(frame_name, period)
                )

    def test_atr_matches_pandas_ewm(self):
        from src.utils.indicators import atr

        for frame_name, df in self._frames().items():
            prev_close = df["close"].shift(1)
            tr = pd.concat(
                [
                    df["high"] - df["low"],
                    (df["high"] - prev_close).abs(),
                    (df["low"] - prev_close).abs(),
                ],
                axis=1,
            ).max(axis=1)
            exp = tr.ewm(alpha=1.0 / 14, adjust=False).mean()
            got = atr(df["high"], df["low"], df["close"], 14)
            pd.testing.assert_series_equal(
                got, exp, rtol=1e-12, atol=1e-12, check_names=False, obj=frame_name
            )

    def test_compute_indicators_hot_columns_match_pandas(self):
        """_compute_indicators 的 4 处 numpy 化列（ma20_slope / KDJ / vol_ratio / vol_ma5）
        必须与改动前的 pandas 表达式逐位一致（含 ramp-up 段与 min_periods=1 语义）。"""
        from src.core.kline_predictor import KLinePredictor
        from src.utils.indicators import atr

        kp = KLinePredictor()
        rng = np.random.default_rng(31337)
        for n in (30, 120, 240):
            closes = 40.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.017, size=n)))
            highs = closes * (1 + np.abs(rng.normal(0, 0.008, size=n)))
            lows = closes * (1 - np.abs(rng.normal(0, 0.008, size=n)))
            df = pd.DataFrame(
                {
                    "date": pd.bdate_range("2024-01-01", periods=n),
                    "open": (highs + lows) / 2,
                    "high": highs,
                    "low": lows,
                    "close": closes,
                    "volume": rng.integers(10_000, 80_000, n).astype(float),
                }
            )
            out = kp._compute_indicators(df)
            close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]
            ma20 = close.rolling(20).mean()

            pd.testing.assert_series_equal(
                out["ma20_slope"], ma20.diff(3), rtol=1e-12, atol=1e-12, check_names=False, obj=("slope", n)
            )

            low_min = low.rolling(window=9, min_periods=1).min()
            high_max = high.rolling(window=9, min_periods=1).max()
            rsv = np.where((high_max - low_min) == 0, 0, 100 * (close - low_min) / (high_max - low_min))
            rsv_s = pd.Series(rsv, index=close.index)
            exp_k = rsv_s.ewm(com=2, adjust=False).mean()
            exp_d = exp_k.ewm(com=2, adjust=False).mean()
            for col, exp in (("kdj_k", exp_k), ("kdj_d", exp_d), ("kdj_j", 3 * exp_k - 2 * exp_d)):
                pd.testing.assert_series_equal(
                    out[col], exp, rtol=1e-12, atol=1e-12, check_names=False, obj=(col, n)
                )

            vol_ma5 = vol.rolling(5).mean()
            pd.testing.assert_series_equal(
                out["vol_ma5"], vol_ma5, rtol=1e-12, atol=1e-12, check_names=False, obj=("vol_ma5", n)
            )
            # 旧实现：vol.shift(1).rolling(5).mean() —— 与新实现 vol_ma5.shift(1) 必须等值
            exp_ratio = np.where(
                vol.shift(1).rolling(5).mean() == 0, 1.0, vol / vol.shift(1).rolling(5).mean()
            )
            assert np.allclose(
                out["vol_ratio"].to_numpy(dtype=float), exp_ratio, rtol=1e-12, atol=1e-12, equal_nan=True
            ), ("vol_ratio", n)

            # ATR / MACD 也一并覆盖（canonical 指标已换成 numpy 递推）
            pd.testing.assert_series_equal(
                out["atr14"], atr(high, low, close, 14), rtol=1e-12, atol=1e-12, check_names=False, obj=("atr14", n)
            )

    @staticmethod
    def _factor_frame(n: int = 120, seed: int = 99) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        closes = 30.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.018, size=n)))
        highs = closes * (1 + np.abs(rng.normal(0, 0.009, size=n)))
        lows = closes * (1 - np.abs(rng.normal(0, 0.009, size=n)))
        return pd.DataFrame(
            {
                "date": pd.bdate_range("2024-01-01", periods=n),
                "open": (highs + lows) / 2,
                "high": highs,
                "low": lows,
                "close": closes,
                "volume": rng.integers(10_000, 80_000, n).astype(float),
            }
        )

    def test_volume_price_obv_and_mfi_match_pandas(self):
        """OBV 的 diff/fillna/sign/cumsum 与 MFI 的正负资金流掩码，都必须与旧 pandas 写法等值。"""
        from src.core.factors.volume_price_factors import VolumePriceFactorProvider

        df = self._factor_frame()
        out = VolumePriceFactorProvider().compute(df)
        close = df["close"].astype(float)
        high = df["high"].astype(float)
        low = df["low"].astype(float)
        volume = df["volume"].astype(float)

        obv_ref = (np.sign(close.diff().fillna(0)) * volume).cumsum()
        # numpy 版 rolling 与 pandas 的 roll_* 相差 ≤4 ULP，故用 1e-12 相对容差
        assert out["obv"] == pytest.approx(float(obv_ref.iloc[-1]), rel=1e-12, abs=1e-6)
        assert out["obv_ma10"] == pytest.approx(
            float(obv_ref.rolling(10).mean().iloc[-1]), rel=1e-12, abs=1e-6
        )

        typical_price = (high + low + close) / 3.0
        raw = typical_price * volume
        diff = typical_price.diff()
        pos = pd.Series(0.0, index=typical_price.index)
        neg = pd.Series(0.0, index=typical_price.index)
        pos[diff > 0] = raw[diff > 0]
        neg[diff < 0] = raw[diff < 0]
        pos_sum = pos.rolling(14).sum().iloc[-1]
        neg_sum = neg.rolling(14).sum().iloc[-1]
        if neg_sum <= 0:
            exp_mfi = 100.0 if pos_sum > 0 else 50.0
        else:
            exp_mfi = 100.0 - (100.0 / (1.0 + pos_sum / neg_sum))
        assert out["mfi"] == round(float(np.clip(exp_mfi, 0.0, 100.0)), 1)

    def test_trend_dpo_reuses_ma20(self):
        """DPO 复用已有的 ma20 后，取值必须与旧实现 close.rolling(20).mean().shift(11) 一致。"""
        from src.core.factors.trend_factors import TrendFactorProvider

        df = self._factor_frame(n=160)
        out = TrendFactorProvider().compute(df)
        close = df["close"].astype(float)
        c_val = float(close.iloc[-1])
        shifted = close.rolling(20).mean().shift(11)
        assert out["dpo"] == round(float(c_val - shifted.iloc[-1]), 3)

    def test_compute_weekly_matches_pandas_resample(self):
        """numpy W-FRI 分箱必须与 resample("W-FRI").agg(...) 的周线逐周一致。"""
        kp = KLinePredictor()
        rng = np.random.default_rng(7)
        n = 300
        closes = 30.0 * np.exp(np.cumsum(rng.normal(0.0003, 0.02, size=n)))
        highs = closes * (1 + np.abs(rng.normal(0, 0.01, size=n)))
        lows = closes * (1 - np.abs(rng.normal(0, 0.01, size=n)))

        # 起点分别落在周一/周二/周四/周五，覆盖 W-FRI 的周界归属
        for start in ("2024-01-05", "2024-01-08", "2024-01-09", "2024-01-11"):
            for ts_col in ("date", "timestamps"):
                dates = pd.bdate_range(start, periods=n)
                df = pd.DataFrame(
                    {
                        ts_col: dates,
                        "open": (highs + lows) / 2,
                        "high": highs,
                        "low": lows,
                        "close": closes,
                        "volume": rng.integers(10_000, 80_000, n).astype(float),
                    }
                )
                ref = (
                    df.set_index(ts_col)
                    .resample("W-FRI")
                    .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
                    .dropna(subset=["close"])
                )
                got = kp._compute_weekly(df)
                tag = (start, ts_col)
                assert got is not None, tag
                assert got["weeks"] == len(ref), tag
                # _compute_weekly 的输出字段都经过 round(...,4)，比对时对齐同一口径
                assert got["close"] == round(float(ref["close"].iloc[-1]), 4), tag

                ma12 = ref["close"].rolling(12).mean()
                if not pd.isna(ma12.iloc[-1]):
                    assert got["ma12"] == round(float(ma12.iloc[-1]), 4), tag
                    slope_ref = float(ma12.iloc[-1] - ma12.iloc[-4]) if len(ma12) >= 4 and not pd.isna(ma12.iloc[-4]) else None
                    if slope_ref is None:
                        assert "trend" in got, tag
                    else:
                        close_v, ma12_v = float(ref["close"].iloc[-1]), float(ma12.iloc[-1])
                        expected_trend = (
                            "up" if close_v > ma12_v and slope_ref > 0
                            else "down" if close_v < ma12_v and slope_ref < 0
                            else "flat"
                        )
                        assert got["trend"] == expected_trend, tag

                if len(ref) >= 30:
                    rc = ref["close"]
                    rdif = rc.ewm(span=10, adjust=False).mean() - rc.ewm(span=20, adjust=False).mean()
                    rdea = rdif.ewm(span=7, adjust=False).mean()
                    rhist = (rdif - rdea) * 2
                    assert got["macd_dif"] == round(float(rdif.iloc[-1]), 4), tag
                    assert got["macd_dea"] == round(float(rdea.iloc[-1]), 4), tag
                    assert got["macd_hist"] == round(float(rhist.iloc[-1]), 4), tag
