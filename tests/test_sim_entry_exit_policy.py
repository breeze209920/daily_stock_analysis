# -*- coding: utf-8 -*-
"""模拟交易的买入时机与多维卖出策略测试。"""

from __future__ import annotations

import pandas as pd

from api.v1.endpoints.sim import _upsert_auto_config
from api.v1.schemas.sim import SimAutoConfigRequest
from src.sim_trading import auto_trader as auto_trader_module
from src.sim_trading import universe as universe_module
from src.sim_trading.accounts import SimAccountService
from src.sim_trading.auto_trader import SimAutoTrader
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


def test_prediction_bands_are_mutually_exclusive() -> None:
    """预测档位必须互斥（按现价在预测区间内的相对位置划档）。

    旧实现用「现价 <= 低×1.08」与「现价 >= 高×0.90」两个独立 if；次日预测振幅
    通常 2%~6%，于是几乎总能同时命中，同一现价既拿「靠近预测低位 +6/+10」又吃
    「距预测高位较近 -5/-12」。本用例用窄区间（高/低 = 1.03，旧实现下必然重叠）
    逐点钉死「一把阶梯、最多一个档位命中」，并覆盖高位两档（-5 带与硬拦截带）。
    """
    from src.sim_trading.entry_timing import prediction_band_adjustment

    low, high = 10.00, 10.30  # span 0.30
    cases = [
        (9.90, 10.0, "贴近预测低位"),     # pos 0.00（低于预测低位，夹到 0）
        (10.03, 10.0, "贴近预测低位"),    # pos 0.10
        (10.09, 6.0, "靠近预测低位"),     # pos 0.30
        (10.12, 0.0, None),               # pos 0.40 → 中段
        (10.15, 0.0, None),               # pos 0.50 → 中段（旧实现此处同时命中 +6 与 -5）
        (10.20, -5.0, "距预测高位较近"),  # pos 0.67 → 落在 -5 带（0.60~0.75）
        (10.22, -5.0, "距预测高位较近"),  # pos 0.73 → 仍在 -5 带
        (10.24, -12.0, "已接近预测高位"),  # pos 0.80 → 越过 0.75 硬拦截线
        (10.28, -12.0, "已接近预测高位"),  # pos 0.93
        (10.40, -12.0, "已接近预测高位"),  # 高于预测高位 → pos 夹到 1
    ]
    # 注：档位边界不做「恰好等于阈值」的断言 —— 0.18/0.30 这类计算在 IEEE754 下会得到
    # 0.5999999999999999，钉死边界值会让用例变成浮点脆弱测试；边界语义（>=）看实现即可。
    for current, delta, keyword in cases:
        got_delta, reasons, blockers = prediction_band_adjustment(current, low, high)
        assert got_delta == delta, (current, got_delta)
        # 命中档位数 = max(理由, 拦截)：-12 档会把这同一条说明同时写进理由与拦截，
        # 所以按 max 而不是 sum 计；旧实现下这里会是 2（一条加分 + 一条扣分）。
        assert max(len(reasons), len(blockers)) <= 1, (current, reasons, blockers)
        if keyword is None:
            assert not reasons and not blockers, (current, reasons, blockers)
        else:
            assert any(keyword in item for item in reasons + blockers), (current, reasons, blockers)
        if delta == -12.0:
            assert blockers, (current, blockers)


