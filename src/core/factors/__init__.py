# -*- coding: utf-8 -*-
"""
=========================================================
全周期多维因子与特征引擎库 (Feature Engine v4.0)
=========================================================
"""

from src.core.factors.base import BaseFactorProvider, merge_factor_payloads
from src.core.factors.pattern_recognizer import PatternRecognizer
from src.core.factors.registry import (
    FactorKind,
    FactorRegistry,
    FactorSpec,
    load_builtin_specs,
    spec_from_provider,
)
from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider

__all__ = [
    "BaseFactorProvider",
    "merge_factor_payloads",
    "TrendFactorProvider",
    "VolatilityFactorProvider",
    "VolumePriceFactorProvider",
    "PatternRecognizer",
    "FactorKind",
    "FactorRegistry",
    "FactorSpec",
    "load_builtin_specs",
    "spec_from_provider",
]
