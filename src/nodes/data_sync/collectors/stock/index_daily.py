"""
指数日线数据采集器

只同步三个核心指数：
- 000001.SH 上证指数
- 399001.SZ 深证成指
- 399006.SZ 创业板指

支持增量同步和失败重试。

调度时间:
- 可通过 SYNC_INDEX_DAILY_SCHEDULE 环境变量配置
- 默认: 每个交易日 15:35 (收盘后)
"""
from typing import Any, List

from src.agent_core.managers import data_source_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector


class IndexDailyCollector(TemplateStockCollector):
    """采集核心指数的日线行情数据。支持失败自动重试。"""

    name = "index_daily"
    description = "采集指数日线数据"
    default_schedule = "35 15 * * 1-5"
    SCHEDULE_ATTR = "index_daily_schedule"

    LOG_LABEL = "index daily"
    SKIP_LABEL = "Index daily"
    ITEM_LABEL = "indices"
    COLLECTION = "index_daily"
    SYNC_MODE = "history"
    SUCCESS_KEY = "success"
    FAILED_KEY = "failed"

    HISTORY_START_DATE = "20030127"
    HISTORY_SYNC_DAYS_THRESHOLD = 30
    WRITE_BATCH_SIZE = 1000
    MAX_CONCURRENT = 3

    CORE_INDICES = ["000001.SH", "399001.SZ", "399006.SZ"]

    async def _get_items(
        self, start_date: str, end_date: str, is_history_sync: bool
    ) -> List[str]:
        return list(self.CORE_INDICES)

    async def _fetch_records(self, item: str, start_date: str, end_date: str) -> Any:
        records, _ = await data_source_manager.get_index_daily(
            ts_code=item,
            start_date=start_date,
            end_date=end_date,
        )
        return records
