import logging
from typing import Any, Dict

import pandas as pd
import vectorbt as vbt

from src.clickhouse_client import clickhouse_manager

logger = logging.getLogger(__name__)

class VectorBTBacktestEngine:
    """
    基于 VectorBT 的高速向量化量化回测引擎
    """

    def __init__(self, init_cash: float = 100000.0, fees: float = 0.001):
        self.init_cash = init_cash
        self.fees = fees

    def fetch_data(self, code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 ClickHouse 获取数据并转换为 Pandas DataFrame (VectorBT 原生支持 Pandas)
        """
        query = f"""
            SELECT date, open, high, low, close, volume 
            FROM stock_daily FINAL 
            WHERE code = '{code}' AND date >= '{start_date}' AND date <= '{end_date}'
            ORDER BY date ASC
        """
        try:
            pl_df = clickhouse_manager.query_df(query)
            if pl_df.is_empty():
                return pd.DataFrame()

            # 转换为 Pandas DataFrame 并设置时间索引
            df = pl_df.to_pandas()
            df['date'] = pd.to_datetime(df['date'])
            df.set_index('date', inplace=True)
            return df
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
            logger.error(f"Backtest data fetch error: {e}", exc_info=True)
            return pd.DataFrame()

    def run_backtest(self, price_series: pd.Series, entries: pd.Series, exits: pd.Series) -> Dict[str, Any]:
        """
        执行向量化回测并返回核心统计指标
        """
        portfolio = vbt.Portfolio.from_signals(
            close=price_series,
            entries=entries,
            exits=exits,
            init_cash=self.init_cash,
            fees=self.fees,
            freq='D'
        )

        # 提取关键指标
        stats = portfolio.stats()

        try:
            total_return = stats.get('Total Return [%]', 0.0)
            max_drawdown = stats.get('Max Drawdown [%]', 0.0)
            win_rate = stats.get('Win Rate [%]', 0.0)
            sharpe_ratio = stats.get('Sharpe Ratio', 0.0)
        except Exception:  # noqa: BLE001 - vectorbt 版本兼容回退（审计 H3 第六批）
            # Fallback for different vectorbt versions
            total_return = portfolio.total_return() * 100
            max_drawdown = portfolio.max_drawdown() * 100
            win_rate = portfolio.trades.win_rate() * 100 if len(portfolio.trades) > 0 else 0
            sharpe_ratio = portfolio.sharpe_ratio()

        equity_curve = portfolio.value()

        return {
            "metrics": {
                "total_return_pct": total_return,
                "max_drawdown_pct": max_drawdown,
                "win_rate_pct": win_rate,
                "sharpe_ratio": sharpe_ratio,
                "trades_count": len(portfolio.trades)
            },
            "equity_curve": [
                {"date": date.strftime("%Y-%m-%d"), "value": float(val)}
                for date, val in equity_curve.items()
            ]
        }
