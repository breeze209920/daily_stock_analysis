import vectorbt as vbt
from typing import Dict, Any
from src.core.backtest.engine import VectorBTBacktestEngine

class KDJReboundStrategy:
    """
    量化策略：KDJ 超买超卖策略
    逻辑：J线处于超卖区(低于20)上穿D线时买入；J线处于超买区(高于80)下穿D线时卖出。
    """
    
    def __init__(self, n: int = 9, m1: int = 3, m2: int = 3, overbought: float = 80, oversold: float = 20):
        self.n = n
        self.m1 = m1
        self.m2 = m2
        self.overbought = overbought
        self.oversold = oversold
        self.engine = VectorBTBacktestEngine()

    def run(self, code: str, start_date: str, end_date: str) -> Dict[str, Any]:
        df = self.engine.fetch_data(code, start_date, end_date)
        if df.empty:
            return {"error": "No data found for the given range"}
            
        # VectorBT 没有原生 KDJ，但我们可以通过自定义指标快速实现
        # KDJ = RSV 的移动平均
        high = df['high']
        low = df['low']
        close = df['close']
        
        # RSV = (Close - Min(Low, n)) / (Max(High, n) - Min(Low, n)) * 100
        min_low = low.rolling(window=self.n).min()
        max_high = high.rolling(window=self.n).max()
        
        rsv = (close - min_low) / (max_high - min_low + 1e-10) * 100
        
        # K = RSV 的 m1 日 SMA
        k = rsv.rolling(window=self.m1).mean()
        # D = K 的 m2 日 SMA
        d = k.rolling(window=self.m2).mean()
        # J = 3*K - 2*D
        j = 3 * k - 2 * d
        
        # 买入：J线低于 oversold，并且 J 线上穿 D 线
        # 卖出：J线高于 overbought，并且 J 线下穿 D 线
        entries = (j < self.oversold) & (j.vbt.crossed_above(d))
        exits = (j > self.overbought) & (j.vbt.crossed_below(d))
        
        result = self.engine.run_backtest(close, entries, exits)
        
        result["strategy"] = "KDJ Rebound"
        result["params"] = {
            "n": self.n,
            "m1": self.m1,
            "m2": self.m2,
            "overbought": self.overbought,
            "oversold": self.oversold
        }
        
        return result
