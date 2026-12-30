# -*- coding: utf-8 -*-
"""风险优先链路的单测：个股基准、门禁、T+1、无未来函数、诚实指标。"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from src.quant_lab.portfolio_backtest import _limit_blocked, run_portfolio_backtest
from src.quant_lab.risk_gate import (
    PortfolioSnapshot,
    Position,
    RiskConfig,
    evaluate_entry,
    evaluate_exit,
)
from src.quant_lab.strength import composite, dimension_scores
from src.quant_lab.symbol_baselines import estimate_baseline, per_symbol_thresholds


def make_frame(code: str, *, start: str = "2024-01-02", n: int = 140,
               vol: float = 1.0, seed: int = 7) -> pd.DataFrame:
    """生成确定性的、OHLC 自洽的合成日线（不依赖网络与数据库）。"""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(start=start, periods=n)
    drift = np.linspace(0, 12.0, n)
    noise = np.cumsum(rng.normal(0.0, vol, n))
    close = 20.0 + drift + noise
    close = np.maximum(close, 2.0)
    prev = np.concatenate([[close[0]], close[:-1]])
    open_ = prev * (1.0 + rng.normal(0.0, 0.003 * vol, n))
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.006 * vol, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.006 * vol, n)))
    return pd.DataFrame({
        "date": [d.strftime("%Y-%m-%d") for d in days],
        "open": open_.round(4),
        "high": high.round(4),
        "low": low.round(4),
        "close": close.round(4),
        "volume": rng.integers(1_000_000, 5_000_000, n).astype(float),
    })


def snapshot(day: str, equity: float = 1_000_000.0, **kwargs) -> PortfolioSnapshot:
    defaults = dict(
        date=day, equity=equity, cash=equity, peak_equity=equity,
        day_start_equity=equity, week_start_equity=equity,
        positions={}, cooldown_until={}, consecutive_losses=0,
    )
    defaults.update(kwargs)
    return PortfolioSnapshot(**defaults)


def entry_kwargs(frame, code, idx, *, signal=None, strength=None, portfolio=None):
    baseline = estimate_baseline(frame, code, end_index=idx)
    thresholds = per_symbol_thresholds(baseline)
    dims = dimension_scores(frame.iloc[: idx + 1].reset_index(drop=True)).get("dimensions") or {}
    score = composite(dims)
    score["dimensions"] = dims
    return dict(
        frame=frame.iloc[: idx + 1].reset_index(drop=True),
        end_index=idx,
        baseline=baseline,
        thresholds=thresholds,
        signal=signal or {"action": "strong_buy"},
        strength=strength or score,
        portfolio=portfolio or snapshot(str(frame.iloc[idx]["date"])),
    )


class TestSymbolBaseline:
    def test_uses_only_trailing_bars(self):
        frame = make_frame("600001")
        baseline_before = estimate_baseline(frame, "600001", end_index=69)
        mutated = frame.copy()
        mutated.loc[70:, ["open", "high", "low", "close"]] *= 5.0
        baseline_after = estimate_baseline(mutated, "600001", end_index=69)
        assert baseline_before.to_dict() == baseline_after.to_dict()

    def test_thresholds_are_symbol_specific(self):
        calm = make_frame("600001", vol=0.35, seed=1)
        wild = make_frame("600002", vol=1.8, seed=2)
        calm_baseline = estimate_baseline(calm, "600001")
        wild_baseline = estimate_baseline(wild, "600002")
        calm_t = per_symbol_thresholds(calm_baseline)
        wild_t = per_symbol_thresholds(wild_baseline)
        assert wild_t.stop_pct > calm_t.stop_pct
        assert wild_t.take_profit_pct > calm_t.take_profit_pct
        assert wild_baseline.atr_pct > calm_baseline.atr_pct
        assert wild_t.to_dict() != calm_t.to_dict()

    def test_insufficient_history_rejects_instead_of_default(self):
        frame = make_frame("600003").head(10)
        baseline = estimate_baseline(frame, "600003")
        thresholds = per_symbol_thresholds(baseline)
        assert baseline.available is False
        assert thresholds.min_strength_score == 100.0
        assert not math.isfinite(thresholds.stop_pct)


class TestRiskGate:
    def test_low_score_and_chasing_are_rejected(self):
        frame = make_frame("600004", vol=0.6)
        idx = len(frame) - 1
        baseline = estimate_baseline(frame, "600004", end_index=idx)
        thresholds = per_symbol_thresholds(baseline)
        cfg = RiskConfig()
        portfolio = PortfolioSnapshot(
            date="2026-01-01", equity=cfg.initial_cash, cash=cfg.initial_cash,
            peak_equity=cfg.initial_cash, day_start_equity=cfg.initial_cash,
            week_start_equity=cfg.initial_cash, positions={}, cooldown_until={})
        kwargs = dict(
            frame=frame, end_index=idx, baseline=baseline, thresholds=thresholds,
            signal={"action": "buy", "score": 90, "confidence": 0.9},
            strength={"score": 30.0, "dimensions": {"trend": 60.0}},
            portfolio=portfolio, cfg=cfg,
        )
        decision = evaluate_entry(**kwargs)
        assert decision.approved is False
        assert any("强度" in reason for reason in decision.reasons)
        kwargs["strength"] = {"score": 95.0, "dimensions": {"trend": 80.0}}
        decision = evaluate_entry(**kwargs)
        assert decision.approved is True
        assert decision.shares > 0
        assert decision.risk_amount <= cfg.initial_cash * cfg.max_trade_risk_frac + 1.0

    def test_circuit_breakers_block_new_entries(self):
        frame = make_frame("600005", vol=0.6)
        idx = len(frame) - 1
        baseline = estimate_baseline(frame, "600005", end_index=idx)
        thresholds = per_symbol_thresholds(baseline)
        cfg = RiskConfig()
        signal = {"action": "strong_buy", "score": 95}
        strength = {"score": 95.0, "dimensions": {"trend": 80.0}}
        portfolio = PortfolioSnapshot(
            date="2026-01-01", equity=1_000_000, cash=900_000, peak_equity=1_100_000,
            day_start_equity=1_050_000, week_start_equity=1_100_000,
            positions={"A": object(), "B": object(), "C": object()},
            cooldown_until={}, consecutive_losses=0)
        decision = evaluate_entry(
            frame=frame, end_index=idx, baseline=baseline, thresholds=thresholds,
            signal=signal, strength=strength, portfolio=portfolio, cfg=cfg)
        assert decision.approved is False
        reasons = " ".join(decision.reasons)
        assert "并发持仓" in reasons and "本周回撤" in reasons

    def test_t1_and_conservative_intraday_exit(self):
        frame = make_frame("600006", vol=0.6)
        baseline = estimate_baseline(frame, "600006")
        thresholds = per_symbol_thresholds(baseline)
        position = Position(
            code="600006", shares=1000, entry_price=10.0, entry_date="2026-01-01",
            stop_price=9.5, target_price=11.0, risk_amount=500.0, initial_stop_pct=5.0)
        config = RiskConfig()
        same_day = evaluate_exit(
            position=position, bar={"high": 12.0, "low": 9.0, "close": 10.0},
            baseline=baseline, thresholds=thresholds, cfg=config)
        assert same_day.exit_now is False
        position.days_held = 1
        both_touched = evaluate_exit(
            position=position, bar={"high": 12.0, "low": 9.0, "close": 10.0},
            baseline=baseline, thresholds=thresholds, cfg=config)
        assert both_touched.exit_now is True
        assert both_touched.price == 9.5
        assert any("止损" in reason for reason in both_touched.reasons)


class TestPriceLimitExecution:
    def test_limit_filter_uses_shared_rules_and_order_direction(self, monkeypatch):
        import src.core.price_limit as price_limit

        monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)

        def bar(open_price, prev_close=100.0, *, name="", date_value="2026-01-05"):
            return pd.Series({
                "date": date_value,
                "open": open_price,
                "close": open_price,
                "prev_close": prev_close,
                "name": name,
            })

        assert _limit_blocked(bar(110.0), "buy", "600519.SH") is True
        assert _limit_blocked(bar(90.0), "buy", "600519.SH") is False
        assert _limit_blocked(bar(90.0), "sell", "600519.SH") is True
        assert _limit_blocked(bar(110.0), "sell", "600519.SH") is False
        assert _limit_blocked(bar(120.0), "buy", "300750.SZ") is True
        assert _limit_blocked(bar(112.0), "buy", "300750.SZ") is False
        assert _limit_blocked(bar(105.0, name="ST样本"), "buy", "600519.SH") is True
        assert _limit_blocked(bar(110.0), "buy", "AAPL") is False

    def test_limit_filter_forwards_trade_date_for_listing_window(self, monkeypatch):
        import src.core.price_limit as price_limit

        observed = {}

        def fake_limit_prices(code, prev_close, as_of=None, name=None):
            observed.update(code=code, prev_close=prev_close, as_of=as_of, name=name)
            return None, None  # IPO no-limit window

        monkeypatch.setattr(price_limit, "limit_prices", fake_limit_prices)
        row = pd.Series({
            "date": "2026-01-05",
            "open": 120.0,
            "close": 120.0,
            "prev_close": 100.0,
            "name": "新股",
        })

        assert _limit_blocked(row, "buy", "300750") is False
        assert observed == {
            "code": "300750",
            "prev_close": 100.0,
            "as_of": "2026-01-05",
            "name": "新股",
        }


class TestBacktestIntegrity:
    def test_no_future_function_and_latency(self):
        frame_a = make_frame("600007", vol=0.8, seed=7)
        frame_b = make_frame("600008", vol=1.1, seed=8)
        result_a = run_portfolio_backtest({"600007": frame_a, "600008": frame_b})
        mutated = frame_b.copy()
        cutoff = 400
        mutated.loc[cutoff + 3:, ["open", "high", "low", "close", "volume"]] = (
            mutated.loc[cutoff + 3:, ["open", "high", "low", "close", "volume"]] * 2.0)
        result_b = run_portfolio_backtest({"600007": frame_a, "600008": mutated})
        before_a = result_a["equity_curve"][:cutoff]
        before_b = result_b["equity_curve"][:cutoff]
        assert before_a == before_b
        assert result_a["signal_latency_days"] == 1
        assert all(order["execute_date"] == "next_open" for order in result_a["orders"])

    def test_honest_target_evaluation(self):
        frames = {"600009": make_frame("600009", vol=0.2, seed=9)}
        result = run_portfolio_backtest(frames)
        target = result["target_evaluation"]
        assert target["weekly_target_pct"] == 10.0
        assert target["drawdown_within_limit"] is True
        assert isinstance(target["weekly_target_met"], bool)
        assert result["weekly"]["count"] > 0
        assert result["risk"]["max_drawdown_pct"] >= 0.0