def test_entry_timing_scores_prediction_once() -> None:
    """引擎次日预测（pred_low/pred_high）在开仓评分里只能计一次。

    回归背景：``rank_candidate_timing`` 内部已含同一套 pred 加扣分，而
    ``evaluate_entry_timing`` 先调它起分、之后又自己计了一遍，导致同一预测信号
    净权重 2×（开仓门禁比候选排序更严，实测 603979 曾被多出的那一次扣分从
    92 压到 80 并拦下）。修正方式是起分前剥离 pred 字段。
    这里用「开仓分增量 == 选股分增量」把口径钉死：若再退回重复计入，本用例会
    读到 -24.0 ≠ -12.0 而变红。
    """
    from src.sim_trading.entry_timing import rank_candidate_timing

    # _frame() 末根收盘 = 11.58，作为 current；预测区间 11.00~11.60（span 0.60）
    # → pos = 0.58/0.60 = 0.967 >= 0.90 → 「已接近预测高位」-12 并进拦截。
    row = {"close": 11.58, "next_day_probability_pct": 62.0, "risk_reward_ratio": 1.6}
    row_pred = {**row, "pred_low": 11.00, "pred_high": 11.60}

    rank_delta = round(
        rank_candidate_timing(row_pred)["entry_score"] - rank_candidate_timing(row)["entry_score"], 1)
    assert rank_delta == -12.0

    entry_base = evaluate_entry_timing(frame=_frame(), candidate=row)
    entry_pred = evaluate_entry_timing(frame=_frame(), candidate=row_pred)
    assert round(entry_pred["entry_score"] - entry_base["entry_score"], 1) == rank_delta

    # 去重不能顺手丢掉「不宜追高」的硬拦截语义
    assert any("已接近预测高位" in item for item in entry_pred["blockers"])


def test_entry_timing_blocks_new_positions_in_panic_or_downtrend() -> None:
    candidate = {
        "next_day_probability_pct": 72.0,
        "risk_reward_ratio": 1.8,
        "trend_score": 70.0,
        "strict_opportunity": True,
        "change_pct": 1.2,
    }
    base = {
        "frame": _frame(),
        "candidate": candidate,
        "day_gain_pct": 0.8,
        "percentile": 0.22,
    }

    allowed = evaluate_entry_timing(**base)
    panic = evaluate_entry_timing(
        **base,
        market_context={
            "sentiment": {"level": "panic", "block": True},
            "regime": {"regime": "range", "score": -3.5},
        },
    )
    downtrend = evaluate_entry_timing(
        **base,
        market_context={
            "sentiment": {"level": "neutral", "block": False},
            "regime": {"regime": "trend_down", "score": -42.0},
        },
    )

    assert allowed["passed"] is True
    assert panic["passed"] is False
    assert panic["market_gate"]["allowed"] is False
    assert any("恐慌" in item for item in panic["blockers"])
    assert downtrend["passed"] is False
    assert any("下行趋势" in item for item in downtrend["blockers"])


def test_auto_trader_passes_market_context_to_entry_timing(monkeypatch) -> None:
    captured = {}

    monkeypatch.setattr(auto_trader_module, "fetch_daily_frame", lambda *_a, **_k: _frame())
    monkeypatch.setattr(auto_trader_module, "fetch_quote", lambda *_a, **_k: None)
    monkeypatch.setattr(
        auto_trader_module,
        "evaluate_signal",
        lambda **_kwargs: {"action": "buy", "reason": "test", "indicators": {}},
    )

    def fake_entry_timing(**kwargs):
        captured.update(kwargs)
        return {
            "passed": False,
            "entry_score": 50.0,
            "blockers": ["市场情绪恐慌普跌，禁止新开仓"],
            "reasons": [],
            "low_buy_price": None,
            "high_buy_price": None,
        }

    monkeypatch.setattr(auto_trader_module, "evaluate_entry_timing", fake_entry_timing)
    market_context = {"sentiment": {"level": "panic", "block": True}}
    plan = SimAutoTrader.__new__(SimAutoTrader)._plan_strategy(
        strategy={
            "id": 1,
            "strategy_type": "momentum_follow",
            "symbols": ["600519"],
            "params": {"entry_timing_enabled": 1},
            "max_position_pct": 0.2,
            "stop_loss_pct": 0.08,
            "take_profit_pct": 0.2,
        },
        symbols=["600519"],
        equity={"equity": 100_000.0},
        positions={},
        frames_cache={},
        quotes_cache={},
        symbol_meta={},
        market_context=market_context,
    )

    assert captured["market_context"] == market_context
    assert plan[0]["side"] == "hold"
    assert "恐慌" in plan[0]["reason"]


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


