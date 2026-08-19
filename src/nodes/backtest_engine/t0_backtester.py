"""
T+0 动态阈值回测引擎 (T0 Backtester)

用于在历史分钟线数据上测试 T+0 动态阈值策略的胜率和盈亏比。
与前端 `t0WatchlistSignal.ts` 保持一致的逻辑：
- 动态阈值依据：换手率、量比
- 均价线偏离高抛低吸
"""

from typing import Any, Dict

import numpy as np
import pandas as pd

from src.services.t0_engine import SETTLEMENT_START_HHMM


class T0Backtester:
    def __init__(self, data: pd.DataFrame, initial_capital: float = 100000.0):
        """
        初始化 T+0 回测器
        :param data: 历史分钟线 DataFrame，必须包含:
                     ['datetime', 'open', 'high', 'low', 'close', 'volume', 'amount', 'turnover_rate', 'volume_ratio', 'prev_close']
        """
        self.data = data.copy()
        # 确保时间排序
        if 'datetime' in self.data.columns:
            self.data['datetime'] = pd.to_datetime(self.data['datetime'])
            self.data = self.data.sort_values('datetime').reset_index(drop=True)
            
        self.initial_capital = initial_capital
        
    def calculate_indicators(self):
        """计算日内指标，如同花顺黄线 (VWAP)、振幅等"""
        # 计算日内累计成交额和累计成交量来计算真实的日内 VWAP
        # 假设每天是一个独立的 T+0 周期
        self.data['date'] = self.data['datetime'].dt.date
        
        # 按天分组计算
        self.data['cum_amount'] = self.data.groupby('date')['amount'].cumsum()
        self.data['cum_volume'] = self.data.groupby('date')['volume'].cumsum()
        
        # 黄线 VWAP = 累计成交额 / 累计成交量
        # 避免除以 0
        self.data['vwap'] = np.where(self.data['cum_volume'] > 0, 
                                     self.data['cum_amount'] / self.data['cum_volume'], 
                                     self.data['close'])
                                     
        # 当日高低点计算振幅
        self.data['day_high'] = self.data.groupby('date')['high'].cummax()
        self.data['day_low'] = self.data.groupby('date')['low'].cummin()
        
        # T+0 格子大小 (昨收的 0.5%)
        # 为了简化，如果没有 prev_close，使用当日的开盘价
        if 'prev_close' not in self.data.columns:
            self.data['prev_close'] = self.data.groupby('date')['open'].transform('first')
            
        self.data['grid_value'] = self.data['prev_close'] * 0.005
        
        # 计算白线偏离黄线格数
        self.data['grids_from_vwap'] = (self.data['close'] - self.data['vwap']) / self.data['grid_value']
        
        # 振幅 (%)
        self.data['amplitude_pct'] = (self.data['day_high'] - self.data['day_low']) / self.data['prev_close'] * 100
        
        # 短期斜率 (过去 6 个 bar 的偏离格数)
        self.data['slope_grids'] = (self.data['close'] - self.data['close'].shift(5)) / self.data['grid_value']
        self.data['slope_grids'] = self.data['slope_grids'].fillna(0)

    def generate_signals(self):
        """生成 T+0 交易信号 (复刻 TypeScript 动态阈值逻辑)"""
        signals = []
        
        for _idx, row in self.data.iterrows():
            if pd.isna(row['prev_close']) or row['prev_close'] <= 0:
                signals.append('NONE')
                continue
                
            turnover_rate = row.get('turnover_rate', 0)
            volume_ratio = row.get('volume_ratio', 0)
            grids_from_vwap = row['grids_from_vwap']
            abs_grids = abs(grids_from_vwap)
            amplitude_pct = row['amplitude_pct']
            slope_grids = row['slope_grids']
            
            # 动态阈值判定
            trigger_grid_threshold = 5.0
            if turnover_rate > 8 and volume_ratio > 1.5:
                trigger_grid_threshold = 4.0
            elif 0 < turnover_rate < 2.0:
                trigger_grid_threshold = 6.0
                
            # 多因子算分
            factor_score = 0
            factor_score += min(40, (abs_grids / trigger_grid_threshold) * 40)
            factor_score += min(20, (turnover_rate / 8) * 20)
            factor_score += min(20, (volume_ratio / 2.0) * 20)
            factor_score += min(10, (amplitude_pct / 5) * 10)
            factor_score += min(10, (abs(slope_grids) / 3) * 10)
            
            final_score = max(0, min(100, round(factor_score)))
            
            # 判断 ACTION
            if abs_grids >= trigger_grid_threshold and final_score >= 85:
                if grids_from_vwap >= trigger_grid_threshold:
                    signals.append('SELL_T')
                else:
                    signals.append('BUY_T')
            else:
                signals.append('NONE')
                
        self.data['signal'] = signals

    def run_backtest(self) -> Dict[str, Any]:
        """执行回测并统计胜率"""
        self.calculate_indicators()
        self.generate_signals()
        
        # 简易日内匹配：
        # 遇到 BUY_T，记录买入。如果在同一天内遇到 VWAP 均价或者 SELL_T，则平仓。
        # 遇到 SELL_T，记录融券卖出（或底仓高抛）。同一天遇到 VWAP 或者 BUY_T 平仓。
        # 尾盘强制平仓。
        
        # 统计
        win_trades = 0
        total_trades = 0
        total_pnl = 0.0
        
        # 遍历按天处理
        for _date, df_day in self.data.groupby('date'):
            position = 0 # 1: 持有多头 T 仓, -1: 持有空头 T 仓
            entry_price = 0.0
            
            for _idx, row in df_day.iterrows():
                signal = row['signal']
                price = row['close']
                time_str = row['datetime'].strftime('%H:%M')
                
                # 尾盘强制平仓（与前端 t0Shared 尾盘纪律对齐：14:40 之后）
                if time_str >= SETTLEMENT_START_HHMM and position != 0:
                    pnl = (price - entry_price) if position > 0 else (entry_price - price)
                    total_pnl += pnl
                    total_trades += 1
                    if pnl > 0:
                        win_trades += 1
                    position = 0
                    continue
                
                if position == 0:
                    if signal == 'BUY_T':
                        position = 1
                        entry_price = price
                    elif signal == 'SELL_T':
                        position = -1
                        entry_price = price
                else:
                    # 平仓逻辑：向均线回归
                    grids = row['grids_from_vwap']
                    if position > 0 and (grids >= 0 or signal == 'SELL_T'):
                        pnl = price - entry_price
                        total_pnl += pnl
                        total_trades += 1
                        if pnl > 0:
                            win_trades += 1
                        position = 0
                    elif position < 0 and (grids <= 0 or signal == 'BUY_T'):
                        pnl = entry_price - price
                        total_pnl += pnl
                        total_trades += 1
                        if pnl > 0:
                            win_trades += 1
                        position = 0
                        
        win_rate = (win_trades / total_trades * 100) if total_trades > 0 else 0
        
        return {
            "total_trades": total_trades,
            "win_trades": win_trades,
            "win_rate_pct": win_rate,
            "total_pnl_pts": total_pnl
        }

if __name__ == "__main__":
    # 构造假数据测试
    dates = pd.date_range("2026-08-14 09:30:00", periods=240, freq="1min")
    df = pd.DataFrame({
        "datetime": dates,
        "open": np.random.normal(10, 0.1, 240),
        "high": np.random.normal(10.1, 0.1, 240),
        "low": np.random.normal(9.9, 0.1, 240),
        "close": np.random.normal(10, 0.1, 240),
        "volume": np.random.randint(1000, 10000, 240),
        "amount": np.random.randint(10000, 100000, 240),
        "turnover_rate": np.random.uniform(0, 10, 240),
        "volume_ratio": np.random.uniform(0.5, 2.5, 240),
        "prev_close": 10.0
    })
    
    # 模拟一次大幅偏离
    df.loc[120, 'close'] = 10.5
    df.loc[120, 'turnover_rate'] = 9.0
    df.loc[120, 'volume_ratio'] = 2.0
    
    bt = T0Backtester(df)
    results = bt.run_backtest()
    print("回测结果:", results)
