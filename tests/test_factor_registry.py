# -*- coding: utf-8 -*-
"""统一因子注册表回归测试（含 IFactorProvider 协议强制校验）。"""

from __future__ import annotations

import pytest

from src.core.factors.registry import (
    FactorKind,
    FactorRegistry,
    FactorSpec,
    load_builtin_specs,
    spec_from_provider,
)


@pytest.fixture(autouse=True)
def _clean_registry():
    FactorRegistry.clear()
    yield
    FactorRegistry.clear()


def test_load_builtin_specs_registers_both_kinds() -> None:
    load_builtin_specs()

    feature_names = {s.name for s in FactorRegistry.list_specs(kind=FactorKind.FEATURE)}
    cross_section_names = {s.name for s in FactorRegistry.list_specs(kind=FactorKind.CROSS_SECTION)}

    assert feature_names == {
        "trend_factors",
        "volatility_factors",
        "volume_price_factors",
        "pattern_recognizer",
    }
    # 横截面因子来自 FactorLibrary 的投影
    assert "momentum_20d" in cross_section_names
    assert "pb" in cross_section_names


def test_load_builtin_specs_is_idempotent() -> None:
    load_builtin_specs()
    first = FactorRegistry.names()
    load_builtin_specs()
    assert FactorRegistry.names() == first


def test_feature_spec_carries_declared_metadata() -> None:
    load_builtin_specs()
    spec = FactorRegistry.require("volume_price_factors")

    assert spec.kind is FactorKind.FEATURE
    assert spec.provider == "VolumePriceFactorProvider"
    assert spec.required_fields == ("close", "high", "low", "volume")
    assert spec.lookback_days > 0


def test_missing_fields_detects_incomplete_frame() -> None:
    load_builtin_specs()
    spec = FactorRegistry.require("volume_price_factors")
    assert spec.missing_fields(["close", "high"]) == ["low", "volume"]
    assert spec.missing_fields(["close", "high", "low", "volume"]) == []


def test_cross_section_spec_preserves_factor_definition() -> None:
    load_builtin_specs()
    spec = FactorRegistry.require("momentum_20d")

    assert spec.kind is FactorKind.CROSS_SECTION
    assert spec.provider == "FactorLibrary"
    assert spec.direction == "asc"
    assert spec.data_source == "daily"
    assert spec.required_fields == ("close",)
    assert spec.lookback_days == 30


def test_duplicate_name_raises_unless_replace() -> None:
    spec = FactorSpec(
        name="dup_factor",
        display_name="重复因子",
        kind=FactorKind.FEATURE,
        category="trend",
        description="测试用",
        provider="TestProvider",
    )
    FactorRegistry.register(spec)

    with pytest.raises(ValueError, match="因子名冲突"):
        FactorRegistry.register(spec)

    FactorRegistry.register(spec, replace=True)
    assert FactorRegistry.require("dup_factor").provider == "TestProvider"


def test_feature_spec_requires_required_fields() -> None:
    with pytest.raises(ValueError, match="required_fields"):
        FactorRegistry.register(
            FactorSpec(
                name="empty_fields",
                display_name="缺字段声明",
                kind=FactorKind.FEATURE,
                category="trend",
                description="测试用",
                provider="TestProvider",
                required_fields=(),
            )
        )


def test_require_unknown_factor_reports_available_names() -> None:
    load_builtin_specs()
    with pytest.raises(KeyError, match="未注册的因子"):
        FactorRegistry.require("no_such_factor")


def test_ifactorprovider_protocol_is_enforced() -> None:
    """IFactorProvider 此前全仓无实现；此处使其成为注册时的真实约束。"""
    from src.core.factors.trend_factors import TrendFactorProvider

    assert spec_from_provider(TrendFactorProvider()).name == "trend_factors"

    class BadProvider:
        name = "bad"
        category = "trend"

    with pytest.raises(TypeError, match="IFactorProvider"):
        spec_from_provider(BadProvider())


def test_max_lookback_days_uses_declared_values() -> None:
    load_builtin_specs()
    assert FactorRegistry.max_lookback_days(["momentum_20d"]) == 30
    assert FactorRegistry.max_lookback_days(["momentum_20d", "momentum_60d"]) == 70
    assert FactorRegistry.max_lookback_days() == max(
        s.lookback_days for s in FactorRegistry.list_specs()
    )