def _candidate_row(code: str, name: str = "测试股", probability: float = 70.0, **overrides) -> dict:
    row = {
        "code": code,
        "name": name,
        "close": 10.0,
        "volume": 1_000_000,
        "amount_yi": 20.0,
        "data_quality_status": "pass",
        "next_day_probability_pct": probability,
        "risk_reward_ratio": 1.6,
        "trend_score": 68.0,
        "strict_opportunity": True,
        "change_pct": 1.1,
        "amplitude_pct": 3.0,
        "turnover_rate": 4.0,
        "expected_upside_pct": 2.5,
        "expected_downside_pct": 1.2,
    }
    row.update(overrides)
    return row


def _patch_universe(monkeypatch, rows, exclude=None) -> None:
    """固定快照与预测、复位进程内缓存，把 universe 选股与网络/环境变量隔离。"""
    if exclude is None:
        monkeypatch.delenv(universe_module.EXCLUDE_SYMBOLS_ENV, raising=False)
    else:
        monkeypatch.setenv(universe_module.EXCLUDE_SYMBOLS_ENV, exclude)
    universe_module._excluded_symbols.cache_clear()
    monkeypatch.setattr(universe_module, "load_snapshot", lambda: {"universe": rows})
    monkeypatch.setattr(
        universe_module, "_next_day_prediction_for_candidate", lambda code: None
    )
    universe_module._CANDIDATES_CACHE.clear()


def test_exclude_symbols_empty_does_not_drop_candidates(monkeypatch) -> None:
    """清单为空（未配置）时不得误伤任何候选。"""
    rows = [_candidate_row("600519"), _candidate_row("605258")]
    _patch_universe(monkeypatch, rows)

    picked = universe_module._build_candidates(limit=10)

    assert {item["code"] for item in picked} == {"600519", "605258"}


def test_exclude_symbols_hit_is_hard_filtered(monkeypatch) -> None:
    """命中的标的必须从结果中消失，且不是「仅仅排到后面」（limit 足够大也不出现）。"""
    rows = [
        _candidate_row("600519", probability=90.0),
        _candidate_row("605258", probability=95.0),  # 综合分最高，若只降权仍会入选
    ]
    _patch_universe(monkeypatch, rows, exclude="605258")

    picked = universe_module._build_candidates(limit=10)
    codes = [item["code"] for item in picked]

    assert "605258" not in codes
    assert "600519" in codes


def test_exclude_symbols_normalization_variants(monkeypatch) -> None:
    """前缀写法 / 空格 / 中文逗号 / 重复项均归一为同一 key 并去重。"""
    monkeypatch.setenv(
        universe_module.EXCLUDE_SYMBOLS_ENV, " 605258 ,SH605258，sh.605258, 605258 "
    )
    universe_module._excluded_symbols.cache_clear()
    try:
        assert universe_module._excluded_symbols() == frozenset({"605258"})
        assert universe_module._is_excluded_symbol("605258") is True
        assert universe_module._is_excluded_symbol("sh.605258") is True
        assert universe_module._is_excluded_symbol("600519") is False
    finally:
        universe_module._excluded_symbols.cache_clear()


def test_exclude_symbols_unknown_code_keeps_others(monkeypatch) -> None:
    """清单里是不存在的代码时，不影响其它候选。"""
    rows = [_candidate_row("600519"), _candidate_row("605258")]
    _patch_universe(monkeypatch, rows, exclude="999999")

    picked = universe_module._build_candidates(limit=10)

    assert {item["code"] for item in picked} == {"600519", "605258"}


def test_select_candidates_paths_apply_exclusion(monkeypatch) -> None:
    """同步选股与只读缓存两条入口都不得绕开排除清单。"""
    rows = [
        _candidate_row("600519", probability=90.0),
        _candidate_row("605258", probability=95.0),
    ]
    _patch_universe(monkeypatch, rows, exclude="605258")
    try:
        picked = [item["code"] for item in universe_module.select_candidates(limit=10)]
        assert "605258" not in picked
        assert "600519" in picked

        cached = [item["code"] for item in universe_module.select_candidates_cached(limit=10)]
        assert "605258" not in cached
        assert "600519" in cached
    finally:
        universe_module._CANDIDATES_CACHE.clear()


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
    assert momentum["defaults"]["trailing_take_profit_drawdown_pct"] == 0.025
    assert momentum["defaults"]["max_position_pct"] == 1.0
    assert momentum["defaults"]["ma_period"] == 10
