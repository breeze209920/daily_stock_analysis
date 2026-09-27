# -*- coding: utf-8 -*-
"""模拟交易的买入时机与多维卖出策略测试。"""

from __future__ import annotations

import pandas as pd

from api.v1.endpoints.sim import _upsert_auto_config
from api.v1.schemas.sim import SimAutoConfigRequest
from src.sim_trading.accounts import SimAccountService
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.entry_timing import evaluate_entry_timing
from src.sim_trading.exit_policy import evaluate_exit_decision
from src.sim_trading.strategies import catalog_payload
from src.sim_trading.universe import select_candidates


def _frame() -> pd.DataFrame:
    close = [10.0 + index * 0.02 for index in range(80)]
    return pd.DataFrame(
        {
            "date": pd.bdate_range("2025-01-02", periods=len(close)),
            "open": [value * 0.995 for value in close],
            "high": [value * 1.01 for value in close],
            "low": [value * 0.99 for value in close],
            "close": close,
            "volume": [1_000_000.0] * len(close),
        }
    )


def test_entry_timing_prefers_pullback_and_blocks_chasing() -> None:
    candidate = {
        "next_day_probability_pct": 72.0,
        "risk_reward_ratio": 1.8,
        "trend_score": 70.0,
        "strict_opportunity": True,
        "change_pct": 1.2,
    }

    pullback = evaluate_entry_timing(
        frame=_frame(),
        params={"entry_min_score": 55, "entry_max_day_gain_pct": 4, "entry_max_percentile": 0.65},
        candidate=candidate,
        day_gain_pct=0.8,
        percentile=0.22,
    )
    assert pullback["passed"] is True
    assert pullback["entry_score"] >= 55
    assert pullback["low_buy_price"] is not None

    chasing_gain = evaluate_entry_timing(
        frame=_frame(),
        params={"entry_min_score": 55, "entry_max_day_gain_pct": 4, "entry_max_percentile": 0.65},
        candidate=candidate,
        day_gain_pct=6.5,
        percentile=0.25,
    )
    assert chasing_gain["passed"] is False
    assert any("当日涨幅" in item for item in chasing_gain["blockers"])

    chasing_intraday = evaluate_entry_timing(
        frame=_frame(),
        params={"entry_min_score": 55, "entry_max_day_gain_pct": 4, "entry_max_percentile": 0.65},
        candidate=candidate,
        day_gain_pct=1.0,
        percentile=0.92,
    )
    assert chasing_intraday["passed"] is False
    assert any("日内分位" in item for item in chasing_intraday["blockers"])


def test_exit_policy_supports_stop_fixed_profit_and_trailing_profit() -> None:
    frame = _frame()
    frame.loc[frame.index[-1], "high"] = 112.0

    stop = evaluate_exit_decision(
        frame=frame,
        avg_cost=100.0,
        current_price=91.5,
        stop_loss_pct=0.08,
        take_profit_pct=0.20,
        params={},
    )
    assert stop["triggered"] is True
    assert stop["condition"] == "stop_loss"

    take_profit = evaluate_exit_decision(
        frame=frame,
        avg_cost=100.0,
        current_price=121.0,
        stop_loss_pct=0.08,
        take_profit_pct=0.20,
        params={},
    )
    assert take_profit["triggered"] is True
    assert take_profit["condition"] == "take_profit"

    trailing = evaluate_exit_decision(
        frame=frame,
        avg_cost=100.0,
        current_price=105.5,
        stop_loss_pct=0.08,
        take_profit_pct=0.20,
        params={
            "trailing_take_profit_enabled": True,
            "trailing_take_profit_trigger_pct": 0.05,
            "trailing_take_profit_drawdown_pct": 0.04,
            "trailing_take_profit_lookback": 20,
        },
    )
    assert trailing["triggered"] is True
    assert trailing["condition"] == "trailing_take_profit"


def test_candidate_payload_exposes_entry_timing(monkeypatch) -> None:
    monkeypatch.setattr(
        "src.sim_trading.universe.load_snapshot",
        lambda: {
            "universe": [
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "close": 100.0,
                    "volume": 1_000_000,
                    "amount_yi": 20.0,
                    "data_quality_status": "pass",
                    "next_day_probability_pct": 70.0,
                    "risk_reward_ratio": 1.6,
                    "trend_score": 68.0,
                    "strict_opportunity": True,
                    "change_pct": 1.1,
                    "amplitude_pct": 3.0,
                    "turnover_rate": 4.0,
                    "expected_upside_pct": 2.5,
                    "expected_downside_pct": 1.2,
                }
            ]
        },
    )

    rows = select_candidates(limit=1)

    assert len(rows) == 1
    assert rows[0]["entry_score"] >= 55
    assert rows[0]["entry_label"]
    assert rows[0]["entry_reasons"]
    live_timing = evaluate_entry_timing(
        frame=_frame(),
        candidate=rows[0],
        day_gain_pct=0.5,
        percentile=0.2,
    )
    assert live_timing["passed"] is True


def test_auto_config_persists_entry_and_exit_policy(tmp_path, monkeypatch) -> None:
    SimTradingDatabase.reset_instance()
    try:
        database = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'sim-policy.db'}")
        account = SimAccountService(database).ensure_account(user_id=21)
        monkeypatch.setattr(
            "src.sim_trading.strategies.get_sim_database",
            lambda: database,
        )

        strategy = _upsert_auto_config(
            int(account["id"]),
            21,
            SimAutoConfigRequest(
                strategy_type="momentum_follow",
                symbols=[],
                max_total_position_pct=0.75,
                entry_timing_enabled=True,
                entry_min_score=62,
                entry_max_day_gain_pct=3.5,
                entry_max_percentile=0.6,
                trailing_take_profit_enabled=True,
                trailing_take_profit_trigger_pct=0.06,
                trailing_take_profit_drawdown_pct=0.03,
            ),
        )

        assert strategy is not None
        params = strategy["params"]
        assert params["max_total_position_pct"] == 0.75
        assert params["entry_timing_enabled"] is True
        assert params["entry_min_score"] == 62.0
        assert params["entry_max_day_gain_pct"] == 3.5
        assert params["entry_max_percentile"] == 0.6
        assert params["trailing_take_profit_enabled"] is True
        assert params["trailing_take_profit_trigger_pct"] == 0.06
        assert params["trailing_take_profit_drawdown_pct"] == 0.03
    finally:
        SimTradingDatabase.reset_instance()


def test_strategy_catalog_exposes_shared_execution_defaults() -> None:
    momentum = next(item for item in catalog_payload() if item["type"] == "momentum_follow")

    assert momentum["defaults"]["entry_min_score"] == 55.0
    assert momentum["defaults"]["entry_timing_enabled"] == 1
    assert momentum["defaults"]["trailing_take_profit_drawdown_pct"] == 0.04
    assert momentum["defaults"]["max_position_pct"] == 1.0
    assert momentum["defaults"]["ma_period"] == 10
