import vectorbt as vbt
import pandas as pd
from typing import Dict, Any
from src.core.backtest.engine import VectorBTBacktestEngine

class MACDCrossStrategy:
    """
    基础量化策略：MACD 金叉死叉策略
    """
    
    def __init__(self, fast_window: int = 12, slow_window: int = 26, signal_window: int = 9):
        self.fast = fast_window
        self.slow = slow_window
        self.signal = signal_window
        self.engine = VectorBTBacktestEngine()

    def run(self, code: str, start_date: str, end_date: str) -> Dict[str, Any]:
        """
        执行特定股票的 MACD 策略回测
        """
        df = self.engine.fetch_data(code, start_date, end_date)
        if df.empty:
            return {"error": "No data found for the given range"}
            
        close_price = df['close']
        
        # 使用 vectorbt 内置的 MACD 计算器
        macd = vbt.MACD.run(
            close_price, 
            fast_window=self.fast, 
            slow_window=self.slow, 
            signal_window=self.signal
        )
        
        # 信号生成：MACD 线（DIF）上穿 Signal 线（DEA）为买入，下穿为卖出
        entries = macd.macd_crossed_above(macd.signal)
        exits = macd.macd_crossed_below(macd.signal)
        
        # 执行回测
        result = self.engine.run_backtest(close_price, entries, exits)
        
        # 附加策略配置
        result["strategy"] = "MACD Cross"
        result["params"] = {
            "fast_window": self.fast,
            "slow_window": self.slow,
            "signal_window": self.signal
        }
        
        return result
