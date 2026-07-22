import vectorbt as vbt
from typing import Dict, Any
from src.core.backtest.engine import VectorBTBacktestEngine

class BOLLReversionStrategy:
    """
    量化策略：布林带均值回归策略 (BOLL Mean Reversion)
    逻辑：价格跌破下轨时买入（超卖），触及上轨时卖出（超买）。
    """
    
    def __init__(self, window: int = 20, alpha: float = 2.0):
        self.window = window
        self.alpha = alpha
        self.engine = VectorBTBacktestEngine()

    def run(self, code: str, start_date: str, end_date: str) -> Dict[str, Any]:
        df = self.engine.fetch_data(code, start_date, end_date)
        if df.empty:
            return {"error": "No data found for the given range"}
            
        close_price = df['close']
        
        # 计算布林带
        bbands = vbt.BBANDS.run(
            close_price, 
            window=self.window, 
            alpha=self.alpha
        )
        
        # 生成信号：收盘价跌破下轨（买入），收盘价上穿上轨（卖出）
        entries = close_price.vbt.crossed_below(bbands.lower)
        exits = close_price.vbt.crossed_above(bbands.upper)
        
        result = self.engine.run_backtest(close_price, entries, exits)
        
        result["strategy"] = "BOLL Mean Reversion"
        result["params"] = {
            "window": self.window,
            "alpha": self.alpha
        }
        
        return result
