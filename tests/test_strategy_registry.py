# -*- coding: utf-8 -*-
"""统一策略契约与注册表回归测试。"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from src.core.factors.registry import FactorRegistry
from src.core.strategy.registry import (
    StrategyRegistry,
    StrategyScope,
    StrategySpec,
    load_builtin_strategies,
)


@pytest.fixture(autouse=True)
def _clean_registries():
    StrategyRegistry.clear()
    FactorRegistry.clear()
    yield
    StrategyRegistry.clear()
    FactorRegistry.clear()


def _kline_df(bars: int = 130) -> pd.DataFrame:
    closes = [10.0 * (1 + 0.004) ** i for i in range(bars)]
    rows = []
    prev = closes[0]
    for i, close in enumerate(closes):
        rows.append({
            "date": date(2026, 1, 1) + timedelta(days=i),
            "open": prev,
            "high": max(prev, close) * 1.002,
            "low": min(prev, close) * 0.998,
            "close": close,
            "volume": 1_000_000.0,
        })
        prev = close
    return pd.DataFrame(rows)


class _ConformingEvaluator:
    """满足 IStrategyEvaluator 的最小实现（仅用于契约测试）。"""

    name = "stub"

    def generate_plan(self, code, price, prediction, **kwargs):
        return {"strategy": self.name, "code": code, "ok": True, "plan": {}}


def test_load_builtin_strategies_registers_all_scopes() -> None:
    load_builtin_strategies()

    assert StrategyRegistry.names() == ["factor_rotation", "grid_repair", "intraday_t0"]
    assert [s.name for s in StrategyRegistry.list_specs(scope=StrategyScope.SINGLE_STOCK)] == [
        "grid_repair",
        "intraday_t0",
    ]
    assert [s.name for s in StrategyRegistry.list_specs(scope=StrategyScope.CROSS_SECTION)] == [
        "factor_rotation",
    ]


def test_load_builtin_strategies_is_idempotent() -> None:
    load_builtin_strategies()
    first = StrategyRegistry.names()
    load_builtin_strategies()
    assert StrategyRegistry.names() == first


def test_single_stock_evaluator_satisfies_protocol() -> None:
    """IStrategyEvaluator 此前无任何实现；注册时强制其一致性。"""
    from src.core.engine_contracts import IStrategyEvaluator

    load_builtin_strategies()
    assert isinstance(StrategyRegistry.require("grid_repair").evaluator, IStrategyEvaluator)
    assert isinstance(StrategyRegistry.require("intraday_t0").evaluator, IStrategyEvaluator)


def test_single_stock_strategy_without_conformance_is_rejected() -> None:
    class NotAnEvaluator:
        name = "not_an_evaluator"

    with pytest.raises(TypeError, match="IStrategyEvaluator"):
        StrategyRegistry.register(
            StrategySpec(
                name="broken_single",
                display_name="不合规单标的策略",
                scope=StrategyScope.SINGLE_STOCK,
                description="测试用",
                evaluator=NotAnEvaluator(),
            )
        )


def test_cross_section_strategy_requires_config_builder() -> None:
    with pytest.raises(ValueError, match="config_builder"):
        StrategyRegistry.register(
            StrategySpec(
                name="broken_cross",
                display_name="缺 config_builder",
                scope=StrategyScope.CROSS_SECTION,
                description="测试用",
            )
        )


def test_scope_and_implementation_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="不应声明 evaluator"):
        StrategyRegistry.register(
            StrategySpec(
                name="mixed_cross",
                display_name="混用作用域",
                scope=StrategyScope.CROSS_SECTION,
                description="测试用",
                evaluator=_ConformingEvaluator(),
                config_builder=lambda envelope, params: {},
            )
        )


def test_unknown_factor_reference_is_rejected_at_registration() -> None:
    with pytest.raises(KeyError, match="未注册的因子"):
        StrategyRegistry.register(
            StrategySpec(
                name="bad_factor_ref",
                display_name="坏因子引用",
                scope=StrategyScope.SINGLE_STOCK,
                description="测试用",
                factors=("no_such_factor",),
                evaluator=_ConformingEvaluator(),
            )
        )


def test_resolve_params_fills_defaults_and_rejects_unknown_key() -> None:
    load_builtin_strategies()

    params = StrategyRegistry.resolve_params("factor_rotation", {"top_n": 5})
    assert params["top_n"] == 5
    assert params["rebalance_freq"] == "monthly"
    assert params["weight_method"] == "equal"
    assert params["exclude"] == ["st", "new_stock"]

    with pytest.raises(ValueError, match="不支持的参数"):
        StrategyRegistry.resolve_params("factor_rotation", {"top_nn": 5})


def test_resolve_params_validates_range_choices_and_type() -> None:
    load_builtin_strategies()

    with pytest.raises(ValueError, match="不得大于"):
        StrategyRegistry.resolve_params("factor_rotation", {"top_n": 1000})
    with pytest.raises(ValueError, match="不得小于"):
        StrategyRegistry.resolve_params("factor_rotation", {"initial_cash": 1.0})
    with pytest.raises(ValueError, match="取值必须是"):
        StrategyRegistry.resolve_params("factor_rotation", {"rebalance_freq": "hourly"})
    with pytest.raises(ValueError, match="需要整数"):
        StrategyRegistry.resolve_params("factor_rotation", {"top_n": "abc"})
    with pytest.raises(ValueError, match="非法值"):
        StrategyRegistry.resolve_params("factor_rotation", {"exclude": ["st", "unknown_rule"]})


def test_build_config_shapes_portfolio_backtest_config() -> None:
    load_builtin_strategies()
    envelope = {
        "task_id": "fs_test",
        "user_id": "u1",
        "start_date": "20230101",
        "end_date": "20260101",
        "top_n": 10,
        "factors": [{"name": "momentum_20d", "weight": 0.5}, {"name": "pb", "weight": 0.5}],
    }

    config = StrategyRegistry.build_config("factor_rotation", envelope)

    assert config["start_date"] == "20230101"
    assert config["end_date"] == "20260101"
    assert config["top_n"] == 10
    assert config["rebalance_freq"] == "monthly"
    assert config["initial_cash"] == 1000000.0
    assert config["exclude"] == ["st", "new_stock"]
    assert [f["name"] for f in config["factors"]] == ["momentum_20d", "pb"]
    # RPC 信封键不进入策略配置
    assert "task_id" not in config
    assert "user_id" not in config


def test_build_config_rejects_unknown_or_feature_factor() -> None:
    load_builtin_strategies()
    base = {"start_date": "20230101", "end_date": "20260101"}

    with pytest.raises(KeyError, match="未注册的因子"):
        StrategyRegistry.build_config(
            "factor_rotation", {**base, "factors": [{"name": "no_such_factor"}]}
        )

    with pytest.raises(ValueError, match="不能用于横截面选股"):
        StrategyRegistry.build_config(
            "factor_rotation", {**base, "factors": [{"name": "trend_factors"}]}
        )


def test_build_config_requires_dates() -> None:
    load_builtin_strategies()
    with pytest.raises(ValueError, match="start_date"):
        StrategyRegistry.build_config("factor_rotation", {"end_date": "20260101"})


def test_evaluate_dispatches_to_grid_adapter() -> None:
    load_builtin_strategies()

    plan = StrategyRegistry.evaluate(
        "grid_repair", "600000", 10.0, {}, df=_kline_df(), total_investment=20000.0
    )

    assert plan["strategy"] == "grid_repair"
    assert plan["ok"] is True
    assert plan["action"] == "grid"
    assert plan["plan"]["grid_levels"]


def test_evaluate_requires_df_for_single_stock_strategy() -> None:
    load_builtin_strategies()
    with pytest.raises(ValueError, match="df"):
        StrategyRegistry.evaluate("grid_repair", "600000", 10.0, {})


def test_evaluate_rejects_cross_section_strategy() -> None:
    load_builtin_strategies()
    with pytest.raises(ValueError, match="作用域"):
        StrategyRegistry.evaluate("factor_rotation", "600000", 10.0, {})


def test_factor_rotation_falls_back_to_declared_default_factors() -> None:
    """策略声明的因子集必须真正生效。

    此前 ``StrategySpec.factors`` 只用于注册期校验，运行期没有回落，
    导致未显式传 ``factors`` 时该策略完全不可用（声明与行为不一致）。
    """
    load_builtin_strategies()

    config = StrategyRegistry.build_config(
        "factor_rotation", {"start_date": "20230101", "end_date": "20260101"}
    )

    assert [item["name"] for item in config["factors"]] == ["momentum_20d", "pb", "roe"]
