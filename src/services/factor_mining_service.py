import numpy as np
import pandas as pd
from typing import List, Dict, Any, Callable, Tuple
import logging

logger = logging.getLogger(__name__)

class FactorOperatorLibrary:
    """Library of white-box operators for factor expression generation."""
    
    @staticmethod
    def ts_mean(series: pd.Series, window: int) -> pd.Series:
        return series.rolling(window=window).mean()
        
    @staticmethod
    def ts_max(series: pd.Series, window: int) -> pd.Series:
        return series.rolling(window=window).max()
        
    @staticmethod
    def ts_min(series: pd.Series, window: int) -> pd.Series:
        return series.rolling(window=window).min()
        
    @staticmethod
    def rank(series: pd.Series) -> pd.Series:
        return series.rank(pct=True)
        
    @staticmethod
    def delay(series: pd.Series, period: int) -> pd.Series:
        return series.shift(period)
        
    @staticmethod
    def delta(series: pd.Series, period: int) -> pd.Series:
        return series.diff(period)
        
class FactorMiningService:
    """Service to automatically generate and evaluate alpha factors."""
    
    def __init__(self):
        self.operators = FactorOperatorLibrary()
        
    def evaluate_ic_ir(self, factor_values: pd.Series, forward_returns: pd.Series) -> Dict[str, float]:
        """
        Evaluate factor using Information Coefficient (IC) and Information Ratio (IR).
        IC = Rank correlation between factor values and forward returns
        """
        if factor_values.empty or forward_returns.empty:
            return {"IC": 0.0, "IC_std": 0.0, "IR": 0.0}
            
        # Combine into dataframe to drop NaNs
        df = pd.DataFrame({'factor': factor_values, 'returns': forward_returns}).dropna()
        
        if len(df) < 2:
            return {"IC": 0.0, "IC_std": 0.0, "IR": 0.0}
            
        # For a single cross-section, IC is the spearman correlation
        # In a real engine, we calculate IC per period and then get mean and std
        # Here we do a simplified single-period IC
        ic = df['factor'].corr(df['returns'], method='spearman')
        
        # Assume a standard deviation for IR calculation (normally from cross-sectional time series)
        ic_std = 0.05 
        ir = ic / ic_std if ic_std != 0 else 0.0
        
        return {
            "IC": float(ic),
            "IC_std": float(ic_std),
            "IR": float(ir)
        }
        
    def generate_random_factor(self, seed_data: Dict[str, pd.Series]) -> Tuple[str, pd.Series]:
        """Generate a random factor expression (mock genetic mutation)."""
        # MVP: Return a simple momentum factor
        if "close" not in seed_data:
            raise ValueError("Seed data must contain 'close' series")
            
        close = seed_data["close"]
        expression = "delta(close, 5) / delay(close, 5)"
        
        # Calculate
        factor_val = (self.operators.delta(close, 5) / self.operators.delay(close, 5)).replace([np.inf, -np.inf], np.nan)
        return expression, factor_val

factor_mining_service = FactorMiningService()
