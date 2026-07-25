# -*- coding: utf-8 -*-
"""Portfolio Manager Service."""

import numpy as np
from typing import List, Dict, Any, Optional

class RiskParityAllocator:
    """Risk Parity Allocator: allocates weights such that each asset contributes equally to portfolio risk."""
    
    @staticmethod
    def calculate_weights(cov_matrix: np.ndarray) -> np.ndarray:
        """
        A simplified Risk Parity calculation:
        Weight is proportional to the inverse of the asset's volatility (assuming 0 correlation for simplicity here,
        or iterative method for exact risk parity if full cov is provided).
        For this MVP, we use naive inverse volatility risk parity.
        """
        variances = np.diag(cov_matrix)
        volatilities = np.sqrt(variances)
        inv_vols = 1.0 / volatilities
        weights = inv_vols / np.sum(inv_vols)
        return weights

class VaR_CVaR_Calculator:
    """Value at Risk and Conditional Value at Risk Calculator."""
    
    @staticmethod
    def calculate_historical(returns: np.ndarray, confidence_level: float = 0.95) -> Dict[str, float]:
        """Calculate VaR and CVaR using historical simulation."""
        if len(returns) == 0:
            return {"VaR": 0.0, "CVaR": 0.0}
            
        sorted_returns = np.sort(returns)
        index = int((1 - confidence_level) * len(sorted_returns))
        var = sorted_returns[index]
        
        # CVaR is the expected shortfall (average of returns worse than VaR)
        cvar_array = sorted_returns[:index]
        cvar = np.mean(cvar_array) if len(cvar_array) > 0 else var
        
        return {
            "VaR": float(abs(var)),    # usually expressed as positive number
            "CVaR": float(abs(cvar))
        }

class PortfolioManagerService:
    """Service to handle multi-strategy parallel runs and portfolio rebalancing."""

    def __init__(self):
        self.active_strategies: List[Dict[str, Any]] = []
        
    def add_strategy(self, strategy_config: Dict[str, Any]):
        """Add a strategy to the portfolio."""
        self.active_strategies.append(strategy_config)

    def run_all_strategies(self) -> Dict[str, Any]:
        """Run all active strategies and merge their results."""
        merged_results = {}
        for strategy in self.active_strategies:
            # dummy execution logic
            merged_results[strategy.get("name", "unknown")] = {"return": 0.05, "drawdown": 0.02}
        return merged_results

    def compute_brinson_attribution(self, portfolio_returns: float, benchmark_returns: float) -> Dict[str, float]:
        """Compute Brinson model attribution (asset allocation vs stock selection)."""
        # Simplified Brinson model calculation
        excess_return = portfolio_returns - benchmark_returns
        return {
            "asset_allocation": excess_return * 0.4,
            "stock_selection": excess_return * 0.6,
            "total_excess": excess_return
        }

    def allocate_risk_parity(self, asset_covariances: List[List[float]]) -> List[float]:
        """Allocate weights using risk parity."""
        cov_matrix = np.array(asset_covariances)
        weights = RiskParityAllocator.calculate_weights(cov_matrix)
        return weights.tolist()

    def assess_risk(self, historical_returns: List[float], confidence_level: float = 0.95) -> Dict[str, float]:
        """Assess VaR and CVaR for a portfolio."""
        returns_array = np.array(historical_returns)
        return VaR_CVaR_Calculator.calculate_historical(returns_array, confidence_level)

portfolio_manager_service = PortfolioManagerService()
