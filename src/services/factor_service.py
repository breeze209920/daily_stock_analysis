# -*- coding: utf-8 -*-
"""Factor computation and analysis service."""

from typing import Any, Dict, List
import pandas as pd
import numpy as np

class FactorService:
    """Service to compute and analyze quant factors."""
    
    def __init__(self):
        self.supported_factors = [
            "PE", "PB", "ROE", "ROA", "MOMENTUM_1M", "MOMENTUM_3M",
            "VOLATILITY_20D", "TURNOVER_20D", "MACD", "RSI", "KDJ",
            "THEME_HEAT", "CAPITAL_FLOW"
            # Add up to 50+ core factors
        ]

    def compute_factor_correlation(self, factor_df: pd.DataFrame) -> pd.DataFrame:
        """Compute Pearson correlation between factors."""
        if factor_df.empty:
            return pd.DataFrame()
        pearson = factor_df.corr(method='pearson')
        return pearson

    def evaluate_factor_importance(self, factor_df: pd.DataFrame, target: pd.Series) -> pd.Series:
        """Evaluate factor importance using IC (Information Coefficient)."""
        if factor_df.empty or target.empty:
            return pd.Series(dtype=float)
        
        ic_series = factor_df.apply(lambda col: col.corr(target, method='spearman'))
        return ic_series

factor_service = FactorService()
