# -*- coding: utf-8 -*-
"""short_term_engine 纯函数单测：量价背离 / 波动率归一 / 滑窗异常 / 蒙特卡洛 / 凯利 / 护栏。"""
import math

import numpy as np
import pandas as pd

from src.stock_platform.short_term_engine import (
    drawdown_guard,
    kelly_fraction,
    ladder_entries,
    monte_carlo_rr,
    rolling_outliers,
    volatility_normalized,
    volume_price_divergence,
)


def _frame(n=80, *, close=None, volume=None, seed=7):
    rng = np.random.default_rng(seed)
    close = close if close is not None else 10 + np.cumsum(rng.normal(0, 0.1, n))
    volume = volume if volume is not None else rng.integers(1000, 5000, n).astype(float)
    return pd.DataFrame({
        "date": [f"2026-01-{i+1:02d}" for i in range(n)],
        "open": close - 0.05,
        "high": close + 0.15,
        "low": close - 0.15,
        "close": close,
        "volume": volume,
    })


class TestVolumePriceDivergence:
    def test_bearish_divergence(self):
        close = np.linspace(10, 12, 30)
        volume = np.full(30, 1000.0)
        volume[-1] = 400.0  # 价格新高但量能萎缩
        r = volume_price_divergence(_frame(30, close=close, volume=volume), window=20)
        assert r["available"] and r["type"] == "bearish" and r["strength"] > 0

    def test_data_short(self):
        r = volume_price_divergence(_frame(5), window=20)
        assert not r["available"] and r["type"] == "none"


class TestVolatilityNormalized:
    def test_high_vol_regime(self):
        rng = np.random.default_rng(3)
        base = 10 + np.cumsum(rng.normal(0, 0.02, 80))  # 基准有正常波动
        frame = _frame(80, close=base)
        # 末 3 根人为放大振幅（TR 由 high-low 决定）
        frame.loc[77:, "high"] = base[77:] + 1.5
        frame.loc[77:, "low"] = base[77:] - 1.5
        r = volatility_normalized(frame, atr_window=14, baseline_window=60)
        assert r["available"]
        assert r["atr_z"] > 1.5 and r["regime"] == "high"

    def test_insufficient(self):
        r = volatility_normalized(_frame(5))
        assert not r["available"]


class TestRollingOutliers:
    def test_detects_spike(self):
        close = np.full(60, 10.0)
        close[30] = 30.0  # 脏 K 线
        r = rolling_outliers(_frame(60, close=close), window=20, n_sigmas=3.5)
        assert r["available"] and 30 in r["outlier_indices"]
        assert r["outlier_count"] >= 1
        assert len(r["clean_frame"]) == 60 - r["outlier_count"]

    def test_clean_data_no_outlier(self):
        r = rolling_outliers(_frame(60), window=20)
        assert r["available"] and r["outlier_count"] == 0


class TestMonteCarloRR:
    def test_feasible_setup(self):
        r = monte_carlo_rr(entry=10, stop=9.5, target=11.5, win_rate=0.65, paths=1000, seed=1)
        assert r["feasible"] is True
        assert r["nominal_rr"] == 3.0
        assert 0.55 <= r["sim_win_rate"] <= 0.75
        assert r["profit_factor"] > 1.0

    def test_bad_setup_infeasible(self):
        r = monte_carlo_rr(entry=10, stop=9.5, target=10.4, win_rate=0.4, paths=1000, seed=2)
        assert r["feasible"] is False
        assert r["nominal_rr"] < 3.0

    def test_determinism(self):
        a = monte_carlo_rr(entry=10, stop=9.5, target=11.5, win_rate=0.65, seed=99)
        b = monte_carlo_rr(entry=10, stop=9.5, target=11.5, win_rate=0.65, seed=99)
        assert a == b

    def test_zero_risk_rejected(self):
        r = monte_carlo_rr(entry=10, stop=10, target=11, win_rate=0.6)
        assert r["feasible"] is False


class TestKellyPosition:
    def test_quarter_kelly(self):
        r = kelly_fraction(win_rate=0.6, payoff_ratio=3.0, fraction=0.25, cap=0.25)
        raw = 0.6 - 0.4 / 3.0
        assert math.isclose(r["raw_kelly"], raw, abs_tol=1e-4)
        assert math.isclose(r["fractional_kelly"], min(raw * 0.25, 0.25), abs_tol=1e-4)
        assert r["allowed"]

    def test_no_edge_rejected(self):
        r = kelly_fraction(win_rate=0.3, payoff_ratio=1.0)
        assert not r["allowed"] and r["fractional_kelly"] == 0.0

    def test_cap_applied(self):
        r = kelly_fraction(win_rate=0.9, payoff_ratio=10.0, cap=0.2)
        assert r["fractional_kelly"] <= 0.2 + 1e-9


class TestLadderEntries:
    def test_split_lots(self):
        lots = ladder_entries(1000, (0.4, 0.3, 0.3))
        assert sum(lots) == 1000
        assert all(x % 100 == 0 for x in lots)

    def test_empty(self):
        assert ladder_entries(0, (0.5, 0.5)) == []

    def test_non_lot_total_normalized_no_silent_loss(self):
        # 非整手输入向下取整到手，合计必须等于规范化后的手数，不静默丢失余量
        for total, expected in [(50, 0), (150, 100), (250, 200), (1234, 1200)]:
            lots = ladder_entries(total, (0.4, 0.3, 0.3))
            assert sum(lots) == expected, (total, lots)
            assert all(x % 100 == 0 and x >= 0 for x in lots)


class TestDrawdownGuard:
    def test_pass(self):
        r = drawdown_guard(equity=100, peak_equity=110, day_start_equity=102)
        assert r["allowed"] and r["per_trade_cap"] == 2.0

    def test_daily_limit_breach(self):
        r = drawdown_guard(equity=94, peak_equity=110, day_start_equity=100, daily_limit=0.05)
        assert not r["allowed"]
        assert any("当日回撤" in x for x in r["reasons"])

    def test_consecutive_loss_breaker(self):
        r = drawdown_guard(equity=100, peak_equity=110, day_start_equity=100, consecutive_losses=3)
        assert not r["allowed"] and any("熔断" in x for x in r["reasons"])

    def test_negative_equity_cap_non_negative(self):
        r = drawdown_guard(equity=-5, peak_equity=110, day_start_equity=100)
        assert not r["allowed"]
        assert r["per_trade_cap"] >= 0.0, "负权益时单笔额度不得为负"
