# -*- coding: utf-8 -*-
"""
===================================
股票数据访问层
===================================

职责：
1. 封装股票数据的数据库操作
2. 提供日线数据查询接口
"""

import logging
from datetime import date, datetime
from typing import Optional, List, Dict, Any
from dataclasses import dataclass

from src.clickhouse_client import clickhouse_manager


logger = logging.getLogger(__name__)

@dataclass
class StockDaily:
    code: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float
    pct_chg: float
    ma5: Optional[float] = None
    ma10: Optional[float] = None
    ma20: Optional[float] = None
    volume_ratio: Optional[float] = None
    data_source: Optional[str] = None
    
    @classmethod
    def from_dict(cls, d: dict):
        # convert date if it's a string/datetime
        dt = d.get('date')
        if isinstance(dt, str):
            dt = datetime.strptime(dt, "%Y-%m-%d").date()
        elif isinstance(dt, datetime):
            dt = dt.date()
            
        return cls(
            code=d.get('code', ''),
            date=dt,
            open=d.get('open', 0.0),
            high=d.get('high', 0.0),
            low=d.get('low', 0.0),
            close=d.get('close', 0.0),
            volume=d.get('volume', 0.0),
            amount=d.get('amount', 0.0),
            pct_chg=d.get('pct_chg', 0.0),
            ma5=d.get('ma5'),
            ma10=d.get('ma10'),
            ma20=d.get('ma20'),
            volume_ratio=d.get('volume_ratio'),
            data_source=d.get('data_source'),
        )


class StockRepository:
    """
    股票数据访问层
    
    封装 StockDaily 表的数据库操作
    """
    
    def __init__(self, db_manager: Optional[Any] = None):
        """
        初始化数据访问层
        """
        self.ch_manager = clickhouse_manager
    
    def get_latest(self, code: str, days: int = 2) -> List[StockDaily]:
        try:
            query = f"""
                SELECT * FROM stock_daily 
                WHERE code = '{code}' 
                ORDER BY date DESC LIMIT {days}
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return []
            return [StockDaily.from_dict(d) for d in df.to_dicts()]
        except Exception as e:
            logger.error(f"获取最新数据失败: {e}")
            return []
    
    def get_range(self, code: str, start_date: date, end_date: date) -> List[StockDaily]:
        try:
            query = f"""
                SELECT * FROM stock_daily 
                WHERE code = '{code}' AND date >= '{start_date}' AND date <= '{end_date}'
                ORDER BY date ASC
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return []
            return [StockDaily.from_dict(d) for d in df.to_dicts()]
        except Exception as e:
            logger.error(f"获取日期范围数据失败: {e}")
            return []
    
    def save_dataframe(self, df, code: str, data_source: str = "Unknown") -> int:
        try:
            # 懒加载 polars，仅在实际调用时导入
            try:
                import polars as pl
            except ImportError as e:
                logger.error("polars 未安装，无法保存日线数据: %s", e)
                return 0

            try:
                import pandas as pd
                if isinstance(df, pd.DataFrame):
                    df = pl.from_pandas(df)
            except ImportError:
                pass  # pandas 可选，如果未安装则跳过转换

            if df.is_empty():
                return 0

            if "code" not in df.columns:
                df = df.with_columns(pl.lit(code).alias("code"))
            if "data_source" not in df.columns:
                df = df.with_columns(pl.lit(data_source).alias("data_source"))

            self.ch_manager.insert_df("stock_daily", df)
            return df.height
        except Exception as e:
            logger.error(f"保存日线数据失败: {e}")
            return 0
    
    def has_today_data(self, code: str, target_date: Optional[date] = None) -> bool:
        try:
            dt = target_date or date.today()
            query = f"SELECT count() as c FROM stock_daily WHERE code = '{code}' AND date = '{dt}'"
            df = self.ch_manager.query_df(query)
            return df["c"][0] > 0
        except Exception as e:
            logger.error(f"检查数据存在失败: {e}")
            return False
    
    def get_analysis_context(self, code: str, target_date: Optional[date] = None) -> Optional[Dict[str, Any]]:
        # This originally joined multiple tables in SQLite. 
        # For ClickHouse migration, we just return basic context or None for now.
        return None

    def get_start_daily(self, *, code: str, analysis_date: date) -> Optional[StockDaily]:
        try:
            query = f"""
                SELECT * FROM stock_daily 
                WHERE code = '{code}' AND date <= '{analysis_date}'
                ORDER BY date DESC LIMIT 1
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return None
            return StockDaily.from_dict(df.to_dicts()[0])
        except Exception as e:
            logger.error(f"Error get_start_daily: {e}")
            return None

    def get_daily_on_date(self, *, code: str, target_date: date) -> Optional[StockDaily]:
        try:
            query = f"""
                SELECT * FROM stock_daily 
                WHERE code = '{code}' AND date = '{target_date}'
                LIMIT 1
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return None
            return StockDaily.from_dict(df.to_dicts()[0])
        except Exception as e:
            logger.error(f"Error get_daily_on_date: {e}")
            return None

    def get_forward_bars(self, *, code: str, analysis_date: date, eval_window_days: int) -> List[StockDaily]:
        try:
            query = f"""
                SELECT * FROM stock_daily 
                WHERE code = '{code}' AND date > '{analysis_date}'
                ORDER BY date ASC LIMIT {eval_window_days}
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return []
            return [StockDaily.from_dict(d) for d in df.to_dicts()]
        except Exception as e:
            logger.error(f"Error get_forward_bars: {e}")
            return []
