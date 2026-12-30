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
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, select

from src.clickhouse_client import clickhouse_manager, is_clickhouse_enabled
from src.storage import DatabaseManager
from src.storage import StockDaily as StockDailyModel

logger = logging.getLogger(__name__)

# ClickHouse 客户端仅接受查询字符串（不支持参数绑定），因此在拼接前对外部输入做白名单校验（C-09）。
_CODE_RE = re.compile(r"^(?:(?:SH|SZ|BJ)?[0-9]{6}|[0-9]{6}\.(?:SH|SZ|BJ))$")


def _safe_code(code: str) -> str:
    text = str(code or "").strip().upper()
    if not _CODE_RE.match(text):
        raise ValueError("非法股票代码")
    return text


def _safe_date(value: date) -> str:
    return date.fromisoformat(str(value)).isoformat()


def _safe_limit(value: int, cap: int = 5000) -> int:
    n = max(1, min(cap, int(value)))
    return n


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
        self.db = db_manager or DatabaseManager.get_instance()
        self.ch_manager = clickhouse_manager

    def get_latest(self, code: str, days: int = 2) -> List[StockDaily]:
        try:
            code = _safe_code(code)
            limit = _safe_limit(days)
            query = f"""
                SELECT * FROM stock_daily FINAL 
                WHERE code = '{code}' 
                ORDER BY date DESC LIMIT {limit}
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return []
            return [StockDaily.from_dict(d) for d in df.to_dicts()]
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取最新数据失败: {e}", exc_info=True)
            return []

    def get_range(self, code: str, start_date: date, end_date: date) -> List[StockDaily]:
        try:
            code = _safe_code(code)
            start_text, end_text = _safe_date(start_date), _safe_date(end_date)
            query = f"""
                SELECT * FROM stock_daily FINAL 
                WHERE code = '{code}' AND date >= '{start_text}' AND date <= '{end_text}'
                ORDER BY date ASC
            """
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return []
            return [StockDaily.from_dict(d) for d in df.to_dicts()]
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取日期范围数据失败: {e}", exc_info=True)
            return []

    def save_dataframe(self, df, code: str, data_source: str = "Unknown") -> int:
        if not is_clickhouse_enabled():
            # 显式关闭 ClickHouse 时按未落库处理，保持与连接失败一致的返回值
            return 0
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
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"保存日线数据失败: {e}", exc_info=True)
            return 0

    def has_today_data(self, code: str, target_date: Optional[date] = None) -> bool:
        try:
            code = _safe_code(code)
            dt = _safe_date(target_date or date.today())
            query = f"SELECT count() as c FROM stock_daily WHERE code = '{code}' AND date = '{dt}'"
            df = self.ch_manager.query_df(query)
            if df.is_empty():
                return False
            return df["c"][0] > 0
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"检查数据存在失败: {e}", exc_info=True)
            return False

    def get_analysis_context(self, code: str, target_date: Optional[date] = None) -> Optional[Dict[str, Any]]:
        # This originally joined multiple tables in SQLite.
        # For ClickHouse migration, we just return basic context or None for now.
        return None

    def get_start_daily(self, *, code: str, analysis_date: date) -> Optional[StockDaily]:
        try:
            code = _safe_code(code)
            day_text = _safe_date(analysis_date)
            query = f"""
                SELECT * FROM stock_daily FINAL 
                WHERE code = '{code}' AND date <= '{day_text}'
                ORDER BY date DESC LIMIT 1
            """
            df = self.ch_manager.query_df(query)
            if not df.is_empty():
                return StockDaily.from_dict(df.to_dicts()[0])
            return self._get_start_daily_from_sqlite(code=code, analysis_date=analysis_date)
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error get_start_daily: {e}", exc_info=True)
            return self._get_start_daily_from_sqlite(code=code, analysis_date=analysis_date)

    def _get_start_daily_from_sqlite(self, *, code: str, analysis_date: date) -> Optional[StockDaily]:
        try:
            with self.db.get_session() as session:
                row = session.execute(
                    select(StockDailyModel)
                    .where(and_(StockDailyModel.code == code, StockDailyModel.date <= analysis_date))
                    .order_by(StockDailyModel.date.desc())
                    .limit(1)
                ).scalar_one_or_none()
            if row is None:
                return None
            return StockDaily.from_dict(row.to_dict())
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error fetching start daily from SQLite for {code}: {e}", exc_info=True)
            return None

    def get_daily_on_date(self, *, code: str, target_date: date) -> Optional[StockDaily]:
        try:
            code = _safe_code(code)
            day_text = _safe_date(target_date)
            query = f"""
                SELECT * FROM stock_daily FINAL 
                WHERE code = '{code}' AND date = '{day_text}'
                LIMIT 1
            """
            df = self.ch_manager.query_df(query)
            if not df.is_empty():
                return StockDaily.from_dict(df.to_dicts()[0])
            return self._get_daily_on_date_from_sqlite(code=code, target_date=target_date)
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error get_daily_on_date: {e}", exc_info=True)
            return self._get_daily_on_date_from_sqlite(code=code, target_date=target_date)

    def _get_daily_on_date_from_sqlite(self, *, code: str, target_date: date) -> Optional[StockDaily]:
        try:
            with self.db.get_session() as session:
                row = session.execute(
                    select(StockDailyModel).where(
                        and_(StockDailyModel.code == code, StockDailyModel.date == target_date)
                    ).limit(1)
                ).scalar_one_or_none()
            if row is None:
                return None
            return StockDaily.from_dict(row.to_dict())
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error fetching daily on date from SQLite for {code}: {e}", exc_info=True)
            return None

    def get_forward_bars(self, *, code: str, analysis_date: date, eval_window_days: int) -> List[StockDaily]:
        try:
            code = _safe_code(code)
            day_text = _safe_date(analysis_date)
            limit = _safe_limit(eval_window_days)
            query = f"""
                SELECT * FROM stock_daily FINAL 
                WHERE code = '{code}' AND date > '{day_text}'
                ORDER BY date ASC LIMIT {limit}
            """
            df = self.ch_manager.query_df(query)
            if not df.is_empty():
                return [StockDaily.from_dict(d) for d in df.to_dicts()]
            return self._get_forward_bars_from_sqlite(
                code=code, analysis_date=analysis_date, eval_window_days=eval_window_days
            )
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error get_forward_bars: {e}", exc_info=True)
            return self._get_forward_bars_from_sqlite(
                code=code, analysis_date=analysis_date, eval_window_days=eval_window_days
            )

    def _get_forward_bars_from_sqlite(
        self, *, code: str, analysis_date: date, eval_window_days: int
    ) -> List[StockDaily]:
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(StockDailyModel)
                    .where(and_(StockDailyModel.code == code, StockDailyModel.date > analysis_date))
                    .order_by(StockDailyModel.date.asc())
                    .limit(eval_window_days)
                ).scalars().all()
            return [StockDaily.from_dict(row.to_dict()) for row in rows]
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"Error fetching forward bars from SQLite for {code}: {e}", exc_info=True)
            return []
