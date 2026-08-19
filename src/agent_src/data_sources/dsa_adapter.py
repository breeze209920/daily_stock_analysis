import asyncio
import threading
from typing import Any, Dict, List, Optional

import pandas as pd

from data_provider.base import DataFetcherManager as DSADataFetcherManager

from .base import (
    AsyncDataSourceAdapter,
    DataSourceCapability,
    DataSourceType,
)

# 全局单例（惰性初始化）：避免在模块导入阶段就创建 DataFetcherManager。
# DataFetcherManager 构造会触发 get_config()/setup_env() 并实例化全部默认
# 数据源，若在导入期执行会把项目根 .env 写入 os.environ，污染测试环境并
# 带来不必要的导入副作用。
_dsa_manager: Optional[DSADataFetcherManager] = None
_dsa_manager_lock = threading.Lock()


def _get_dsa_manager() -> DSADataFetcherManager:
    """Return the process-wide DataFetcherManager, creating it on first use."""
    global _dsa_manager
    if _dsa_manager is None:
        with _dsa_manager_lock:
            if _dsa_manager is None:
                _dsa_manager = DSADataFetcherManager()
    return _dsa_manager

class DSAFetcherAdapter(AsyncDataSourceAdapter):
    """
    桥接 DSA 原本的 DataFetcherManager，
    作为 StockAgent 的一个高优先级数据源。
    """

    def __init__(self):
        super().__init__()
        self._dsa_manager = _get_dsa_manager()

    @property
    def name(self) -> str:
        return "dsa_fetcher"

    @property
    def source_type(self) -> DataSourceType:
        return DataSourceType.AKSHARE  # 借用枚举

    @property
    def capability(self) -> DataSourceCapability:
        return DataSourceCapability(
            stock_basic=True,
            daily_quotes=True,
            realtime_quotes=True,
        )

    def _get_default_priority(self) -> int:
        return 999  # 最高优先级，优先使用 DSA 稳定的 Fetcher

    async def initialize(self) -> None:
        self._initialized = True

    async def shutdown(self) -> None:
        self._initialized = False

    async def is_available(self) -> bool:
        return self._initialized

    # ==================== 接口实现 ====================

    async def get_stock_basic(
        self,
        ts_code: Optional[str] = None,
        list_status: str = "L",
    ) -> List[Dict[str, Any]]:
        def sync_call():
            df = self._dsa_manager.get_stock_list()
            if df is not None and not df.empty:
                df = df.where(pd.notnull(df), None)
                # 转换格式为 StockAgent 需要的
                records = []
                for _, row in df.iterrows():
                    code = str(row.get('code', ''))
                    # 简单判断，生成 ts_code
                    if code.startswith('6'):
                        ts = f"{code}.SH"
                    elif code.startswith('0') or code.startswith('3'):
                        ts = f"{code}.SZ"
                    elif code.startswith('8') or code.startswith('4') or code.startswith('9'):
                        ts = f"{code}.BJ"
                    else:
                        ts = code

                    records.append({
                        "ts_code": ts,
                        "symbol": code,
                        "name": row.get('name', ''),
                        "industry": row.get('industry', ''),
                        "area": row.get('area', ''),
                        "market": row.get('market', ''),
                        "list_date": str(row.get('list_date', '')),
                        "list_status": "L"
                    })
                if ts_code:
                    return [r for r in records if r['ts_code'] == ts_code]
                return records
            return []

        return await asyncio.to_thread(sync_call)

    async def get_daily(
        self,
        ts_code: Optional[str] = None,
        trade_date: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        adj: str = "qfq",
    ) -> List[Dict[str, Any]]:
        def sync_call():
            if not ts_code:
                return []
            code = ts_code.split('.')[0]
            df = self._dsa_manager.get_daily_data(code, 120)
            if df is not None and not df.empty:
                df = df.where(pd.notnull(df), None)
                records = []
                for _, row in df.iterrows():
                    records.append({
                        "ts_code": ts_code,
                        "trade_date": str(row.get('date', '')).replace('-', ''),
                        "open": row.get('open'),
                        "high": row.get('high'),
                        "low": row.get('low'),
                        "close": row.get('close'),
                        "vol": row.get('volume'),
                        "amount": row.get('amount')
                    })
                return records
            return []

        return await asyncio.to_thread(sync_call)
