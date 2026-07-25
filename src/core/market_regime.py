import pandas as pd
import numpy as np
from enum import Enum
from typing import Dict, Any, Tuple

class MarketRegime(str, Enum):
    BULL = "bull"          # 单边牛市 (趋势向上，波动率低/中)
    BEAR = "bear"          # 单边熊市 (趋势向下，波动率高)
    CHOPPY = "choppy"      # 震荡市 (趋势不明，波动率中/高)
    CRASH = "crash"        # 极端暴跌 (动量极差，波动率极高)

class MarketRegimeDetector:
    """
    市场状态感知 (Market Regime Switching)
    基于大盘指数历史走势，判定当前处于何种市场状态，并输出对应的量化因子权重推荐。
    """

    @staticmethod
    def detect_regime(index_prices: pd.Series, short_window: int = 20, long_window: int = 60) -> Tuple[MarketRegime, float]:
        """
        基于简单的均线系统与波动率测算当前 Regime
        """
        if len(index_prices) < long_window:
            return MarketRegime.CHOPPY, 0.0

        sma_short = index_prices.rolling(window=short_window).mean()
        sma_long = index_prices.rolling(window=long_window).mean()
        returns = index_prices.pct_change().dropna()
        volatility = returns.rolling(window=short_window).std() * np.sqrt(252)
        
        current_price = index_prices.iloc[-1]
        current_sma_s = sma_short.iloc[-1]
        current_sma_l = sma_long.iloc[-1]
        current_vol = volatility.iloc[-1]
        
        # 判断趋势
        trend_up = current_price > current_sma_s > current_sma_l
        trend_down = current_price < current_sma_s < current_sma_l
        
        # 近20天最大跌幅
        recent_max = index_prices.iloc[-short_window:].max()
        drawdown = (current_price - recent_max) / recent_max
        
        if drawdown < -0.15 and current_vol > 0.35:
            return MarketRegime.CRASH, current_vol
        elif trend_up:
            return MarketRegime.BULL, current_vol
        elif trend_down:
            return MarketRegime.BEAR, current_vol
        else:
            return MarketRegime.CHOPPY, current_vol

    @classmethod
    def get_factor_weights_recommendation(cls, regime: MarketRegime) -> Dict[str, float]:
        """
        根据不同的市场状态，推荐各类风格因子的配置权重。
        权重总和保持相对稳定，但内部结构切换 (Regime Switching)。
        """
        if regime == MarketRegime.BULL:
            return {
                "momentum": 0.4,    # 牛市重仓动量
                "growth": 0.3,      # 成长股
                "value": 0.2,
                "low_volatility": 0.1,
                "dividend_yield": 0.0
            }
        elif regime == MarketRegime.BEAR:
            return {
                "momentum": 0.0,
                "growth": 0.1,
                "value": 0.3,
                "low_volatility": 0.4, # 熊市偏好低波动
                "dividend_yield": 0.2  # 及高股息防御
            }
        elif regime == MarketRegime.CRASH:
            return {
                "momentum": 0.0,
                "growth": 0.0,
                "value": 0.2,
                "low_volatility": 0.5, # 极度防御
                "dividend_yield": 0.3
            }
        else: # CHOPPY (震荡市)
            return {
                "momentum": 0.1,
                "growth": 0.2,
                "value": 0.3,
                "low_volatility": 0.3, # 震荡市多做均值回归和防御
                "dividend_yield": 0.1
            }

    @classmethod
    def generate_regime_report(cls, index_prices: pd.Series) -> Dict[str, Any]:
        """
        生成市场状态报告
        """
        regime, vol = cls.detect_regime(index_prices)
        weights = cls.get_factor_weights_recommendation(regime)
        
        return {
            "current_regime": regime.value,
            "annualized_volatility": float(vol),
            "recommended_factor_weights": weights,
            "is_defensive_mode": regime in [MarketRegime.BEAR, MarketRegime.CRASH]
        }
