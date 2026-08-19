# -*- coding: utf-8 -*-
"""
=========================================================
全周期多维因子与特征引擎库 (Feature Engine v4.0)
=========================================================
"""

from src.core.factors.base import BaseFactorProvider
from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider
from src.core.factors.pattern_recognizer import PatternRecognizer

__all__ = [
    "BaseFactorProvider",
    "TrendFactorProvider",
    "VolatilityFactorProvider",
    "VolumePriceFactorProvider",
    "PatternRecognizer",
]
