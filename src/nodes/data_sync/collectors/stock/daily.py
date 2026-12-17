"""
日线数据采集器

支持增量同步和失败重试：
- 首次同步：从 2003-01-27 开始同步所有历史数据
- 增量同步：从上次同步日期同步到今天
- 已同步：如果今天已同步则跳过

注意：Tushare API 每次调用最多返回 6000 条数据，
历史数据（20多年）可能接近此限制，因此首次同步需要逐只股票获取。

调度时间:
- 可通过 SYNC_STOCK_DAILY_SCHEDULE 环境变量配置
- 默认: 每个交易日 15:30 (收盘后)
"""
from typing import Any, List

from src.agent_core.managers import data_source_manager, mongo_manager
from src.clickhouse_client import clickhouse_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector

# polars 懒加载——仅在实际执行数据操作时导入，避免启动时因缺失阻断服务


class StockDailyCollector(TemplateStockCollector):
    """采集所有股票的日线行情数据，历史同步逐只、增量同步批量。"""

    name = "stock_daily"
    description = "采集股票日线数据"
    default_schedule = "30 15 * * 1-5"
    SCHEDULE_ATTR = "stock_daily_schedule"

    LOG_LABEL = "stock daily"
    SKIP_LABEL = "Stock daily"
    ITEM_LABEL = "batches"
    COLLECTION = "stock_daily"
    SYNC_MODE = "history"
    SUCCESS_KEY = "success_batches"
    FAILED_KEY = "failed_batches"
    NO_ITEMS_MESSAGE = "No stocks found"

    HISTORY_START_DATE = "20030127"
    HISTORY_SYNC_DAYS_THRESHOLD = 30
    WRITE_BATCH_SIZE = 1000
    FETCH_BATCH_SIZE_HISTORY = 1
    FETCH_BATCH_SIZE_INCREMENTAL = 500

    async def _get_items(
        self, start_date: str, end_date: str, is_history_sync: bool
    ) -> List[List[str]]:
        stocks = await mongo_manager.find_many(
            "stock_basic",
            {"list_status": "L"},
            projection={"ts_code": 1},
        )
        if not stocks:
            return []
        ts_codes = [s["ts_code"] for s in stocks]
        self._codes = ts_codes
        batch_size = (
            self.FETCH_BATCH_SIZE_HISTORY
            if is_history_sync
            else self.FETCH_BATCH_SIZE_INCREMENTAL
        )
        self._batch_size = batch_size
        return [ts_codes[i:i + batch_size] for i in range(0, len(ts_codes), batch_size)]

    async def _fetch_records(
        self, item: List[str], start_date: str, end_date: str
    ) -> Any:
        records, _ = await data_source_manager.get_daily(
            ts_code=",".join(item),
            start_date=start_date,
            end_date=end_date,
        )
        return records

    async def _persist(
        self, records: Any, item: Any, start_date: str, end_date: str
    ) -> int:
        if not records:
            return 0
        import polars as pl

        df = pl.DataFrame(records)
        if df.is_empty():
            return 0
        if "ts_code" in df.columns:
            df = df.rename({"ts_code": "code"})
        if "trade_date" in df.columns:
            df = df.rename({"trade_date": "date"})
            df = df.with_columns(
                pl.col("date").str.strptime(pl.Date, "%Y%m%d", strict=False)
            )
        required_cols = ["code", "date", "open", "high", "low", "close", "vol", "amount", "pct_chg"]
        for col in required_cols:
            if col not in df.columns:
                df = df.with_columns(pl.lit(None).alias(col))
        if "vol" in df.columns and "volume" not in df.columns:
            df = df.rename({"vol": "volume"})
        df = df.with_columns(pl.lit("tushare").alias("data_source"))
        final_cols = ["code", "date", "open", "high", "low", "close", "volume", "amount", "pct_chg", "data_source"]
        df = df.select([col for col in final_cols if col in df.columns])
        clickhouse_manager.insert_df("stock_daily", df)
        return df.height

    def _item_id(self, item: List[str]) -> str:
        return f"batch_{item[0]}"

    def _log_start(
        self, start_date: str, end_date: str, items: List[Any], sync_type_desc: str
    ) -> None:
        self.logger.info(
            f"[{sync_type_desc}] Syncing stock daily: {start_date} -> {end_date} "
            f"({len(self._codes)} stocks, batch_size={self._batch_size})"
        )
